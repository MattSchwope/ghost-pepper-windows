import pytest

from gpw.clock_times import fix_clock_times


@pytest.mark.parametrize(
    "heard, wanted",
    [
        # The dictation that started this: a time clue in the sentence before.
        (
            "We have our morning stand up every day at 10 a.m. I could probably do 10-15, 10-20 right around then.",
            "We have our morning stand up every day at 10 a.m. I could probably do 10:15, 10:20 right around then.",
        ),
        ("Can we do 2-30 tomorrow?", "Can we do 2:30 tomorrow?"),
        ("Let's meet at 10-15.", "Let's meet at 10:15."),
        ("Call me at 3-45 or 4-15 Eastern.", "Call me at 3:45 or 4:15 Eastern."),
        ("I'm free 10-15 a.m. on Monday", "I'm free 10:15 a.m. on Monday"),
        ("How about 9-30am", "How about 9:30am"),
        ("Does 11-00 work?", "Does 11:00 work?"),
        ("The interview is 1-30 your time.", "The interview is 1:30 your time."),
        ("Let's say 10-45 in the morning for the call.", "Let's say 10:45 in the morning for the call."),
        ("I can do 4-15 on Friday.", "I can do 4:15 on Friday."),
        ("Need to be done by 5-30.", "Need to be done by 5:30."),
        # Count words before it, but the time itself is pinned: a.m., a time zone, "at", "11-00".
        ("Can we meet between 10-15 and 10-45 a.m. tomorrow?", "Can we meet between 10:15 and 10:45 a.m. tomorrow?"),
        ("Let's meet from 9-30 to 10-15 a.m.", "Let's meet from 9:30 to 10:15 a.m."),
        ("Between 10-15 and 11-00 works for the call.", "Between 10:15 and 11:00 works for the call."),
        ("We'll start around 10-15 Eastern tomorrow.", "We'll start around 10:15 Eastern tomorrow."),
        (
            "The number of people doesn't matter, let's meet at 10-15.",
            "The number of people doesn't matter, let's meet at 10:15.",
        ),
        # "is" / "should be" after something that is not counted.
        ("The meeting should be 10-15 tomorrow.", "The meeting should be 10:15 tomorrow."),
        ("It's 10-15 tomorrow, right?", "It's 10:15 tomorrow, right?"),
    ],
)
def test_times_get_a_colon(heard, wanted):
    assert fix_clock_times(heard)[0] == wanted


@pytest.mark.parametrize(
    "text",
    [
        # Ranges of things, even with a time clue close by.
        "Looking for 10-15 years of experience, can you call me tomorrow?",
        "I need 5-10 candidates for the meeting on Monday.",
        "I have 10-15 minutes before my call.",
        "I need 5-10 for the role tomorrow.",
        "We should see 10-15 people at the meeting.",
        "The rate is 10-15% higher than the call suggested at 10 a.m.",
        "They're paying $10-15 more an hour.",
        "The range is 160-180k. Let's talk at 2 p.m.",
        "It's 10-15k over budget, call me tomorrow.",
        # No time clue: a time is left as written rather than risk a range.
        "We'll hire about 10-15.",
        "Expect 10-15, maybe more.",
        # Not clock hours or minutes, or part of something bigger.
        "Dates: 12-15-2026 and the meeting at 2 p.m.",
        "Call 555-1234 tomorrow.",
        "Use 1-800-555-1234 for the call.",
        "Version 2-10.5 of the schedule.",
        "Score was 13-20 at the meeting.",
        "The 10-75 form is due at 3 p.m.",
        "Item 3-5 on the call agenda.",
    ],
)
def test_ranges_and_other_numbers_stay(text):
    assert fix_clock_times(text) == (text, 0)


@pytest.mark.parametrize(
    "text",
    [
        # The Codex finding: the count is named before the number, and "meeting" / "tomorrow" is close by.
        "For tomorrow's meeting, the number of candidates should be 5-10.",
        "The number of candidates, for tomorrow's meeting, should be 5-10.",
        "For the call tomorrow, the headcount's probably 5-10.",
        "The budget for tomorrow's call is 10-12.",
        "The budget for tomorrow is 20-30 thousand.",
        "At 10 a.m. the number of people is 5-10.",
        # A count word right before the number.
        "We need between 10-15 people for Monday's meeting.",
        "For Monday's meeting we need between 10-15.",
        "We expect around 10-15 tomorrow.",
        "We'll hire up to 10-15 tomorrow.",
        "We can take another 10-15 on Monday.",
        "Read pages 10-12, then we meet tomorrow.",
        # Numbers said together are judged together: the second is a count too.
        "Grade it from 1-10 or 1-12 tomorrow.",
    ],
)
def test_counts_named_before_the_number_stay(text):
    assert fix_clock_times(text) == (text, 0)


def test_counts_changes():
    assert fix_clock_times("At 10-15 or 10-30, then 5-10 people join.") == ("At 10:15 or 10:30, then 5-10 people join.", 2)
