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


def test_counts_changes():
    assert fix_clock_times("At 10-15 or 10-30, then 5-10 people join.") == ("At 10:15 or 10:30, then 5-10 people join.", 2)
