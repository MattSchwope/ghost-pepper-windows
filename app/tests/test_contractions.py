import pytest

from gpw.contractions import expand_contractions


@pytest.mark.parametrize(
    "text, expected",
    [
        ("We don't have a start date yet.", "We do not have a start date yet."),
        ("Don't worry about it.", "Do not worry about it."),
        ("They won't need a clearance and can't relocate.", "They will not need a clearance and cannot relocate."),
        ("We're close, and you're on the list.", "We are close, and you are on the list."),
        ("I've sent it and we'll follow up.", "I have sent it and we will follow up."),
        ("It's a great fit. That's the plan.", "It is a great fit. That is the plan."),
        ("It's been a while.", "It has been a while."),
        ("She's already got an offer.", "She has already got an offer."),
        ("What's the rate? Here's the link.", "What is the rate? Here is the link."),
        ("I'd like to set up a call.", "I would like to set up a call."),
        ("I'd already sent the resume.", "I had already sent the resume."),
        ("I'd better check.", "I had better check."),
        ("I'd need the dates.", "I would need the dates."),
        ("They'd talked before.", "They had talked before."),
        ("It isn’t right. We’re set.", "It is not right. We are set."),  # curly apostrophes
        ("They don't know if we can?", "They do not know if we can?"),  # no subject after it
        ("DON'T SEND IT", "DO NOT SEND IT"),
        ("It's 10:15 and he's here.", "It is 10:15 and he is here."),
        ("He's built two teams and she's chatted with them.", "He has built two teams and she has chatted with them."),
        ("He's put in his notice.", "He has put in his notice."),
        ("He's done a great job.", "He has done a great job."),
        ("He's done. She's done with it.", "He is done. She is done with it."),
        ("He's interested and she's cleared.", "He is interested and she is cleared."),
        ("It's called the portal and that's known.", "It is called the portal and that is known."),
        ("You'd heard of it.", "You had heard of it."),
    ],
)
def test_contractions_are_spelled_out(text, expected):
    assert expand_contractions(text)[0] == expected


@pytest.mark.parametrize(
    "text",
    [
        "I'm free at 2.",  # kept by default
        "Dana's resume and the team's notes.",  # possessives
        "Let's talk at 3 o'clock.",
        "Y'all are set. It ain't so.",
        "The client's site, Kelli's call, James' role.",
        "No contractions here.",
        "Why don't we meet Tuesday?",  # "why do not we" reads wrong
        "Can't you make it at 2?",
        "That is ok, isn’t it?",
        "Didn't they say Friday?",
    ],
)
def test_these_stay(text):
    assert expand_contractions(text) == (text, 0)


def test_the_keep_list_decides():
    assert expand_contractions("I'm in, and it's fine.", keep=[]) == ("I am in, and it is fine.", 2)
    assert expand_contractions("I'm in, and it's fine.", keep=["I'm", "it’s"]) == ("I'm in, and it's fine.", 0)


def test_count():
    assert expand_contractions("We don't know. They're out.")[1] == 2
