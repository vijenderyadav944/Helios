"""A worker gets better because the user corrected it, not because it was republished.

The requirement: "we can make the changes in the applications in the marketplace and it
would automatically learn from that."

The constraint that shapes the whole design: corrections are structured triples, never
prose. Free-form feedback written into memory gets recalled, repeated and rewritten
until a passing remark has become a fact the worker defends — that happened in this
codebase, survived a restart, an index rebuild and a vault scrub.
"""

from __future__ import annotations

import pytest

from helios_worker.learning import CONFIDENT_AFTER, Correction, Corrections
from helios_worker.testing import fake_context


def _c(subject, should_be, was="", at=0.0):
    return Correction(subject=subject, should_be=should_be, was=was, at=at)


# ---- the store -------------------------------------------------------------


def test_a_correction_overrides_what_the_worker_would_have_said():
    learned = Corrections([_c("Zomato", "groceries", was="dining")])

    answer, changed = learned.apply("Zomato", "dining")

    assert answer == "groceries"
    assert changed is True, "the worker should be able to say it was told this before"


def test_an_uncorrected_subject_is_left_alone():
    learned = Corrections([_c("Zomato", "groceries")])

    answer, changed = learned.apply("Tesco", "groceries")

    assert (answer, changed) == ("groceries", False)


def test_matching_ignores_case_and_padding():
    """'Zomato ', 'zomato' and 'ZOMATO' are one merchant."""
    learned = Corrections([_c("Zomato", "groceries")])

    assert learned.for_subject("  ZOMATO ").should_be == "groceries"


def test_the_latest_correction_wins():
    """Correcting twice is a refinement, not evidence against the newer answer."""
    learned = Corrections([_c("Zomato", "dining", at=1.0), _c("Zomato", "groceries", at=2.0)])

    assert learned.for_subject("Zomato").should_be == "groceries"


def test_a_subject_corrected_consistently_becomes_settled():
    learned = Corrections([_c("Zomato", "groceries", at=1.0), _c("Zomato", "groceries", at=2.0)])

    assert learned.settled("Zomato") is True
    assert CONFIDENT_AFTER == 2


def test_a_subject_corrected_inconsistently_is_not_settled():
    """The user changed their mind — apply the latest, but do not treat it as decided."""
    learned = Corrections([_c("Zomato", "dining", at=1.0), _c("Zomato", "groceries", at=2.0)])

    assert learned.settled("Zomato") is False
    assert learned.for_subject("Zomato").should_be == "groceries"


def test_the_prompt_block_states_facts_not_a_transcript():
    """A model handed past disagreements will re-litigate them."""
    learned = Corrections([_c("Zomato", "groceries", was="dining", at=1.0)])

    block = learned.as_prompt()

    assert "Zomato is groceries" in block
    assert "settled" in block.lower()
    assert "dining" not in block, "the wrong answer must not be repeated back to the model"


def test_an_empty_history_produces_no_prompt_noise():
    assert Corrections().as_prompt() == ""


# ---- the SDK path ----------------------------------------------------------


async def test_learning_writes_a_structured_correction_to_private_memory():
    ctx = fake_context()

    await ctx.learn("Zomato", "groceries", was="dining", note="merchant category")

    scope, key, value = ctx.bridge.remembered[0]
    assert scope == "private", "one worker's corrections must not change another's behaviour"
    assert key == "correction/zomato"
    assert value["shouldBe"] == "groceries"
    assert value["was"] == "dining", "keeping the wrong answer lets the worker explain itself"


async def test_learning_needs_private_memory():
    ctx = fake_context(memory={"global": "read", "project": "read", "private": "none"})

    with pytest.raises(Exception, match="private"):
        await ctx.learn("Zomato", "groceries")


async def test_corrections_round_trip_through_memory():
    """Stored structured, recalled structured. A worker that gets a snippet of its own
    JSON back cannot use what it learned."""
    stored = Correction(subject="Zomato", should_be="groceries", was="dining").to_json()
    ctx = fake_context(recalled=[{"title": "correction/zomato", "value": stored}])

    learned = await ctx.corrections("Zomato")

    assert len(learned) == 1
    assert learned.apply("Zomato", "dining") == ("groceries", True)


async def test_unstructured_notes_are_ignored_by_the_learner():
    """Prose in memory is exactly what this design refuses to treat as a fact."""
    ctx = fake_context(recalled=[
        {"title": "correction/x", "value": None, "snippet": "I think Zomato is dining"},
        {"title": "note", "value": {"unrelated": True}},
    ])

    learned = await ctx.corrections()

    assert len(learned) == 0
