"""Fit a dictation to the text around the cursor, so a few words added mid-sentence read right.

GPT-Transcribe always writes a sentence: a capital first word and a period at the end. That is
right at the start of a sentence or in an empty box, and wrong when you add a couple of words in
the middle of a line ("This is | of the plan" pasted "This isA big part. of the plan"). At key
down the screen worker reads a few characters on each side of the cursor (screen.CursorContext).
They stay in memory for this one dictation: never logged, stored or sent. Only the names of the
rules that fired are logged.

Rules, in the order they run:
  lower         the cursor sits after text that does not end a sentence (a word, a number, a comma,
                a dash): lowercase the first word, unless it looks like a name (keeps_capital).
  no_period     text follows the cursor on the same line: drop the final period. Not ?, !, an
                ellipsis or an abbreviation (U.S., p.m., etc.), and not when a whole sentence goes
                in ahead of another one (the cursor after a sentence end, a capital after it).
  space_before  the cursor touches the end of a word: add a space first, so words do not run together.
  space_after   a word starts right after the cursor: add a space at the end.
  short         the cursor could not be read (an app UI Automation cannot see, a skipped app, a
                password field, a read not done in time): drop the final period on a dictation of
                short_words words or fewer, and change nothing else.
Text that starts or ends with a line break (you said "new line") keeps that end as it is.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Iterable

from .names import is_common, known_name

CONTEXT_CHARS = 20  # characters read on each side of the cursor

_SPACES = " \t "
_LINE_BREAKS = "\r\n\v\f  "  # Word reports a manual line break as \v
_GOES_ON = ",;-–—"  # after these the sentence goes on: comma, semicolon, hyphen, en and em dash
_BULLETS = {"-", "*", "•", "–", "—"}
_OPENERS = "([{“‘"
_ENDS_WORD = ".,;:!?%)]}”’"  # a space goes after these when a word follows
_STARTS_WORD = "(“‘$"  # besides letters and digits, a space goes before these

# A final period that belongs to the word stays: "etc." is not the end of a sentence.
ABBREVIATIONS = frozenset({
    "approx", "co", "corp", "dept", "dr", "est", "etc", "inc", "jr", "llc", "ltd", "mr", "mrs", "ms",
    "sr", "st", "vs",
})

# Capitalized even mid-sentence, though names.COMMON_WORDS lists them (they are common on screen).
# "May" is left out: mid-sentence it is far more often "may".
KEEP_CAPITAL = frozenset({
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "june", "july", "august", "september", "october",
    "november", "december",
    "copilot", "excel", "gmail", "google", "linkedin", "microsoft", "onedrive", "onenote", "outlook",
    "powerpoint", "sharepoint", "webex",
})

_I_FORMS = re.compile(r"I(?:['’](?:m|ll|ve|d))?")
_FIRST_WORD = re.compile(r"([ \t]*)([^\W\d_][\w'’]*)")


@dataclass
class Fit:
    text: str
    rules: list[str] = field(default_factory=list)  # which rules fired; safe to log


def word_count(text: str) -> int:
    return len(text.split())


def sentence_goes_on(before: str) -> bool:
    """True when the text before the cursor stops mid-sentence: after a word, a number, a comma or a dash.

    False after a sentence end, a colon, a quote or bracket, a line break, a bullet, or nothing at all."""
    stripped = before.rstrip(_SPACES)
    if not stripped:
        return False
    last = stripped[-1]
    if last.isalnum():
        return True
    if last not in _GOES_ON:
        return False
    line = re.split(f"[{_LINE_BREAKS}]", stripped)[-1].strip(_SPACES)
    return line not in _BULLETS  # "- " at the start of a line is a bullet, not a dash


def keeps_capital(word: str, keep: Iterable[str] = ()) -> bool:
    """True when the word stays capitalized mid-sentence: I, acronyms, names and the words in `keep`
    (dictionary terms, preferred spellings, names on screen)."""
    if not word[:1].isupper():
        return True  # nothing to lowercase
    if _I_FORMS.fullmatch(word) or any(ch.isupper() for ch in word[1:]):
        return True  # I, I'm; NASA, McDonald, OK
    if word in keep:
        return True
    folded = word.casefold()
    if folded in KEEP_CAPITAL:
        return True
    return known_name(word) and not is_common(folded)  # Shawn stays; Will, Mark and Grace go lowercase


def final_period(text: str) -> int:
    """Index of a final period that only ends the sentence, or -1: none, or one that belongs to the
    last word (U.S., p.m., etc.), or an ellipsis."""
    body = text.rstrip(_SPACES)
    if not body.endswith(".") or body.endswith(".."):
        return -1
    token = body.split()[-1].lstrip("\"'([{“‘")
    if "." in token[:-1] or token[:-1].casefold() in ABBREVIATIONS:
        return -1
    return len(body) - 1


def _ends_with_break(text: str, start: bool) -> bool:
    edge = text.lstrip(_SPACES)[:1] if start else text.rstrip(_SPACES)[-1:]
    return bool(edge) and edge in _LINE_BREAKS


def _space_before(before: str, text: str) -> bool:
    if not before or not text:
        return False
    last, first = before[-1], text[0]
    if not (first.isalnum() or first in _STARTS_WORD):
        return False
    if last.isalnum() or last in _ENDS_WORD:
        return True
    if last in "\"'":  # a straight quote closes a word when it follows one
        return len(before) > 1 and not before[-2].isspace() and before[-2] not in _OPENERS
    return False


def _space_after(text: str, after: str) -> bool:
    if not after or not text or text[-1].isspace() or text[-1] in _OPENERS:
        return False
    return after[0].isalnum() or after[0] in _STARTS_WORD


def fit_to_cursor(
    text: str, before: str | None, after: str | None, *, short_words: int = 3, keep: Iterable[str] = (),
) -> Fit:
    """Fit `text` to the cursor. `before` and `after` are the few characters on each side of it,
    or None when they could not be read; see the module docstring for the rules."""
    if not text.strip():
        return Fit(text)
    if before is None or after is None:
        cut = final_period(text) if 0 < short_words and word_count(text) <= short_words else -1
        if cut < 0:
            return Fit(text)
        return Fit(text[:cut] + text[cut + 1:], ["short"])

    rules: list[str] = []
    keep = set(keep)
    goes_on = sentence_goes_on(before)
    start_free = not _ends_with_break(text, start=True)
    end_free = not _ends_with_break(text, start=False)

    if goes_on and start_free:
        m = _FIRST_WORD.match(text)
        if m and m.group(2)[:1].isupper():
            word = m.group(2)
            if keeps_capital(word, keep):
                rules.append("kept_capital")
            else:
                at = m.start(2)
                text = text[:at] + word[0].lower() + text[at + 1:]
                rules.append("lower")

    following = after.lstrip(_SPACES)
    if end_free and following and following[0] not in _LINE_BREAKS:
        cut = final_period(text)
        if cut >= 0:
            if not goes_on and following[0].isupper():
                rules.append("kept_period")  # a whole sentence went in ahead of another
            else:
                text = text[:cut] + text[cut + 1:]
                rules.append("no_period")

    if start_free and _space_before(before, text):
        text = " " + text
        rules.append("space_before")
    if end_free and _space_after(text, after):
        text = text + " "
        rules.append("space_after")
    return Fit(text, rules)
