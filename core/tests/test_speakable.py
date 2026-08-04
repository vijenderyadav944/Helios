"""Spoken replies.

The complaint this covers: Helios read a full directory path out loud, character by
character, along with markdown and process ids. What reads well is not what listens
well, so the two forms are produced separately.
"""

from __future__ import annotations

import pytest

from helios.voice import speakable


def test_short_hashes_are_not_read_out():
    """A git-length sha survived: `_HEX_ID` demanded 12 characters, a short sha is 8."""
    spoken = speakable("Built from commit 4b825dc and verified sha 9f3a2b1c.")

    assert "4b825dc" not in spoken
    assert "9f3a2b1c" not in spoken
    assert "Built from" in spoken


def test_hex_lookalike_words_survive():
    """The digit requirement is what keeps ordinary words out of the hex rule."""
    spoken = speakable("The facade was decoded and the deadbeef removed.")

    assert "facade" in spoken
    assert "deadbeef" in spoken


def test_removing_an_id_does_not_leave_orphan_brackets():
    """`(pid 4821, sha 9f3a2b1c)` used to leave `, )` behind, which TTS reads as a pause."""
    spoken = speakable("Opened report.pdf (pid 4821, sha 9f3a2b1c).")

    assert "4821" not in spoken
    assert "9f3a2b1c" not in spoken
    assert ")" not in spoken and "(" not in spoken
    assert ", ." not in spoken
    assert "report.pdf" in spoken


def test_paths_collapse_to_the_filename():
    written = r"Saved to C:\Users\vijen\Documents\Helios Vault\Helios\Projects\HELIOS.md"
    spoken = speakable(written)

    assert "HELIOS.md" in spoken
    assert "C:\\Users" not in spoken
    assert "Documents" not in spoken


def test_paths_with_spaces_in_folder_names():
    """The real failure: 'Program Files' stopped the path rule dead at the space."""
    written = (
        "The process launched from "
        r"`C:\Program Files\BraveSoftware\Brave-Browser\Application\brave.EXE` "
        "with PID 24680."
    )
    spoken = speakable(written)

    assert "brave.EXE" in spoken
    assert "Program Files" not in spoken
    assert "BraveSoftware" not in spoken
    assert "24680" not in spoken


def test_posix_paths_collapse_too():
    spoken = speakable("Wrote /home/vijen/notes/today.md just now")

    assert "today.md" in spoken
    assert "/home/vijen" not in spoken


def test_urls_collapse_to_the_domain():
    spoken = speakable("Opened https://www.youtube.com/results?search_query=a+song")

    assert "youtube.com" in spoken
    assert "search_query" not in spoken


def test_markdown_is_stripped():
    spoken = speakable("**brave.exe** is using `549.7 MB` of memory")

    assert "*" not in spoken
    assert "`" not in spoken
    assert "brave.exe" in spoken
    assert "549.7 MB" in spoken


def test_process_ids_and_hashes_are_dropped():
    spoken = speakable("brave.exe (PID 5508) at a3f9d2b81c04ee is running")

    assert "5508" not in spoken
    assert "a3f9d2b81c04ee" not in spoken
    assert "brave.exe" in spoken


def test_long_lists_are_summarised_not_recited():
    written = "\n".join(f"{i}. Process number {i}" for i in range(1, 11))
    spoken = speakable(written)

    assert "And 6 more" in spoken
    assert "Process number 10" not in spoken


def test_short_lists_are_kept_whole():
    spoken = speakable("- brave.exe 549 MB\n- claude.exe 481 MB\n- defender 458 MB")

    assert "brave.exe" in spoken
    assert "defender" in spoken
    assert "more" not in spoken


def test_code_blocks_are_removed_entirely():
    spoken = speakable("Here is the fix:\n```python\nimport os\nos.remove(x)\n```\nDone.")

    assert "import os" not in spoken
    assert "Done." in spoken


def test_output_is_bounded():
    spoken = speakable("This is a sentence. " * 80)

    assert len(spoken) <= 340
    # Cut at a boundary, not mid-word.
    assert spoken.endswith((".", "…"))


def test_headings_and_tables_do_not_survive():
    written = "## Results\n\n| name | size |\n| --- | --- |\n| a | 1 |\n\nAll good."

    spoken = speakable(written)
    assert "|" not in spoken
    assert "#" not in spoken
    assert "All good." in spoken


@pytest.mark.parametrize("empty", ["", "   ", "\n\n", "```\n\n```"])
def test_nothing_to_say_returns_nothing(empty):
    assert speakable(empty) == ""


def test_plain_answers_pass_through_untouched():
    written = "Your machine is healthy. CPU is at 29 percent."
    assert speakable(written) == written
