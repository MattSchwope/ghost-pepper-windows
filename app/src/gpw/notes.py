"""Markdown notes in the Phase 4 format: front matter, title, summary, transcript.

    ---
    type: meeting
    date: 2026-11-18
    ...
    ---
    # <Title from summary>
    ## Summary
    ...profile sections...
    ## Transcript
    [00:00:00] ...

Beside each note, `<note name>.raw.txt` keeps the raw transcript: GPT-Transcribe's text before
dictionary fixes or anything else touched it, so a wrong fix or a dropped line can still be checked
and recovered once the audio and the chunk cache are gone. Plain text, so Markdown tools that index
the notes folder don't list every transcript twice.

Shared by meeting capture (Phase 2d) and the long-recording inbox (Phase 4).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml

_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')
_TIME = re.compile(r"^\d{1,2}:\d{2}(:\d{2})?$")
_RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
RAW_SUFFIX = ".raw.txt"


def _yaml_value(value: Any) -> str:
    """One value as YAML: a list inline as [Me, Them], a scalar quoted only when YAML needs it."""
    if isinstance(value, str) and _TIME.match(value):
        return json.dumps(value)  # "14:05" and "00:47:12" read as text everywhere, as in the Phase 4 format
    if isinstance(value, (list, tuple)):
        return yaml.safe_dump(list(value), default_flow_style=True, allow_unicode=True, width=1000).strip()
    return yaml.safe_dump([value], default_flow_style=True, allow_unicode=True, width=1000).strip()[1:-1]


def front_matter(fields: dict[str, Any]) -> str:
    """YAML between --- lines, one key per line in the order given."""
    body = "".join(f"{key}: {_yaml_value(value)}\n" for key, value in fields.items())
    return f"---\n{body}---\n"


def render_note(fields: dict[str, Any], title: str, summary: str, transcript: str) -> str:
    return (
        front_matter(fields)
        + f"# {title}\n\n"
        + "## Summary\n\n"
        + (summary.strip() + "\n\n" if summary.strip() else "")
        + "## Transcript\n\n"
        + transcript.strip()
        + "\n"
    )


def file_title(title: str, max_len: int = 80) -> str:
    """A title Windows accepts in a file name, still readable: "Q4 plan: Acme / Kavaliro" -> "Q4 plan Acme Kavaliro"."""
    clean = " ".join(_UNSAFE.sub(" ", title).split()).strip(" .")
    clean = clean[:max_len].rstrip(" .")
    if not clean or clean.upper() in _RESERVED:
        return "Untitled"
    return clean


def unique_path(folder: Path, stem: str, suffix: str = ".md", also: tuple[str, ...] = ()) -> Path:
    """`<stem><suffix>`, or `<stem> (2)<suffix>` and so on when that is taken. The same name with
    each of the `also` suffixes must be free too, so a note and its raw transcript share a name."""
    name, n = stem, 2
    while any((folder / f"{name}{s}").exists() for s in (suffix, *also)):
        name, n = f"{stem} ({n})", n + 1
    return folder / f"{name}{suffix}"


def raw_path(note: Path) -> Path:
    """Where a note's raw transcript is kept: `<note name>.raw.txt` beside it."""
    return note.with_name(note.stem + RAW_SUFFIX)


def _write_new(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8", newline="\n")
    tmp.replace(path)


def write_note(folder: Path, stem: str, text: str, raw: str | None = None) -> Path:
    """Write a new note, never over an existing one. Returns where it went. With `raw`, the raw
    transcript is written beside it first (raw_path), so a note never stands without it."""
    folder.mkdir(parents=True, exist_ok=True)
    path = unique_path(folder, stem, also=(RAW_SUFFIX,) if raw is not None else ())
    if raw is not None:
        _write_new(raw_path(path), raw)
    try:
        _write_new(path, text)
    except BaseException:
        if raw is not None:
            raw_path(path).unlink(missing_ok=True)  # a retry writes both again
        raise
    return path
