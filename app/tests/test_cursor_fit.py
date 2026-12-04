"""Fitting a dictation to the text around the cursor (cursor_fit.py). Pure functions only."""

import pytest

from gpw.cursor_fit import fit_to_cursor, final_period, keeps_capital, sentence_goes_on


def fit(text, before, after, **kwargs):
    return fit_to_cursor(text, before, after, **kwargs).text


# -- the cursor in the middle of a line --


def test_words_added_mid_sentence_lose_the_capital_and_period_and_get_a_space():
    # The complaint: "This is| of the plan" pasted "This isA big part. of the plan".
    result = fit_to_cursor("A big part.", "This is", " of the plan")
    assert result.text == " a big part"
    assert result.rules == ["lower", "no_period", "space_before"]


def test_a_space_on_whichever_side_needs_one():
    assert fit("Really.", "it is ", "good") == "really "  # after the space, right before a word
    assert fit("Really.", "it is", "good") == " really "  # both sides touch a word
    assert fit("Really.", "it is ", " good") == "really"  # spaces on both sides already


def test_punctuation_right_after_the_cursor_gets_no_space():
    assert fit("Big.", "the", ", and then") == " big"
    assert fit("Big.", "the", ". Then") == " big"


def test_end_of_a_line_keeps_the_period():
    assert fit("We should ship.", "I think", "") == " we should ship."
    assert fit("We should ship.", "I think ", "\nNext line") == "we should ship."
    assert fit("We should ship.", "I think ", "   \r\n") == "we should ship."


def test_start_of_a_sentence_or_an_empty_box_keeps_both():
    assert fit_to_cursor("Next we ship.", "", "").rules == []
    assert fit("Next we ship.", "", "") == "Next we ship."
    assert fit("Next we ship.", "Done. ", "") == "Next we ship."
    assert fit("Next we ship.", "Done.", "") == " Next we ship."
    assert fit("Next we ship.", "Really? ", "") == "Next we ship."
    assert fit("Next we ship.", "Notes\n", "") == "Next we ship."


def test_a_sentence_put_in_ahead_of_another_keeps_its_period():
    result = fit_to_cursor("We ate.", "Done. ", "Then we left.")
    assert result.text == "We ate. " and result.rules == ["kept_period", "space_after"]
    assert fit("We ate.", "", "Then we left.") == "We ate. "
    # Before lowercase text, the sentence is cut in two by what you add: no period.
    assert fit("Hello.", "", "world") == "Hello "


def test_mid_sentence_before_a_capitalized_word_drops_the_period():
    assert fit("Mike and.", "Tell", " Shawn about it.") == " Mike and"  # a known first name keeps its capital
    assert fit("Also.", "Tell", " Shawn about it.") == " also"


def test_question_and_exclamation_marks_stay():
    assert fit("Right?", "it is ", " he asked") == "right?"
    assert fit("Wow!", "and then ", " it fell") == "wow!"


def test_abbreviations_and_ellipses_keep_their_period():
    assert fit("In the U.S.", "we sell ", " and abroad") == "in the U.S."
    assert fit("At 5 p.m.", "meet ", " sharp") == "at 5 p.m."
    assert fit("Some pens, paper, etc.", "bring ", " to class") == "some pens, paper, etc."
    assert fit("And then...", "so ", " nothing") == "and then..."


def test_multi_sentence_dictation_mid_line():
    assert fit("We left. It was late.", "and ", " then") == "we left. It was late"


def test_line_breaks_at_the_edges_stay_as_spoken():
    assert fit("\nNew item.", "the list", " here") == "\nNew item"
    assert fit("Last item.\n", "the list", " here") == " last item.\n"


# -- what keeps its capital --


@pytest.mark.parametrize(
    "word",
    ["I", "I'm", "I’ll", "I've", "I'd", "NASA", "OK", "McDonald", "Monday", "March", "December",
     "Microsoft", "Teams", "Zoom", "Shawn", "Kelli", "Mark", "Grace", "Honolulu", "Chicago", "Camp", "Kavaliro"],
)
def test_keeps_capital(word):
    assert keeps_capital(word)


@pytest.mark.parametrize(
    "word",
    ["Maybe", "The", "A", "Really", "Will", "May", "Don't", "Don\u2019t", "Probably", "Also", "Big", "We", "Some"],
)
def test_lowercased(word):
    assert not keeps_capital(word)


def test_a_city_mid_sentence_keeps_its_capital():
    # 2026-12-01: "Honolulu, TSSCI." pasted "honolulu, TS/SCI." Only common lowercase words go lowercase.
    result = fit_to_cursor("Honolulu, TS/SCI.", "located in ", "")
    assert result.text == "Honolulu, TS/SCI." and result.rules == ["kept_capital"]
    assert fit("Camp Smith.", "meet at ", " on Friday") == "Camp Smith"


def test_dictionary_terms_and_names_on_screen_keep_their_capital():
    assert keeps_capital("Kavaliro", {"Kavaliro"})
    # A common word that is someone's name on screen or in the dictionary keeps its capital too.
    assert keeps_capital("Will", {"Will"}) and not keeps_capital("Will")
    result = fit_to_cursor("Will said.", "ask", " know", keep={"Will"})
    assert result.text == " Will said" and result.rules[0] == "kept_capital"


def test_possessive_names_keep_their_capital():
    # Codex on #13: "Shawn's team." after "ask " must not become "shawn's team".
    assert fit("Shawn's team.", "ask ", " today") == "Shawn's team"
    assert keeps_capital("Will's", {"Will"}) and keeps_capital("Will’s", {"Will"})
    assert keeps_capital("James'", {"James"})
    result = fit_to_cursor("Will's desk.", "near ", " now", keep={"Will"})
    assert result.text == "Will's desk" and result.rules[0] == "kept_capital"
    # A possessive is never lowercased through its base word: Frank's is someone's, not frank.
    assert keeps_capital("Frank's") and keeps_capital("Bill's")
    # Contractions are listed whole and still go lowercase.
    assert not keeps_capital("It's") and not keeps_capital("That’s") and not keeps_capital("Let's")


def test_i_and_names_stay_mid_sentence():
    assert fit("I don't.", "and", " know") == " I don't"
    assert fit("Shawn.", "tell", " about it") == " Shawn"
    assert fit("NASA.", "ask", " today") == " NASA"


# -- what counts as mid-sentence --


@pytest.mark.parametrize(
    "before, goes_on",
    [
        ("This is", True), ("This is ", True), ("we have 3", True), ("first,", True), ("first, ", True),
        ("this; ", True), ("well — ", True), ("well -", True),
        ("", False), ("   ", False), ("Done.", False), ("Done. ", False), ("Really?", False), ("Wow! ", False),
        ("Note:", False), ("Hello\n", False), ('he said "no"', False), ("(", False),
        ("Notes:\n- ", False), ("• ", False),
    ],
)
def test_sentence_goes_on(before, goes_on):
    assert sentence_goes_on(before) is goes_on


@pytest.mark.parametrize(
    "text, index",
    [("Park.", 4), ("Park. ", 4), ("Park", -1), ("Park?", -1), ("U.S.", -1), ("etc.", -1), ("Wait...", -1),
     ('He said "stop."', -1), ("Version 3.5.", -1), ("Dr.", -1), ("Inc.", -1), ("No.", 2)],
)
def test_final_period(text, index):
    assert final_period(text) == index


# -- when the cursor could not be read --


def test_unread_cursor_drops_the_period_on_short_dictations_only():
    result = fit_to_cursor("Sounds good.", None, None)
    assert result.text == "Sounds good" and result.rules == ["short"]
    assert fit("Okay.", None, None) == "Okay"
    assert fit("Big red dog.", None, None) == "Big red dog"
    assert fit("This one is longer.", None, None) == "This one is longer."  # 4 words
    assert fit("Got it?", None, None) == "Got it?"
    assert fit("The U.S.", None, None) == "The U.S."


def test_short_words_setting():
    assert fit("This one is longer.", None, None, short_words=4) == "This one is longer"
    assert fit("Okay.", None, None, short_words=0) == "Okay."  # 0 turns the rule off


def test_empty_text_is_left_alone():
    assert fit_to_cursor("", "a", "b").text == ""
    assert fit_to_cursor("  ", None, None).rules == []
