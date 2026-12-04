"""Fit a dictation to the text around the cursor, so a few words added mid-sentence read right.

GPT-Transcribe always writes a sentence: a capital first word and a period at the end. That is
right at the start of a sentence or in an empty box, and wrong when you add a couple of words in
the middle of a line ("This is | of the plan" pasted "This isA big part. of the plan"). At key
down the screen worker reads a few characters on each side of the cursor (screen.CursorContext).
They stay in memory for this one dictation: never logged, stored or sent. Only the names of the
rules that fired are logged.

Rules, in the order they run:
  lower         the cursor sits after text that does not end a sentence (a word, a number, a comma,
                a dash): lowercase the first word if it is a common lowercase word (LOWERCASE_WORDS:
                the, maybe, really, big). Anything else keeps its capital: a city, a name, a term.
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

from .name_data import COMMON_WORDS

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

# Capitalized even mid-sentence, though name_data.COMMON_WORDS lists them (they are common on screen):
# days, months, products and first names.
KEEP_CAPITAL = frozenset({
    "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday",
    "january", "february", "march", "april", "june", "july", "august", "september", "october",
    "november", "december",
    "chrome", "copilot", "edge", "excel", "firefox", "gmail", "google", "linkedin", "microsoft", "notepad",
    "onedrive", "onenote", "outlook", "powerpoint", "safari", "sharepoint", "slack", "teams", "webex",
    "windows", "zoom",
    "al", "ai", "grace", "joy", "mark", "rose",
})

# Ordinary words that open a few words added mid-sentence. Only these are lowercased there: a word
# not listed (Honolulu, Camp, Kavaliro) keeps the capital the speech model gave it. Missing a word
# here costs a stray capital, as before this feature; lowercasing a city costs a wrong word.
_MORE_LOWERCASE = """
    a an the this that these those some any each every all both either neither no another other others
    such much many more most few fewer less least several enough own same whole half
    me my mine you your yours he him his she her hers it its we us our ours they them their theirs
    one ones someone somebody something somewhere anyone anybody anything anywhere everyone everybody
    everything everywhere nobody nothing nowhere none myself yourself himself herself itself ourselves
    themselves who whom whose what which where when why how whatever whichever whoever whenever wherever
    about above across after against along alongside among amongst around as at before behind below
    beneath beside besides between beyond by despite down during except for from in inside into like
    near of off on onto out outside over past since through throughout till to toward towards under
    underneath unlike until up upon via with within without per plus minus versus
    and but or nor so yet because although though while whereas if unless whether once than then
    else otherwise instead also just really very quite rather pretty fairly maybe perhaps probably
    possibly definitely certainly actually basically honestly hopefully obviously clearly simply
    usually often sometimes always never ever already still soon later now today tomorrow yesterday
    tonight again almost nearly only even especially mostly mainly generally specifically currently
    recently finally eventually quickly slowly immediately together however therefore anyway too well
    not yes okay sure absolutely exactly fully totally completely entirely partly somewhat
    approximately roughly directly personally unfortunately fortunately apparently essentially
    literally seriously typically ideally naturally originally initially previously afterwards
    meanwhile overall first second third next last lastly earlier further furthermore moreover
    nevertheless regardless likely unlikely here there there's that's it's let's
    is are was were be been being am do does did done doing have has had having will would shall
    should can could may might must need needs needed want wants wanted get gets got gotten getting
    go goes going went gone make makes made making take takes took taken taking see sees saw seen
    know knows knew known think thinks thought say says said tell tells told ask asks asked give
    gives gave given come comes came coming find finds found use uses using work works worked
    working call calls called try tries tried trying feel felt keep keeps kept let lets put puts
    seem seems seemed help helps helped show shows showed shown hear heard play run runs ran move
    moved live lives lived believe bring brings brought happen happened happens write wrote written
    sit stand lose lost pay paid meet meets met include includes included including continue set
    learn change changed lead led understand watch follow stop create speak spoke read allow add
    added spend spent grow open opened walk win offer offered remember love loved consider
    considered considering appear buy bought wait waiting serve send sent expect expected build built
    stay stayed fall cut reach remain suggest suggested raise pass sell require required report
    decide decided pull check checked start started starting finish finished plan planned hope
    hoped like liked look looks looked looking sounds sound mean means meant guess
    good great new old big small little large long short high low early late important different
    same right wrong real true false best better worse worst free full nice quick easy hard possible
    available current recent local final main only top bottom open closed ready busy happy glad sorry
    able interested excited sure fine clear strong solid perfect awesome amazing cool super
    part way time year day week month hour minute people person thing things job role position
    company client candidate candidates interview meeting email message note salary rate location
    office site onsite remote hybrid contract project schedule list update question questions answer
    info information details experience background resume skills clearance date morning afternoon
    evening night weekend couple lot bit number point case kind sort type side place area home house
    room school business money problem issue reason idea fact end rest team teams
    hi hello hey thanks thank please wow oh ah
    don't doesn't didn't can't cannot won't wouldn't shouldn't couldn't isn't aren't wasn't weren't
    haven't hasn't hadn't we're we've we'll we'd you're you've you'll you'd they're they've they'll
    they'd he's she's what's who's where's how's
"""
LOWERCASE_WORDS = (COMMON_WORDS | frozenset(_MORE_LOWERCASE.split())) - KEEP_CAPITAL - {"i"}

_I_FORMS = re.compile(r"I(?:['’](?:m|ll|ve|d))?")
_POSSESSIVE = re.compile(r"(.+?)['’]s?")  # Shawn's, Will’s, James'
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
    """True when the word stays capitalized mid-sentence: anything but a common lowercase word
    (LOWERCASE_WORDS), and always I, acronyms and the words in `keep` (dictionary terms, preferred
    spellings, names on screen), possessives included: Will's when Will is in `keep`."""
    if not word[:1].isupper():
        return True  # nothing to lowercase
    if _I_FORMS.fullmatch(word) or any(ch.isupper() for ch in word[1:]):
        return True  # I, I'm; NASA, McDonald, OK
    possessive = _POSSESSIVE.fullmatch(word)
    if word in keep or (possessive is not None and possessive.group(1) in keep):
        return True
    # Exact lookup only: a possessive is not lowercased by its base word (Frank's and Bill's stay), and
    # contractions are listed as they are (it's, that's, let's).
    return word.casefold().replace("’", "'") not in LOWERCASE_WORDS  # Honolulu, Camp, Shawn stay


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
