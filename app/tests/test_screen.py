"""The screen-names worker with a fake window. No UI Automation, no other apps."""

import threading
import time

import pytest

from gpw.screen import CursorContext, ScreenReader, mark_line_start, skipped

SCREEN_TEXT = "From: Shawn Mulcahy\nPrivate: the salary is 180k and the start date is March 3."


class FakeWindow:
    def __init__(self, app="OUTLOOK.EXE", title="Inbox - Outlook", text=SCREEN_TEXT, delay=0.0, gate=None):
        self.app, self.title, self._text, self.delay, self.gate = app, title, text, delay, gate
        self.reads = 0

    def text(self):
        self.reads += 1
        if self.gate is not None:
            self.gate.wait(5)
        time.sleep(self.delay)
        return self._text


class CursorWindow(FakeWindow):
    """A window with a text box: `before` and `after` are the text on each side of the cursor."""

    def __init__(self, before="This is", after=" of the plan", status="ok", **kwargs):
        super().__init__(**kwargs)
        self.context = CursorContext(status, before, after)
        self.cursor_reads = 0

    def cursor(self):
        self.cursor_reads += 1
        return self.context


class FakeWindowReader:
    def __init__(self, window):
        self.window = window
        self.thread = None

    def foreground(self):
        self.thread = threading.current_thread().name
        return self.window


@pytest.fixture
def make_reader():
    readers = []

    def factory(window=None, skip=("1Password.exe",), reader=None, **options):
        fake = reader or FakeWindowReader(window or FakeWindow())
        screen = ScreenReader(lambda: fake, skip, **options)
        readers.append(screen)
        return screen, fake

    yield factory
    for screen in readers:
        screen.close()


def test_reads_names_on_its_own_thread_and_keeps_only_names(make_reader):
    screen, fake = make_reader()
    result = screen.collect(screen.begin(), time.perf_counter() + 2)
    assert result.status == "ok" and result.app == "OUTLOOK.EXE"
    assert result.names.names == ["Shawn Mulcahy"] and result.found == 1
    assert fake.thread.startswith("gpw-screen")
    # Nothing but the names comes back: no sentence of the window text survives the read.
    assert "salary" not in repr(result) and "180k" not in repr(result)


@pytest.mark.parametrize(
    "app, title, skip, out",
    [
        ("1Password.exe", "Vault", ["1password.exe"], True),
        ("chrome.exe", "Chase Online - Google Chrome", ["Chase"], True),
        ("chrome.exe", "Gmail - Google Chrome", ["Chase", "1Password.exe"], False),
        ("chrome.exe", "1Password.exe notes", ["1Password.exe"], False),  # an .exe entry only matches the program
        ("OUTLOOK.EXE", "Inbox", ["", "  "], False),
    ],
)
def test_skipped(app, title, skip, out):
    assert skipped(app, title, skip) is out


def test_skipped_apps_are_never_read(make_reader):
    window = FakeWindow(app="KeePassXC.exe")
    screen, _ = make_reader(window, skip=["KeePassXC.exe"])
    result = screen.collect(screen.begin(), time.perf_counter() + 2)
    assert result.status == "skipped" and result.found == 0 and window.reads == 0


def test_a_slow_read_comes_back_late_at_the_deadline(make_reader):
    gate = threading.Event()
    screen, _ = make_reader(FakeWindow(gate=gate))
    future = screen.begin()
    started = time.perf_counter()
    result = screen.collect(future, started + 0.05)
    assert result.status == "late" and time.perf_counter() - started < 0.2
    assert screen.begin() is None  # still reading: the next dictation goes without, rather than queue
    assert screen.collect(None, time.perf_counter()).status == "busy"
    gate.set()
    future.names.result(2)
    assert screen.begin() is not None


def test_no_window_and_unreadable_windows(make_reader):
    class Nothing:
        def foreground(self):
            return None

    screen, _ = make_reader(reader=Nothing())
    assert screen.collect(screen.begin(), time.perf_counter() + 2).status == "no_window"

    class Broken(FakeWindow):
        def text(self):
            raise OSError("COM error")

    screen, _ = make_reader(Broken())
    result = screen.collect(screen.begin(), time.perf_counter() + 2)
    assert result.status == "error" and result.app == "OUTLOOK.EXE"


def test_turns_itself_off_without_ui_automation(caplog):
    def broken():
        raise ImportError("No module named 'comtypes'")

    screen = ScreenReader(broken)
    try:
        assert screen.collect(screen.begin(), time.perf_counter() + 2).status == "off"
        assert screen.available is False and screen.begin() is None
        assert screen.collect(None, time.perf_counter()).status == "off"
    finally:
        screen.close()
    assert "pip install" in caplog.text


# -- the text around the cursor (cursor_fit) --


def test_reads_the_cursor_and_keeps_its_text_out_of_repr(make_reader):
    window = CursorWindow()
    screen, _ = make_reader(window, read_cursor=True)
    result = screen.collect(screen.begin(), time.perf_counter() + 2)
    assert result.status == "ok" and result.names.names == ["Shawn Mulcahy"]
    assert result.cursor.status == "ok" and (result.cursor.before, result.cursor.after) == ("This is", " of the plan")
    assert "This is" not in repr(result) and "of the plan" not in repr(result)


def test_a_late_names_read_still_brings_the_cursor(make_reader):
    gate = threading.Event()
    screen, _ = make_reader(CursorWindow(gate=gate), read_cursor=True)
    pending = screen.begin()
    pending.cursor.result(2)  # the cursor is read first and published on its own
    result = screen.collect(pending, time.perf_counter() + 0.05)
    assert result.status == "late" and result.cursor.status == "ok" and result.cursor.before == "This is"
    gate.set()
    assert pending.names.result(2).cursor.status == "off"  # the kept future never holds the cursor text


def test_cursor_only_when_screen_names_are_off(make_reader):
    window = CursorWindow()
    screen, _ = make_reader(window, read_names=False, read_cursor=True)
    result = screen.collect(screen.begin(), time.perf_counter() + 2)
    assert result.status == "off" and result.found == 0 and window.reads == 0
    assert result.cursor.status == "ok" and result.app == "OUTLOOK.EXE"


def test_skipped_apps_give_no_cursor(make_reader):
    window = CursorWindow(app="KeePassXC.exe")
    screen, _ = make_reader(window, skip=["KeePassXC.exe"], read_cursor=True)
    result = screen.collect(screen.begin(), time.perf_counter() + 2)
    assert result.cursor.status == "skipped" and window.cursor_reads == 0


def test_cursor_off_by_default_none_without_a_text_box_and_error_when_it_fails(make_reader):
    window = CursorWindow()
    screen, _ = make_reader(window)
    assert screen.collect(screen.begin(), time.perf_counter() + 2).cursor.status == "off"
    assert window.cursor_reads == 0

    screen, _ = make_reader(FakeWindow(), read_cursor=True)  # a window with no cursor() to call
    assert screen.collect(screen.begin(), time.perf_counter() + 2).cursor.status == "none"

    class Broken(CursorWindow):
        def cursor(self):
            raise OSError("COM error")

    screen, _ = make_reader(Broken(), read_cursor=True)
    result = screen.collect(screen.begin(), time.perf_counter() + 2)
    assert result.status == "ok" and result.cursor.status == "error"


def test_no_read_means_no_cursor(make_reader):
    screen, _ = make_reader(CursorWindow(), read_cursor=True)
    assert screen.collect(None, time.perf_counter()).cursor.status == "busy"

    class Nothing:
        def foreground(self):
            return None

    screen, _ = make_reader(reader=Nothing(), read_cursor=True)
    assert screen.collect(screen.begin(), time.perf_counter() + 2).cursor.status == "no_window"


@pytest.mark.parametrize(
    "before, at_line_start, expected",
    [
        ("Hi Mikel,", True, "Hi Mikel,\n"),  # blank line under the greeting: Chrome left the break out
        ("Hi Mikel,\n", True, "Hi Mikel,\n"),  # the break is already there
        ("the plan is ", True, "the plan is "),  # start of a wrapped line: still mid-sentence
        ("Hi Mikel,", False, "Hi Mikel,"),  # end of the line
        ("", True, ""),  # empty box
    ],
)
def test_mark_line_start(before, at_line_start, expected):
    assert mark_line_start(before, at_line_start) == expected


def test_a_blank_line_under_a_greeting_gets_no_space_or_lowercase():
    from gpw.cursor_fit import fit_to_cursor

    fit = fit_to_cursor("Thanks for the call.", mark_line_start("Hi Mikel,", True), "\n")
    assert fit.text == "Thanks for the call."
