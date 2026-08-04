"""Turn a written reply into something worth hearing.

Text that reads well on screen is often unbearable spoken aloud: a reply listing
`C:\\Users\\vijen\\Documents\\Helios Vault\\Helios\\Projects\\HELIOS.md` should say
"HELIOS.md", and `**brave.exe** (PID 5508) — 549.7 MB` should not have its asterisks
and process id read out.

This is deliberately a deterministic transform rather than a second model call. Speech
should start the moment the answer exists — paying for another round trip to shorten a
sentence is the wrong trade, and a rewrite can quietly change the facts.
"""

from __future__ import annotations

import re

# Roughly two sentences' worth. Past this, spoken replies stop being answers and start
# being recitals.
MAX_CHARS = 320
MAX_ITEMS = 4

_FENCED = re.compile(r"```.*?```", re.DOTALL)
_INLINE_CODE = re.compile(r"`([^`]*)`")
# Only markdown emphasis. A bare `_` is left alone deliberately — stripping it turns
# `search_query` into `searchquery` and `base_url` into `baseurl`.
_EMPHASIS = re.compile(r"\*\*|~~|(?<![A-Za-z0-9])[*_](?![A-Za-z0-9]*[*_]?\w*_)")
_HEADING = re.compile(r"^\s{0,3}#{1,6}\s*", re.MULTILINE)
_BULLET = re.compile(r"^\s*(?:[-*+•]|\d+[.)])\s+", re.MULTILINE)
_LINK = re.compile(r"\[([^\]]+)\]\([^)]*\)")
_TABLE_ROW = re.compile(r"^\s*\|.*\|\s*$", re.MULTILINE)

# Paths keep only their final component. Directory names may contain spaces
# ("Program Files"), so those are allowed between separators — but the final component
# may not, or "brave.EXE with PID 1234" would be swallowed whole as a filename.
_WINDOWS_PATH = re.compile(
    r"(?:[A-Za-z]:[\\/]|\\\\)"            # drive root or UNC
    r"(?:[^\\/\r\n\"'<>|]*[\\/])*"        # directories, spaces allowed
    r"([^\\/\s\"'<>|]+)"                  # final component, no spaces
)
_POSIX_PATH = re.compile(r"(?<![\w:])/(?:[^/\s\"'<>|]+/)+([^/\s\"'<>|]+)")

_URL = re.compile(r"https?://(?:www\.)?([^/\s]+)\S*")
_PID = re.compile(r"[\s(]*\b(?:with\s+)?(?:PID|pid|process id)\s*[:=#]?\s*\d+\)?", re.I)

# A labelled digest, however short: "sha 9f3a2b1c", "md5: d41d8c…", "commit 4b825dc".
_LABELLED_ID = re.compile(
    r"[\s(]*\b(?:sha(?:1|256|512)?|md5|hash|checksum|digest|commit|guid|uuid)\s*[:=#]?\s*"
    r"[0-9a-fA-F-]{6,}\)?",
    re.I,
)
# An unlabelled hex blob. Eight is the length of a short git sha, but plain words are
# spellable in hex too ("deadbeef", "facade"), so require at least one digit — no
# English word qualifies, and no real identifier is all letters by accident.
_HEX_ID = re.compile(r"\b(?=[0-9a-f]*\d)[0-9a-f]{8,}\b")

# Removing an id from inside a parenthetical leaves the brackets and their commas
# behind: "(pid 4821, sha 9f3a)" becomes ", )". Tidy those rather than reading them.
_EMPTY_PARENS = re.compile(r"\(\s*[,;:]*\s*\)")
_ORPHAN_CLOSE = re.compile(r"(?<![\w)])\s*[,;:]*\s*\)")
_ORPHAN_OPEN = re.compile(r"\(\s*[,;:]+\s*")


def speakable(text: str, *, max_chars: int = MAX_CHARS) -> str:
    """A short, plain-spoken version of a written reply."""
    if not text or not text.strip():
        return ""

    out = _FENCED.sub(" ", text)
    out = _TABLE_ROW.sub(" ", out)
    out = _LINK.sub(r"\1", out)
    out = _INLINE_CODE.sub(r"\1", out)
    out = _HEADING.sub("", out)
    out = _EMPHASIS.sub("", out)

    # Identifiers and process ids are noise to a listener. Labelled digests go first,
    # so the label is removed with its value rather than left dangling.
    out = _PID.sub("", out)
    out = _LABELLED_ID.sub("", out)
    out = _HEX_ID.sub("", out)
    out = _EMPTY_PARENS.sub("", out)
    out = _ORPHAN_CLOSE.sub("", out)
    out = _ORPHAN_OPEN.sub("(", out)

    # URLs first: a path regex sees `//www.example.com/x` as a path and would shred
    # the domain before the URL rule ever gets a look at it.
    out = _URL.sub(lambda m: m.group(1), out)
    out = _WINDOWS_PATH.sub(lambda m: m.group(1), out)
    out = _POSIX_PATH.sub(lambda m: m.group(1), out)

    lines = [_BULLET.sub("", line).strip() for line in out.splitlines()]
    lines = [line for line in lines if line]

    if not lines:
        return ""

    # A list read out in full is a recital. Say the first few and count the rest.
    if len(lines) > MAX_ITEMS + 1:
        head, rest = lines[:MAX_ITEMS], lines[MAX_ITEMS:]
        spoken = ". ".join(_strip_end(line) for line in head)
        spoken += f". And {len(rest)} more."
    else:
        spoken = " ".join(lines)

    spoken = re.sub(r"\s+", " ", spoken).strip()
    spoken = re.sub(r"\s+([.,;:!?])", r"\1", spoken)
    spoken = re.sub(r"\.{2,}", ".", spoken)

    return _trim(spoken, max_chars)


def _strip_end(line: str) -> str:
    return line.rstrip(" .;,")


def _trim(text: str, limit: int) -> str:
    """Cut at a sentence boundary rather than mid-word."""
    if len(text) <= limit:
        return text

    window = text[: limit + 1]
    cut = max(window.rfind(". "), window.rfind("! "), window.rfind("? "))
    if cut > limit * 0.5:
        return window[: cut + 1].strip()

    cut = window.rfind(" ")
    return (window[:cut] if cut > 0 else window[:limit]).strip() + "…"
