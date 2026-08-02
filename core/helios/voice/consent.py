"""Understanding a spoken yes or no.

Deliberately conservative. This decides whether a level 2 or 3 action goes ahead, so
anything it is not sure about has to come back as "unclear" and be asked again —
guessing at "no, wait" is exactly the failure that makes people stop trusting an
assistant with anything that matters.

Kept as a table rather than a model call: consent must not depend on a network round
trip, and a rewrite is a place for the answer to change meaning.
"""

from __future__ import annotations

import re

YES = {
    "yes", "yeah", "yep", "yup", "yah", "ya", "sure", "ok", "okay", "okey",
    "affirmative", "confirm", "confirmed", "approve", "approved", "accept",
    "go", "proceed", "continue", "definitely", "absolutely", "certainly",
    "alright", "right", "correct", "fine", "allow", "permit",
    # "please" is deliberately absent: it is politeness, not consent, and it collides
    # with refusals like "no I meant the other one please". The "yes please" phrase
    # covers the case where it genuinely is agreement.
}

NO = {
    "no", "nope", "nah", "negative", "stop", "cancel", "cancelled", "abort",
    "deny", "denied", "decline", "declined", "reject", "rejected", "dont",
    "wait", "hold", "skip", "forget", "never", "nevermind",
}

# Phrases where the individual words would mislead — "no, go ahead" is a yes, and
# "yes, but stop" is not something to act on.
YES_PHRASES = ("go ahead", "do it", "carry on", "go for it", "sounds good", "yes please")
NO_PHRASES = (
    "do not", "don't", "dont do", "no thanks", "not now", "never mind",
    "hold on", "hold off", "leave it", "forget it", "stop it",
)

_WORD = re.compile(r"[a-z']+")

# An answer to "yes or no?" is short. Anything longer is a sentence that happens to
# contain an affirmative, and is far more likely to be a correction.
SHORT_ANSWER_WORDS = 4


def interpret(transcript: str) -> bool | None:
    """True for yes, False for no, None when it is not clear enough to act on."""
    if not transcript or not transcript.strip():
        return None

    text = transcript.strip().lower()

    # Phrases first: they override the words inside them.
    negative_phrase = any(phrase in text for phrase in NO_PHRASES)
    positive_phrase = any(phrase in text for phrase in YES_PHRASES)
    if negative_phrase and not positive_phrase:
        return False
    if positive_phrase and not negative_phrase:
        return True
    if positive_phrase and negative_phrase:
        return None  # "don't, go ahead" — genuinely ambiguous

    words = _WORD.findall(text)
    if not words:
        return None

    yes_hits = sum(1 for w in words if w in YES)
    no_hits = sum(1 for w in words if w in NO)

    if yes_hits and no_hits:
        return None

    # The asymmetry is deliberate. "ok so what I actually wanted was the other one" is
    # a correction, not consent — a stray affirmative inside a sentence must not carry
    # an action. Declining is the safe direction, so a negative is still honoured in a
    # longer utterance; an affirmative has to be a short, direct answer.
    if yes_hits:
        return True if len(words) <= SHORT_ANSWER_WORDS else None
    if no_hits:
        return False

    return None
