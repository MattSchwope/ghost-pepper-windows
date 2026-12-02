"""Clock times the speech model wrote as ranges: "ten fifteen" comes back as "10-15".

fix_clock_times() turns H-MM into H:MM only when it reads as a time:

  - H is a clock hour (1-12) and MM two digits from 00 to 59, with nothing glued on
    ("$10-15", "10-15k", "10-15%", "12-15-2026" and phone numbers stay);
  - what follows it, if anything, is something a time can be followed by: punctuation, "a.m.",
    "or", "works", "tomorrow", "in the morning", "your time", ... and never a count of things
    ("10-15 years", "5-10 candidates", "10-15 minutes", "5-10 for the role");
  - and it is plainly a time: a.m. or p.m. right after it, minutes with a leading zero ("11-00"),
    "at", "by" or "until" right before it, or a time clue close by: another time ("at 10 a.m."),
    "o'clock", "noon", a time zone, or a word like "tomorrow", "Monday", "meeting", "call" or "stand-up".

A range never needs a clue to stay a range. A time with no clue is left as written: a wrong colon
in "10-15 years" is worse than a missing one in a time.
"""

from __future__ import annotations

import re

CONTEXT_BEFORE = 150  # characters before the number searched for a clue
CONTEXT_AFTER = 80  # and after it

_AMPM = r"(?:[aApP]\.?[mM]\.?)"
# "9-30am" may have its a.m. glued on; nothing else may be.
_CLOCK = re.compile(
    rf"(?<![\w$€£.,:/-])(?P<h>1[0-2]|0?[1-9])-(?P<m>[0-5]\d)(?={_AMPM}(?!\w)|(?![\w%$€£:/-]|[.,]\d))"
)
_AMPM_AFTER = re.compile(rf"[ \t]?{_AMPM}(?!\w)")
_PREV_WORD = re.compile(r"(?P<word>[A-Za-z]+)[ \t]*$")

_DAYS = r"monday|tuesday|wednesday|thursday|friday|saturday|sunday"
_ZONES = r"est|edt|cst|cdt|mst|mdt|pst|pdt|et|ct|mt|pt|eastern|central|mountain|pacific"
# A clue close by that the talk is about clock times.
_STRONG = re.compile(
    rf"\b\d{{1,2}}(?::\d{{2}})?[ \t]?{_AMPM}(?!\w)|\bo'?clock\b|\bnoon\b|\bmidnight\b"
    r"|\b(?:EST|EDT|CST|CDT|MST|MDT|PST|PDT|ET|CT|MT|PT)\b|\b(?:Eastern|Central|Mountain|Pacific)\b"
    r"|\b(?i:at|by|until|till|til)[ \t]+\d{1,2}(?::\d{2})?\b",
)
_CONTEXT = re.compile(
    rf"(?i)\b(?:morning|afternoon|evening|tonight|today|tomorrow|tmrw|{_DAYS}"
    r"|stand-?up|meeting|call|calendar|schedule[sd]?|scheduling|availability|lunch|interview)\b"
)
# The word right before the number that makes it a time by itself.
_TIME_LEAD = {"at", "by", "until", "till", "til"}
# What may follow a time. Anything else ("years", "candidates", "minutes", "for the role") keeps the range.
_FOLLOW = re.compile(
    rf"(?i)[ \t]*(?:"
    rf"$|[.,;:!?)\"'”’—–\n]"  # end of the text, or punctuation
    rf"|{_AMPM}(?!\w)|(?:ish|sharp|o'?clock|or|and|to|then|if|but|too|instead|either|still)\b"
    rf"|(?:works?|would|should|could|might|sounds|is|ok|okay|fine|good|right|around|latest|earliest)\b"
    rf"|(?:today|tonight|tomorrow|tmrw|{_DAYS}|{_ZONES})\b"
    rf"|(?:in[ \t]+the|this|tomorrow)[ \t]+(?:morning|afternoon|evening)\b"
    rf"|on[ \t]+(?:{_DAYS})\b|(?:my|your|their|our|his|her)[ \t]+time\b"
    rf")"
)


def _clued(text: str, start: int, end: int) -> bool:
    lead = _PREV_WORD.search(text, 0, start)
    if lead and lead.group("word").casefold() in _TIME_LEAD:
        return True
    window = text[max(0, start - CONTEXT_BEFORE) : end + CONTEXT_AFTER]
    return bool(_STRONG.search(window) or _CONTEXT.search(window))


def fix_clock_times(text: str) -> tuple[str, int]:
    """(text with H-MM times as H:MM, how many changed). See the module docstring for when."""
    if "-" not in text:
        return text, 0
    out: list[str] = []
    pos = changed = 0
    for m in _CLOCK.finditer(text):
        if not _FOLLOW.match(text, m.end()):
            continue
        sure = bool(_AMPM_AFTER.match(text, m.end())) or m.group("m").startswith("0")
        if not sure and not _clued(text, m.start(), m.end()):
            continue
        out.append(text[pos : m.start()])
        out.append(f"{m.group('h')}:{m.group('m')}")
        pos = m.end()
        changed += 1
    if not changed:
        return text, 0
    out.append(text[pos:])
    return "".join(out), changed
