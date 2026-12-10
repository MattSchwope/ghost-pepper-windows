"""Spell out contractions for a professional tone: don't -> do not, we're -> we are.

cleanup.expand_contractions turns it on; cleanup.keep_contractions lists the ones that stay
(I'm by default). Only pronoun and question-word contractions change, so a possessive
(Dana's, the team's) never does, and neither do let's, y'all, o'clock or ain't.

Two endings have two meanings, settled by the next word:
  's  is, or has before been / got / gotten / had   (it's been -> it has been)
  'd  would, or had before a past participle        (I'd sent -> I had sent; I'd like -> I would like)
"""

from __future__ import annotations

import re
from typing import Iterable

NEGATIVES = {
    "don't": "do not", "doesn't": "does not", "didn't": "did not",
    "isn't": "is not", "aren't": "are not", "wasn't": "was not", "weren't": "were not",
    "haven't": "have not", "hasn't": "has not", "hadn't": "had not",
    "won't": "will not", "wouldn't": "would not", "can't": "cannot", "couldn't": "could not",
    "shouldn't": "should not", "mustn't": "must not", "needn't": "need not", "shan't": "shall not",
    "mightn't": "might not",
}

_HOSTS = {
    "m": ({"i"}, "am"),
    "re": ({"you", "we", "they", "who", "what", "where", "how", "there", "here"}, "are"),
    "ve": ({"i", "you", "we", "they", "who", "what", "where", "there", "would", "could", "should",
            "might", "must"}, "have"),
    "ll": ({"i", "you", "he", "she", "it", "we", "they", "that", "there", "who", "what", "this"}, "will"),
    "d": ({"i", "you", "he", "she", "it", "we", "they", "that", "there", "who", "what"}, None),
    "s": ({"it", "that", "there", "here", "what", "who", "where", "how", "he", "she", "when", "why",
           "this"}, None),
}

_HAS_NEXT = {"been", "got", "gotten", "had"}
_PARTICIPLES = {
    "been", "had", "done", "gone", "seen", "got", "gotten", "taken", "given", "made", "known",
    "become", "come", "sent", "spoken", "written", "heard", "told", "said", "met", "left", "found",
    "thought", "brought", "bought", "kept", "lost", "paid", "put", "read", "run", "set", "felt",
    "forgotten", "chosen", "begun", "eaten", "driven", "flown", "grown", "shown", "won", "built",
}
_ED_BASES = {"need", "feed", "proceed", "exceed", "succeed", "speed", "heed", "shed", "embed", "bed",
             "wed", "red", "seed", "breed", "bleed", "weed"}
_ADVERBS = {"already", "just", "never", "ever", "not", "also", "really", "only", "actually", "probably",
            "both", "all", "definitely", "certainly", "still", "recently", "since"}

_APOS = "'’"
_TOKEN = re.compile(r"(?<![\w'’])([A-Za-z]+)['’]([A-Za-z]+)(?![\w'’])")
_NEXT_WORDS = re.compile(r"[A-Za-z]+")


def _key(word: str) -> str:
    return word.casefold().replace("’", "'")


def _match_case(source: str, text: str) -> str:
    if len(source) > 1 and source.isupper():
        return text.upper()
    if source[:1].isupper():
        return text[:1].upper() + text[1:]
    return text


def _next_word(rest: str) -> str:
    words = [w.casefold() for w in _NEXT_WORDS.findall(rest[:60])][:2]
    if words and words[0] in _ADVERBS and len(words) > 1:
        return words[1]
    return words[0] if words else ""


def _is_participle(word: str) -> bool:
    return word in _PARTICIPLES or (len(word) > 3 and word.endswith("ed") and word not in _ED_BASES)


# He's built, she's chatted, who's done it: has. It's called, that's known: is (it does nothing itself).
_PEOPLE = {"he", "she", "who"}
# Past participles that describe a person: he's interested, she's cleared. Is.
_DESCRIBING = {
    "interested", "experienced", "qualified", "located", "based", "cleared", "married", "retired",
    "involved", "excited", "committed", "focused", "skilled", "certified", "licensed", "employed",
    "unemployed", "trained", "prepared", "scheduled", "booked", "tired", "concerned", "worried",
    "supposed", "used", "allowed", "considered", "known", "called", "named", "set", "related",
    "required", "expected", "pleased", "satisfied", "situated", "stationed", "deployed",
    "assigned", "detailed", "hired", "placed", "engaged", "dedicated", "motivated", "relocated",
}


def _done_and_over(word: str, rest: str) -> bool:
    """He's done. / she's done with it: finished, so is."""
    return word == "done" and re.match(r"\s*done\b\s*(?:[^\w\s]|with\b|$)", rest, re.IGNORECASE) is not None


_SUBJECTS = {"i", "you", "he", "she", "it", "we", "they", "there", "that", "this"}


def _asks(rest: str) -> bool:
    """True when a subject follows and the sentence ends in a question mark: "why don't we meet?"
    reads wrong as "why do not we meet?", so the contraction stays."""
    words = _NEXT_WORDS.findall(rest[:20])
    if not words or words[0].casefold() not in _SUBJECTS:
        return False
    end = re.search(r"[.?!\n]", rest)
    return end is not None and end.group(0) == "?"


def _expansion(host: str, ending: str, rest: str) -> str | None:
    """The spelled-out form of host'ending, lowercase except I, or None to leave it."""
    whole = f"{host.casefold()}'{ending.casefold()}"
    if whole in NEGATIVES:
        return None if _asks(rest) else NEGATIVES[whole]
    hosts, word = _HOSTS.get(ending.casefold(), (set(), None))
    if host.casefold() not in hosts:
        return None
    if word is None:
        nxt = _next_word(rest)
        if ending.casefold() == "s":
            person = host.casefold() in _PEOPLE and _is_participle(nxt) and not _done_and_over(nxt, rest)
            word = "has" if nxt in _HAS_NEXT or (person and nxt not in _DESCRIBING) else "is"
        elif nxt == "better" or _is_participle(nxt):
            word = "had"
        else:
            word = "would"
    base = "I" if host.casefold() == "i" else host.casefold()
    return f"{base} {word}"


def expand_contractions(text: str, keep: Iterable[str] = ("I'm",)) -> tuple[str, int]:
    """(text with contractions spelled out, how many changed). Words in `keep` stay as they are."""
    kept = {_key(k) for k in keep}
    out: list[str] = []
    pos = 0
    count = 0
    for m in _TOKEN.finditer(text):
        token, host, ending = m.group(0), m.group(1), m.group(2)
        if _key(token) in kept:
            continue
        full = _expansion(host, ending, text[m.end():])
        if full is None:
            continue
        out.append(text[pos:m.start()])
        out.append(_match_case(token, full))
        pos = m.end()
        count += 1
    out.append(text[pos:])
    return "".join(out), count
