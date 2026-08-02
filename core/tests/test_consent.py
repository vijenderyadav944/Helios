"""Reading a spoken yes or no.

This decides whether an action goes ahead, so the important property is not accuracy on
clear answers — it is that anything ambiguous comes back as None and gets asked again.
Hearing "no, wait" as consent is the failure that makes an assistant untrustworthy.
"""

from __future__ import annotations

import pytest

from helios.voice.consent import interpret


@pytest.mark.parametrize(
    "said",
    [
        "yes", "Yes.", "yeah", "yep", "sure", "ok", "okay", "go ahead",
        "do it", "yes please", "go for it", "confirm", "alright", "sounds good",
        "yeah go ahead", "absolutely",
    ],
)
def test_clear_yes(said):
    assert interpret(said) is True


@pytest.mark.parametrize(
    "said",
    [
        "no", "nope", "nah", "stop", "cancel", "don't", "do not",
        "no thanks", "never mind", "hold on", "forget it", "abort",
        "not now", "leave it",
    ],
)
def test_clear_no(said):
    assert interpret(said) is False


@pytest.mark.parametrize(
    "said",
    [
        "",
        "   ",
        "hmm",
        "what did you say",
        "the weather is nice",
        "yes but no",
        "no wait yes",
        "don't go ahead",  # phrase both ways
    ],
)
def test_anything_unclear_is_none(said):
    """Unclear must never become consent — the caller treats None as a refusal."""
    assert interpret(said) is None


def test_a_sentence_containing_ok_is_not_consent():
    """Whisper often returns a whole sentence; a stray 'ok' inside is not a yes."""
    assert interpret("ok so what I actually wanted was the other one") is None
    assert interpret("sure that reminds me I need to check the other thing") is None


def test_declining_is_honoured_even_in_a_long_sentence():
    """The asymmetry is deliberate: refusing is the safe direction, consenting is not."""
    assert interpret("no I meant the other video entirely please") is False
    assert interpret("stop I picked the wrong one there") is False


def test_negative_phrases_beat_their_own_words():
    # "do not" contains "do"; "never mind" contains "never".
    assert interpret("do not do that") is False
    assert interpret("never mind, stop") is False


def test_case_and_punctuation_do_not_matter():
    assert interpret("  YES!  ") is True
    assert interpret("No.") is False
