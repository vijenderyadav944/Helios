"""Memory skills — letting Helios deliberately remember and look things up.

These go through the Memory Agent rather than touching the vault directly, so a note
written by a plan is indexed, audited and undoable exactly like one written by hand.
"""

from __future__ import annotations

from typing import Any

from helios.skills.registry import SkillError, skill

NOTE_TYPES = ["fact", "project", "person", "device", "preference"]


def _agent() -> Any:
    from helios.memory import MemoryAgent
    from helios.orchestrator import orchestrator

    agent = orchestrator.agents.get("memory")
    if not isinstance(agent, MemoryAgent):
        raise SkillError("the memory agent is not running")
    return agent


@skill(
    name="recall",
    capability="memory.read",
    description=(
        "Search everything remembered about the user — projects, people, devices, "
        "preferences and past conversations. Use before answering questions about "
        "the user's own work rather than guessing."
    ),
    parameters={
        "query": {"type": "string", "description": "What to look for"},
        "limit": {"type": "integer", "description": "How many notes to return"},
    },
    required=("query",),
    summarise=lambda a: f"Search memory for: {a.get('query')}",
)
async def recall(query: str, limit: int = 6) -> dict[str, Any]:
    hits = await _agent().recall(query, limit=limit)
    return {
        "query": query,
        "count": len(hits),
        "notes": [
            {
                "title": h.title,
                "type": h.type,
                "snippet": h.snippet,
                "private": h.privacy == "private",
            }
            for h in hits
        ],
    }


@skill(
    name="remember",
    capability="memory.write",
    description=(
        "Save something worth keeping to the user's vault as a markdown note. Use for "
        "durable facts, preferences and project details — not for chit-chat, which is "
        "already logged. Link related notes with [[wikilinks]] in the body."
    ),
    parameters={
        "title": {"type": "string", "description": "Short note title, used as the filename"},
        "body": {
            "type": "string",
            "description": "Markdown body. Use [[Other Note]] to link related notes.",
        },
        "type": {
            "type": "string",
            "enum": NOTE_TYPES,
            "description": "Which folder it belongs in",
        },
        "private": {
            "type": "boolean",
            "description": "Mark private — never sent to a cloud model",
        },
    },
    required=("title", "body"),
    summarise=lambda a: (
        f"Remember '{a.get('title')}' as a {a.get('type', 'fact')} note"
        + (" (private)" if a.get("private") else "")
    ),
)
async def remember(
    title: str, body: str, type: str = "fact", private: bool = False
) -> dict[str, Any]:
    if type not in NOTE_TYPES:
        raise SkillError(f"note type must be one of {', '.join(NOTE_TYPES)}")

    note = await _agent().remember(
        title=title,
        body=body,
        note_type=type,  # type: ignore[arg-type]
        privacy="private" if private else "normal",
    )
    return {
        "title": note.title,
        "type": note.type,
        "path": str(note.path),
        "private": note.is_private,
    }
