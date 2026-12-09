"""Clock times the speech model wrote as ranges: "ten fifteen" comes back as "10-15".

fix_clock_times() turns H-MM into H:MM only when it reads as a time:

  - H is a clock hour (1-12) and MM two digits from 00 to 59, with nothing glued on
    ("$10-15", "10-15k", "10-15%", "12-15-2026" and phone numbers stay);
  - what follows it, if anything, is something a time can be followed by: punctuation, "a.m.",
    "or", "works", "tomorrow", "in the morning", "your time", ... and never a count of things
    ("10-15 years", "5-10 candidates", "10-15 minutes", "5-10 for the role");
  - the words before it do not make it a count or amount: "between", "about", "around", "up to",
    "of", "pages", ... right before it, or "is" / "should be" after a counted thing ("the number of
    candidates should be 5-10", "the budget is 10-12"). Then only a pin on the time itself makes it
    one: a.m. or p.m., "o'clock" or a time zone right after it, minutes with a leading zero, or "at",
    "by" or "until" right before it. A nearby "meeting" or "tomorrow" is not enough. Times said
    together ("between 10-15 and 10-45 a.m.", "10-15, 10-20") are judged together;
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
LEAD_BEFORE = 40  # characters before the number searched for the words right before it
CLAUSE_BEFORE = 60  # characters before "is" / "should be" searched for a counted thing

_AMPM = r"(?:[aApP]\.?[mM]\.?)"
# "9-30am" may have its a.m. glued on; nothing else may be.
_CLOCK = re.compile(
    rf"(?<![\w$€£.,:/-])(?P<h>1[0-2]|0?[1-9])-(?P<m>[0-5]\d)(?={_AMPM}(?!\w)|(?![\w%$€£:/-]|[.,]\d))"
)
_AMPM_AFTER = re.compile(rf"[ \t]?{_AMPM}(?!\w)")
_PREV_WORD = re.compile(r"(?P<word>[A-Za-z]+)[ \t]*$")

_DAYS = r"monday|tuesday|wednesday|thursday|friday|saturday|sunday"
_ZONES = r"est|edt|cst|cdt|mst|mdt|pst|pdt|et|ct|mt|pt|eastern|central|mountain|pacific"
_ZONE_NAMES = r"(?:EST|EDT|CST|CDT|MST|MDT|PST|PDT|ET|CT|MT|PT|Eastern|Central|Mountain|Pacific)\b"
# A clue close by that the talk is about clock times.
_STRONG = re.compile(
    rf"\b\d{{1,2}}(?::\d{{2}})?[ \t]?{_AMPM}(?!\w)|\bo'?clock\b|\bnoon\b|\bmidnight\b|\b{_ZONE_NAMES}"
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
# Right after the number: what makes it a time even where the words before it say count.
_PIN_AFTER = re.compile(rf"[ \t]?{_AMPM}(?!\w)|[ \t]*(?:o'?clock\b|{_ZONE_NAMES})")

# The word right before the number that makes it a count or amount: "between 10-15", "about 5-10".
_COUNT_LEAD = {
    "between", "from", "about", "around", "roughly", "approximately", "approx", "some", "nearly",
    "almost", "over", "under", "least", "most", "of", "another", "extra", "additional", "within",
    "average", "averaging",
}  # fmt: skip
_COUNT_LEAD_PHRASE = re.compile(r"(?i)\b(?:up[ \t]+to|(?:more|less|fewer)[ \t]+than)[ \t]*$")
# Things that are counted or priced: "pages 10-12", "the number of candidates should be 5-10".
_COUNT_NOUNS = (
    r"numbers?|amounts?|counts?|totals?|budgets?|costs?|prices?|fees?|rates?|salary|salaries|pay|wages?"
    r"|scores?|range|estimates?|sizes?|ages?|headcount|quota|targets?|ratio|odds|percent|percentage"
    r"|margins?|capacity|attendance|turnout|people|persons|candidates|attendees|guests|participants|hires"
    r"|applicants|students|kids|members|employees|users|items|units|pages|copies|tickets|seats|questions"
    r"|chapters|years|months|weeks|days|dollars|bucks"
)
_COUNT_NOUN = re.compile(rf"(?i)\b(?:{_COUNT_NOUNS})\b")
_COUNT_NOUN_WORD = re.compile(rf"(?i)(?:{_COUNT_NOUNS})")
# "is", "should be", "budget's", maybe with one softening word, right before the number.
_LINK_END = re.compile(
    r"(?i)(?:\b(?:is|are|was|were|be|been|equals|totals)|['’]s)"
    r"(?:[ \t]+(?:probably|likely|usually|typically|still|now|only|just|generally))?[ \t]*$"
)
_SENTENCE_END = re.compile(r"[!?;\n]|\.[ \t]+(?=[A-Z])")
# Between two numbers said together: "10-15 or 10-30", "10-15, 10-20", "10-15 a.m. to 10-45".
_JOIN = re.compile(rf"(?i)(?:[ \t]?{_AMPM})?[ \t]*,?[ \t]*(?:(?:and|or|to|through|thru|until|till|til)[ \t]+)?")


def _lead_word(text: str, start: int) -> str:
    lead = _PREV_WORD.search(text[max(0, start - LEAD_BEFORE) : start])
    return lead.group("word").casefold() if lead else ""


def _clued(text: str, start: int, end: int) -> bool:
    if _lead_word(text, start) in _TIME_LEAD:
        return True
    window = text[max(0, start - CONTEXT_BEFORE) : end + CONTEXT_AFTER]
    return bool(_STRONG.search(window) or _CONTEXT.search(window))


def _counted(text: str, start: int) -> bool:
    """Whether the words right before the number make it a count or amount rather than a time."""
    word = _lead_word(text, start)
    lead_from = max(0, start - LEAD_BEFORE)
    before = text[lead_from:start]
    if word in _COUNT_LEAD or _COUNT_NOUN_WORD.fullmatch(word) or _COUNT_LEAD_PHRASE.search(before):
        return True
    link = _LINK_END.search(before)
    if not link:
        return False
    link_start = lead_from + link.start()
    clause = _SENTENCE_END.split(text[max(0, link_start - CLAUSE_BEFORE) : link_start])[-1]
    return bool(_COUNT_NOUN.search(clause))


def _pinned(text: str, m: re.Match[str]) -> bool:
    """Whether the number itself is marked as a time: "10-15 a.m.", "11-00", "at 10-15", "10-15 Eastern"."""
    return (
        bool(_PIN_AFTER.match(text, m.end()))
        or m.group("m").startswith("0")
        or _lead_word(text, m.start()) in _TIME_LEAD
    )


def _runs(text: str) -> list[list[re.Match[str]]]:
    """The H-MM numbers in order, grouped where they are said together ("10-15 or 10-30")."""
    runs: list[list[re.Match[str]]] = []
    for m in _CLOCK.finditer(text):
        if runs and _JOIN.fullmatch(text, runs[-1][-1].end(), m.start()):
            runs[-1].append(m)
        else:
            runs.append([m])
    return runs


def fix_clock_times(text: str) -> tuple[str, int]:
    """(text with H-MM times as H:MM, how many changed). See the module docstring for when."""
    if "-" not in text:
        return text, 0
    out: list[str] = []
    pos = changed = 0
    for run in _runs(text):
        if _counted(text, run[0].start()) and not any(_pinned(text, m) for m in run):
            continue
        for m in run:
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
