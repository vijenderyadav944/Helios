"""Skills for checking in with the user part-way through a plan."""

from __future__ import annotations

from typing import Any

from helios.interaction import AskedAndUnanswered, interaction
from helios.skills.registry import SkillError, skill


@skill(
    name="ask_user",
    capability="memory.read",  # asks a question; changes nothing on the machine
    description=(
        "Stop and ask the user something, then continue with their answer. Use when a "
        "choice is genuinely theirs — after opening a search result, ask whether it is "
        "the one they meant before doing anything further with it. Their reply comes "
        "back as the result, and they can redirect you entirely."
    ),
    parameters={
        "question": {"type": "string", "description": "What to ask, in one sentence"},
        "options": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Suggested answers, if there is a short list of them",
        },
    },
    required=("question",),
    summarise=lambda a: f"Ask you: {a.get('question')}",
)
async def ask_user(question: str, options: list[str] | None = None) -> dict[str, Any]:
    if not question.strip():
        raise SkillError("no question given")
    try:
        answer = await interaction.ask(question, options=options)
    except AskedAndUnanswered as exc:
        # Stopping is right here. Carrying on without the answer would mean acting on
        # a guess about something the user was explicitly asked to decide.
        raise SkillError(str(exc)) from exc
    return {"question": question.strip(), "answer": answer}
