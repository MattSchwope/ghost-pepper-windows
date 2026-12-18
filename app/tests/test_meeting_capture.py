"""Meeting capture tracks with fake devices and a fake clock. No audio device is opened."""

import struct
import threading
import time

import numpy as np
import pytest

from gpw.meeting_capture import (
    CaptureError,
    MeetingCapture,
    MixedTrack,
    Opened,
    TrackFile,
    TrackRecorder,
    WavAppender,
    align,
    open_track,
    peak_dbfs,
    to_mono,
    wav_header,
)
from gpw.mic_sessions import choose_mic

SR = 16_000
BLOCK = SR // 10


class Clock:
    def __init__(self, t=100.0):
        self.t = t

    def __call__(self):
        return self.t


class FakeRecorder:
    """Each record() takes block/SR seconds of the fake clock, like a real device."""

    def __init__(self, clock, value=0.25, stereo=False, errors=None, on_block=None):
        self.clock, self.value, self.stereo = clock, value, stereo
        self.errors = list(errors or [])
        self.on_block = on_block
        self.blocks = 0
        self.closed = False

    def record(self, frames):
        self.clock.t += frames / SR
        self.blocks += 1
        if self.on_block:
            self.on_block(self)
        if self.errors and self.errors[0] == self.blocks:
            self.errors.pop(0)
            raise OSError("device unplugged")
        block = np.full(frames, self.value, dtype=np.float32)
        return np.stack([block, block], axis=1) if self.stereo else block

    def close(self):
        self.closed = True


def test_wav_header_is_16_bit_mono():
    header = wav_header(SR, SR)
    assert len(header) == 44 and header[:4] == b"RIFF" and header[8:16] == b"WAVEfmt "
    assert struct.unpack("<HHIIHH", header[20:36]) == (1, 1, SR, SR * 2, 2, 16)
    assert struct.unpack("<I", header[40:44])[0] == SR * 2


def test_appender_round_trip_through_trackfile(tmp_path):
    path = tmp_path / "me.wav"
    w = WavAppender(path, SR, Clock())
    w.write(np.full(SR, 0.5, dtype=np.float32))
    w.write_silence(SR // 2)
    w.close()
    track = TrackFile(path)
    assert track.frames == SR + SR // 2 and track.seconds == pytest.approx(1.5)
    assert track.read(0, 10) == pytest.approx(np.full(10, 0.5), abs=1e-4)
    assert np.all(track.read_seconds(1.0, 1.5) == 0)
    assert sum(len(b) for b in track.blocks(SR // 3)) == track.frames


def test_a_killed_capture_keeps_everything_written(tmp_path):
    """The service was killed mid-call: the header still says 0 frames, but the audio is all there."""
    clock = Clock()
    path = tmp_path / "them.wav"
    w = WavAppender(path, SR, clock)
    w.write(np.full(SR * 3, 0.1, dtype=np.float32))
    w._f.flush()  # the OS has the bytes; no flush() of ours ever patched the header
    assert struct.unpack("<I", path.read_bytes()[40:44])[0] == 0
    track = TrackFile(path)
    assert track.seconds == pytest.approx(3.0)
    w.close()


def test_appender_patches_the_header_every_second(tmp_path):
    clock = Clock()
    path = tmp_path / "them.wav"
    w = WavAppender(path, SR, clock)
    clock.t += 1.5
    w.write(np.zeros(SR, dtype=np.float32))
    assert struct.unpack("<I", path.read_bytes()[40:44])[0] == SR * 2
    w.close()


def test_trackfile_refuses_other_files(tmp_path):
    bad = tmp_path / "x.wav"
    bad.write_bytes(b"not audio")
    with pytest.raises(ValueError):
        TrackFile(bad)


def test_align():
    tol = SR // 2
    assert align(0, 6400, 1600, tol, first=True) == (4800, 0)  # the device took 0.3 s to open
    assert align(4800, 6400, 1600, tol) == (0, 0)  # on time: the block starts where the track ends
    assert align(4800, 6400 + tol - 1, 1600, tol) == (0, 0)  # small drift is left alone
    assert align(4800, 6400 + SR, 1600, tol) == (SR, 0)  # a one-second gap becomes silence
    assert align(4800 + SR, 6400, 1600, tol) == (0, 1600)  # far ahead of the clock: drop, never more than the block
    assert align(4800 + 2000, 6400, 1600, 1000) == (0, 1600)


def test_helpers():
    assert peak_dbfs(np.zeros(5)) == -120.0
    assert peak_dbfs(np.array([0.5])) == pytest.approx(-6.02, abs=0.01)
    assert to_mono(np.array([[0.2, 0.4]], dtype=np.float32)).tolist() == pytest.approx([0.3])


def run_track(tmp_path, opens, *, hold=lambda: False, wait_for_sound=False, stop_after_blocks=30):
    """Run a TrackRecorder on this thread until it has read `stop_after_blocks` blocks in all."""
    clock = Clock()
    t0 = clock.t
    opened = []
    counter = {"blocks": 0}

    def open_device(_wanted):
        spec = opens[min(len(opened), len(opens) - 1)]
        clock.t += spec.get("open_seconds", 0.0)
        if spec.get("error"):
            opened.append(None)
            raise OSError("no device")
        if spec.get("gone"):
            opened.append(None)
            return None
        rec = FakeRecorder(clock, spec.get("value", 0.25), spec.get("stereo", False), spec.get("errors"),
                           on_block=lambda r: tick())
        opened.append(rec)
        return Opened(spec["id"], f"Device {spec['id']}", rec)

    def tick():
        counter["blocks"] += 1
        if counter["blocks"] >= stop_after_blocks:
            track._stop.set()

    track = TrackRecorder("them", open_device, tmp_path / "t.wav", t0, hold=hold, wait_for_sound=wait_for_sound,
                          clock=clock, sample_rate=SR)
    waits = []
    track._stop.wait = waits.append  # no real waiting between reopen attempts
    track._run()
    track.waits = waits
    wav = TrackFile(tmp_path / "t.wav") if (tmp_path / "t.wav").is_file() else None
    return track, wav, clock.t - t0, opened


def test_track_lines_up_with_the_clock_from_the_first_block(tmp_path):
    track, wav, elapsed, opened = run_track(tmp_path, [{"id": "A", "open_seconds": 0.3, "stereo": True}], stop_after_blocks=10)
    assert wav.frames == pytest.approx(elapsed * SR, abs=1)
    audio = wav.read(0, wav.frames)
    assert np.all(audio[: int(0.3 * SR)] == 0)  # silence while the device opened
    assert audio[-1] == pytest.approx(0.25, abs=1e-3)
    assert track.device_name == "Device A" and opened[0].closed
    assert track.loud_seconds == pytest.approx(1.0)


def test_an_output_gets_no_file_until_something_plays(tmp_path):
    track, wav, _, _ = run_track(tmp_path, [{"id": "A", "value": 0.0}], wait_for_sound=True)
    assert wav is None and track.seconds == 0 and track.loud_seconds == 0


def test_a_late_first_sound_still_lines_up_with_the_clock(tmp_path):
    clock = Clock()
    track = TrackRecorder("them-2", None, tmp_path / "t.wav", clock.t, wait_for_sound=True, clock=clock, sample_rate=SR)
    for _ in range(50):
        clock.t += 0.1
        track._place(np.zeros(BLOCK, dtype=np.float32))
    clock.t += 0.1
    track._place(np.full(BLOCK, 0.5, dtype=np.float32))
    track.writer.close()
    audio = TrackFile(tmp_path / "t.wav").read(0, 10**9)
    assert len(audio) == pytest.approx(5.1 * SR, abs=1)
    assert np.flatnonzero(audio)[0] == pytest.approx(5.0 * SR, abs=1)


def test_a_failing_device_is_retried_ever_more_slowly_and_logged_once(tmp_path, caplog):
    opens = [{"id": "A", "error": True}] * 8 + [{"id": "A"}]
    track, wav, _, _ = run_track(tmp_path, opens, stop_after_blocks=3)
    assert track.waits == [1, 2, 4, 8, 15, 15, 15] and wav.frames > 0
    assert caplog.text.count("could not open the device") == 1


def test_an_unplugged_device_is_waited_for_quietly(tmp_path, caplog):
    track, wav, _, opened = run_track(tmp_path, [{"id": "A", "errors": [3]}, {"gone": True}, {"gone": True}, {"id": "A"}],
                                      stop_after_blocks=10)
    assert len(opened) == 4 and track.waits == [2.0, 2.0] and wav.frames > 0
    assert caplog.text.count("WARNING") == 1


def test_device_error_reopens(tmp_path):
    track, wav, elapsed, opened = run_track(tmp_path, [{"id": "A", "errors": [5]}, {"id": "A"}], stop_after_blocks=20)
    assert len(opened) == 2 and track.reopens == 1
    assert wav.frames == pytest.approx(elapsed * SR, abs=BLOCK)


def test_hold_writes_silence_and_is_not_counted_as_loud(tmp_path):
    track, wav, _, _ = run_track(tmp_path, [{"id": "A"}], hold=lambda: True, stop_after_blocks=5)
    assert np.all(wav.read(0, wav.frames) == 0) and track.loud_seconds == 0


def test_tracks_on_one_clock_read_as_one(tmp_path):
    for name, start, end, value in (("them.wav", 0, 1, 0.25), ("them-2.wav", 2, 3, 0.5), ("them-3.wav", 2, 4, 0.75)):
        audio = np.zeros(SR * end, dtype=np.float32)
        audio[SR * start:] = value
        w = WavAppender(tmp_path / name, SR, Clock())
        w.write(audio)
        w.close()
    mixed = open_track(tmp_path, "them")
    assert isinstance(mixed, MixedTrack) and mixed.seconds == 4.0
    at = [float(mixed.read_seconds(t, t + 0.1)[0]) for t in (0.5, 1.5, 2.5, 3.5)]
    assert at == pytest.approx([0.25, 0.0, 1.0, 0.75], abs=1e-3)  # both at once is clipped, not wrapped
    assert sum(len(b) for b in mixed.blocks(SR * 3)) == mixed.frames and len(mixed.read(10**9, 5)) == 0
    assert open_track(tmp_path, "me") is None


class Tone:
    """A device that hands out blocks of one value in real time until it is unplugged."""

    def __init__(self, backend, device):
        self.backend, self.device = backend, device
        self.closed = False

    def record(self, frames):
        time.sleep(frames / SR)
        if self.device in self.backend.broken:
            raise OSError("device unplugged")
        return np.full(frames, self.backend.values.get(self.device, 0.0), dtype=np.float32)

    def close(self):
        self.closed = True
        self.backend.closed.append(self.device)


class FakeBackend:
    """Outputs and mics by name. `values` is what each one plays or hears; tests change it mid-call."""

    def __init__(self, outputs=("Speakers",), loopback_error=None, hang=(), values=None):
        self.connected = list(outputs)
        self.loopback_error = loopback_error
        self.hang = set(hang)
        self.release = threading.Event()
        self.values = {"Speakers": 0.3, "Desk mic": 0.2, "Headset mic": 0.1, **(values or {})}
        self.in_use = []
        self.broken = set()
        self.closed = []

    def outputs(self):
        return {name: name for name in self.connected}

    def open_loopback(self, device_id, sample_rate):
        if device_id in self.hang:
            self.release.wait(20)
        if self.loopback_error:
            raise self.loopback_error
        return Opened(device_id, device_id, Tone(self, device_id))

    def call_mics(self, programs):
        assert "chrome.exe" in programs
        return list(self.in_use)

    def open_mic(self, sample_rate, name=None):
        name = name or "Desk mic"
        if name in self.hang:
            self.release.wait(20)
        if name in self.broken:
            raise OSError("no such mic")
        return Opened(name, name, Tone(self, name))


@pytest.fixture
def fast(monkeypatch):
    monkeypatch.setattr("gpw.meeting_capture.DEVICE_CHECK_SECONDS", 0.05)
    monkeypatch.setattr("gpw.meeting_capture.SWITCH_WAIT_SECONDS", 0.4)


def until(check, timeout=5.0):
    deadline = time.monotonic() + timeout
    while not check():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.02)


def call(tmp_path, backend, **kwargs):
    return MeetingCapture(tmp_path / "m", backend, thread_init=None, call_programs=frozenset({"chrome.exe"}), **kwargs)


def test_the_call_is_recorded_whichever_output_it_plays_on(tmp_path, fast):
    """The 2026-12-16 meeting: the call played on the headset while Windows' default was the speakers."""
    backend = FakeBackend(["Speakers", "Headset"], values={"Speakers": 0.0, "Headset": 0.3})
    capture = call(tmp_path, backend)
    capture.start()
    until(lambda: capture.call_audio().get("Headset", 0) >= 0 and capture.outputs["Headset"].seconds > 0.3)
    capture.stop()
    them = open_track(tmp_path / "m", "them")
    assert them.read(them.frames - 100, 100) == pytest.approx(np.full(100, 0.3), abs=1e-3)
    assert [p.name for p in (tmp_path / "m").glob("them*.wav")] == ["them-2.wav"]  # the silent speakers left no file
    assert capture.device_names()["them"] == "Speakers + Headset"


def test_switching_to_a_headset_plugged_in_mid_call(tmp_path, fast):
    backend = FakeBackend(["Speakers"])
    capture = call(tmp_path, backend)
    capture.start()
    until(lambda: capture.outputs["Speakers"].seconds > 0.3)
    backend.values.update({"Speakers": 0.0, "Headset": 0.5})
    backend.connected.append("Headset")
    until(lambda: "Headset" in capture.outputs and capture.outputs["Headset"].seconds > 0.6)
    capture.stop()
    them = open_track(tmp_path / "m", "them")
    assert isinstance(them, MixedTrack)
    audio = them.read(0, them.frames)
    assert audio[3200] == pytest.approx(0.3, abs=1e-3) and audio[-100] == pytest.approx(0.5, abs=1e-3)


def test_an_output_unplugged_mid_call_comes_back(tmp_path, fast):
    backend = FakeBackend(["Speakers", "Headset"], values={"Headset": 0.5})
    capture = call(tmp_path, backend)
    capture.start()
    headset = capture.outputs["Headset"]
    until(lambda: headset.seconds > 0.2)
    backend.connected.remove("Headset")
    backend.broken.add("Headset")
    until(lambda: headset.reopens == 1)
    before = headset.seconds
    backend.broken.clear()
    backend.connected.append("Headset")
    until(lambda: headset.seconds > before + 0.3)
    capture.stop()
    assert not headset._thread.is_alive() and capture.outputs["Speakers"].seconds > 0.4


def test_an_output_that_hangs_does_not_hold_up_the_rest(tmp_path, fast):
    backend = FakeBackend(["Headset", "Speakers"], hang=["Headset"])
    capture = call(tmp_path, backend)
    started = time.monotonic()
    capture.start()
    assert time.monotonic() - started < 2
    until(lambda: capture.outputs["Speakers"].seconds > 0.2)
    capture.stop(timeout=0.5)
    backend.release.set()
    assert [p.name for p in (tmp_path / "m").glob("them*.wav")] == ["them-2.wav"]


def test_no_output_is_added_once_the_capture_has_stopped(tmp_path, fast):
    """Listing the devices hangs past the stop and then finds a new headset: it must not start recording."""
    listing, release = threading.Event(), threading.Event()

    class SlowToList(FakeBackend):
        def outputs(self):
            if "Headset" in self.connected:
                listing.set()
                release.wait(20)
            return super().outputs()

    backend = SlowToList(values={"Headset": 0.5})
    capture = call(tmp_path, backend)
    capture.start()
    speakers = capture.outputs["Speakers"]
    until(lambda: speakers.seconds > 0.2)
    backend.connected.append("Headset")
    assert listing.wait(5)
    started = time.monotonic()
    capture.stop(timeout=1.0)
    assert time.monotonic() - started < 1.5
    assert not speakers._thread.is_alive() and not capture.me._thread.is_alive()  # told to stop at once
    release.set()
    capture._watcher.join(5)
    assert not capture._watcher.is_alive() and list(capture.outputs) == ["Speakers"]


def test_me_follows_the_call_to_the_headset_mic_and_back(tmp_path, fast):
    backend = FakeBackend()
    capture = call(tmp_path, backend)
    capture.start()
    me = capture.me
    until(lambda: me.seconds > 0.2)
    backend.in_use = ["Headset mic"]
    until(lambda: me.device_name == "Headset mic")
    backend.in_use = []  # the call app lets go of the mic, as some do on mute
    at = me.seconds
    until(lambda: me.seconds > at + 0.4)
    assert me.device_name == "Headset mic"
    backend.in_use = ["Headset mic", "Desk mic"]
    until(lambda: me.device_name == "Desk mic")
    capture.stop()
    audio = TrackFile(tmp_path / "m" / "me.wav").read(0, 10**9)
    assert {round(float(v), 1) for v in np.unique(audio) if v} == {0.1, 0.2}
    assert backend.closed.count("Desk mic") == 2 and backend.closed.count("Headset mic") == 1


def test_a_headset_mic_that_hangs_or_fails_never_costs_the_desk_mic(tmp_path, fast, caplog):
    backend = FakeBackend(hang=["Headset mic"])
    backend.in_use = ["Headset mic"]
    capture = call(tmp_path, backend)
    capture.start()
    me = capture.me
    until(lambda: "staying on Desk mic" in caplog.text)
    capture.stop()
    audio = TrackFile(tmp_path / "m" / "me.wav").read(0, 10**9)
    heard = audio[np.flatnonzero(audio)[0]:]
    assert len(heard) > 0.3 * SR and np.all(heard > 0.15)  # no gap while the headset hung
    backend.release.set()
    until(lambda: "Headset mic" in backend.closed)  # opened too late: closed, not left running
    assert me.device_name == "Desk mic"


def test_me_falls_back_to_the_desk_mic_when_the_headset_goes_away(tmp_path, fast):
    backend = FakeBackend()
    backend.in_use = ["Headset mic"]
    capture = call(tmp_path, backend)
    capture.start()
    until(lambda: capture.me.device_name == "Headset mic")
    backend.broken.add("Headset mic")
    until(lambda: capture.me.device_name == "Desk mic")
    at = capture.me.seconds
    until(lambda: capture.me.seconds > at + 0.2)
    capture.stop()


def test_choose_mic():
    assert choose_mic([], "Headset", "Desk") is None  # stay put
    assert choose_mic(["Headset"], "Desk", "Desk") == "Headset"
    assert choose_mic(["Headset", "Desk"], "Headset", "Desk") == "Desk"
    assert choose_mic(["Webcam", "Headset"], "Headset", "Desk") == "Headset"


def test_capture_writes_two_tracks_on_one_clock(tmp_path):
    capture = MeetingCapture(tmp_path / "m", FakeBackend(), capture_mic=True, thread_init=None)
    capture.start()
    threading.Event().wait(0.5)
    capture.muted = True
    threading.Event().wait(0.3)
    seconds = capture.stop()
    them, me = TrackFile(tmp_path / "m" / "them.wav"), TrackFile(tmp_path / "m" / "me.wav")
    assert abs(them.seconds - me.seconds) < 0.25 and seconds == pytest.approx(max(them.seconds, me.seconds))
    tail = me.read(me.frames - 1600, 1600)
    assert np.all(tail == 0)  # muted at the end
    assert capture.device_names() == {"them": "Speakers", "me": "Desk mic"}


def test_call_audio_only(tmp_path):
    capture = MeetingCapture(tmp_path / "m", FakeBackend(), capture_mic=False, thread_init=None)
    capture.start()
    until(lambda: capture.outputs["Speakers"].seconds > 0)
    capture.stop()
    assert (tmp_path / "m" / "them.wav").is_file() and not (tmp_path / "m" / "me.wav").exists()


def test_no_loopback_device_fails_the_start(tmp_path):
    capture = MeetingCapture(tmp_path / "m", FakeBackend(loopback_error=OSError("no speaker")), thread_init=None)
    with pytest.raises(CaptureError, match="call audio: no speaker"):
        capture.start()
    with pytest.raises(CaptureError, match="Windows has no speaker or headset"):
        MeetingCapture(tmp_path / "n", FakeBackend([]), thread_init=None).start()


def test_no_call_audio_after_two_minutes(tmp_path):
    clock = Clock()
    capture = MeetingCapture(tmp_path / "m", FakeBackend(), clock=clock)
    capture.t0 = clock.t

    class Output:
        loud_seconds = 0.2  # our own start chime

    capture.outputs = {"spk": Output(), "headset": Output()}
    clock.t += 119
    assert not capture.no_call_audio()
    clock.t += 2
    assert capture.no_call_audio()  # a chime or two is not a call
    capture.outputs["headset"].loud_seconds = 3.0
    assert not capture.no_call_audio()
