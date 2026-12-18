"""Meeting capture: the call audio and your mic as two tracks, written to disk while they record.

Them is a WASAPI loopback of every speaker and headset that is connected, read through `soundcard`.
A call app can play on any of them, whatever Windows calls the default, and people switch in the
middle of a call, so nothing here guesses which one it is. Each output gets a file of its own once
something plays on it, and they are read back as one track. One plugged in mid-call is added.
Me is the dictation mic, read through `sounddevice` like dictation, until a call app uses another
mic; then it follows the call (mic_sessions.py). soundcard's own mic path refuses mics whose shared
format isn't WAVE_FORMAT_EXTENSIBLE, such as the USB Condenser mic and the Poly headset.

All tracks are kept on one wall clock: each block is placed where the time since start says it
belongs, so a device gap or a slow open becomes silence instead of shifting the track.
Nothing here logs audio or text.
"""

from __future__ import annotations

import logging
import os
import struct
import threading
import time
import warnings
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import numpy as np

from .mic_sessions import choose_mic, mics_in_use

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16_000
BLOCK_SECONDS = 0.1
DEVICE_CHECK_SECONDS = 2.0  # how often Windows is asked for new outputs and for the mic the call uses
REOPEN_MAX_WAIT_SECONDS = 15.0  # a device that keeps failing is tried again at least this often
SWITCH_WAIT_SECONDS = 5.0  # a mic that takes longer than this to open is given up on
SWITCH_RETRY_SECONDS = 30.0  # and tried again this much later
MIC_STALL_SECONDS = 2.0  # a mic that sends nothing for this long is gone
ALIGN_TOLERANCE_SECONDS = 0.5  # drift between a track and the wall clock allowed before it is corrected
FLUSH_SECONDS = 1.0  # a crash loses at most this much of the track
FIRST_OPEN_WAIT_SECONDS = 5.0
CALL_AUDIO_DBFS = -50.0  # louder than this on an output counts as call audio
HEARD_SECONDS = 3.0  # this much of it means the call is heard; chimes, ours included, are shorter
NO_CALL_AUDIO_SECONDS = 120.0
MIC_NAME_LENGTH = 31  # the Windows audio API dictation uses cuts mic names off here

TRACKS = ("them", "me")


class CaptureError(RuntimeError):
    pass


class Recorder(Protocol):
    def record(self, frames: int) -> np.ndarray: ...  # (frames,) or (frames, channels) float32

    def close(self) -> None: ...


@dataclass(frozen=True)
class Opened:
    device_id: str
    name: str
    recorder: Recorder


class Backend(Protocol):
    def outputs(self) -> dict[str, str]: ...  # every connected speaker and headset: id -> name

    def open_loopback(self, device_id: str, sample_rate: int) -> Opened: ...

    def call_mics(self, programs: frozenset[str]) -> list[str]: ...  # mics these programs record from

    def open_mic(self, sample_rate: int, name: str | None = None) -> Opened: ...  # None: the dictation mic


# -- files --

def wav_header(frames: int, sample_rate: int = SAMPLE_RATE) -> bytes:
    """A 44-byte header for 16-bit mono PCM."""
    data = frames * 2
    return (
        b"RIFF" + struct.pack("<I", 36 + data) + b"WAVE"
        + b"fmt " + struct.pack("<IHHIIHH", 16, 1, 1, sample_rate, sample_rate * 2, 2, 16)
        + b"data" + struct.pack("<I", data)
    )


def to_pcm16(samples: np.ndarray) -> bytes:
    return (np.clip(samples, -1.0, 1.0) * 32767).astype("<i2").tobytes()


class WavAppender:
    """A WAV file written as it records. The header is patched on every flush, and TrackFile
    trusts the file size over the header, so a killed service keeps the audio up to the kill."""

    def __init__(self, path: Path, sample_rate: int = SAMPLE_RATE, clock: Callable[[], float] = time.monotonic) -> None:
        self.path = path
        self.sample_rate = sample_rate
        self.clock = clock
        self.frames = 0
        self._f = open(path, "wb")
        self._f.write(wav_header(0, sample_rate))
        self._last_flush = clock()

    def write(self, samples: np.ndarray) -> None:
        if len(samples) == 0:
            return
        self._f.write(to_pcm16(samples))
        self.frames += len(samples)
        if self.clock() - self._last_flush >= FLUSH_SECONDS:
            self.flush()

    def write_silence(self, frames: int) -> None:
        zeros = bytes(2 * min(frames, 1 << 19)) if frames > 0 else b""
        while frames > 0:  # an output first heard an hour in starts with an hour of this, so it must be quick
            n = min(frames, 1 << 19)
            self._f.write(zeros[:2 * n])
            self.frames += n
            frames -= n

    def flush(self) -> None:
        self._f.seek(0)
        self._f.write(wav_header(self.frames, self.sample_rate))
        self._f.seek(0, os.SEEK_END)
        self._f.flush()
        self._last_flush = self.clock()

    def close(self) -> None:
        if self._f.closed:
            return
        self.flush()
        self._f.close()

    @property
    def seconds(self) -> float:
        return self.frames / self.sample_rate


class TrackFile:
    """Read a track written by WavAppender, even one whose header was never finished."""

    def __init__(self, path: Path) -> None:
        self.path = path
        with open(path, "rb") as f:
            head = f.read(12)
            if len(head) < 12 or head[:4] != b"RIFF" or head[8:12] != b"WAVE":
                raise ValueError(f"{path.name} is not a WAV file")
            self.sample_rate = SAMPLE_RATE
            channels, bits = 1, 16
            while True:
                chunk = f.read(8)
                if len(chunk) < 8:
                    raise ValueError(f"{path.name} has no audio data")
                cid, size = chunk[:4], struct.unpack("<I", chunk[4:])[0]
                if cid == b"fmt ":
                    fmt = f.read(size)
                    _, channels, self.sample_rate, _, _, bits = struct.unpack("<HHIIHH", fmt[:16])
                elif cid == b"data":
                    self.offset = f.tell()
                    break
                else:
                    f.seek(size + (size & 1), os.SEEK_CUR)
        if channels != 1 or bits != 16:
            raise ValueError(f"{path.name} is not 16-bit mono")
        self.frames = max(0, (path.stat().st_size - self.offset) // 2)

    @property
    def seconds(self) -> float:
        return self.frames / self.sample_rate

    def read(self, start: int, count: int) -> np.ndarray:
        start = max(0, min(start, self.frames))
        count = max(0, min(count, self.frames - start))
        if count == 0:
            return np.zeros(0, dtype=np.float32)
        with open(self.path, "rb") as f:
            f.seek(self.offset + start * 2)
            raw = np.frombuffer(f.read(count * 2), dtype="<i2")
        return raw.astype(np.float32) / 32768.0

    def read_seconds(self, start: float, end: float) -> np.ndarray:
        a = int(round(start * self.sample_rate))
        return self.read(a, int(round(end * self.sample_rate)) - a)

    def blocks(self, frames: int):
        for start in range(0, self.frames, frames):
            yield self.read(start, frames)


class MixedTrack(TrackFile):
    """Tracks on the same clock read as one: the call, from every output it played on."""

    def __init__(self, tracks: list[TrackFile]) -> None:
        self.tracks = tracks
        self.path = tracks[0].path
        self.sample_rate = tracks[0].sample_rate
        self.frames = max(t.frames for t in tracks)

    def read(self, start: int, count: int) -> np.ndarray:
        start = max(0, min(start, self.frames))
        out = np.zeros(max(0, min(count, self.frames - start)), dtype=np.float32)
        for track in self.tracks:
            piece = track.read(start, len(out))
            out[:len(piece)] += piece
        return np.clip(out, -1.0, 1.0)


def track_paths(folder: Path, track: str) -> list[Path]:
    """The files of one track: them.wav, them-2.wav and so on, one per output that played something."""
    return sorted([*folder.glob(f"{track}.wav"), *folder.glob(f"{track}-*.wav")])


def open_track(folder: Path, track: str) -> TrackFile | None:
    files = [TrackFile(path) for path in track_paths(folder, track)]
    if not files:
        return None
    return files[0] if len(files) == 1 else MixedTrack(files)


# -- one wall clock for every track --

def align(written: int, elapsed: int, block: int, tolerance: int, first: bool = False) -> tuple[int, int]:
    """Where a block that just arrived belongs. Returns (frames of silence to add first, frames to drop
    from its start). `elapsed` is the frames of wall-clock time since capture start, measured as the
    block arrived, so the block should start at elapsed - block. The first block always lines up,
    which covers the time the device took to open."""
    lag = elapsed - block - written
    if first:
        return max(0, lag), 0
    if lag > tolerance:
        return lag, 0
    if lag < -tolerance:
        return 0, min(block, -lag)
    return 0, 0


def peak_dbfs(samples: np.ndarray) -> float:
    peak = float(np.max(np.abs(samples))) if len(samples) else 0.0
    return 20 * np.log10(peak) if peak > 0 else -120.0


def to_mono(block: np.ndarray) -> np.ndarray:
    block = np.asarray(block, dtype=np.float32)
    return block.mean(axis=1, dtype=np.float32) if block.ndim == 2 else block


class _Handover:
    """Opens the next device on a thread of its own, while the track keeps recording the old one.
    A headset has hung on open before; here that costs a thread, not the recording."""

    def __init__(self, want: str, open_device: Callable[[str | None], Opened | None],
                 thread_init: Callable[[], None] | None, started: float) -> None:
        self.want = want
        self.started = started
        self.done = threading.Event()
        self.error = "no answer"
        self._open_device = open_device
        self._thread_init = thread_init
        self._lock = threading.Lock()
        self._opened: Opened | None = None
        self._taken = False
        threading.Thread(target=self._run, name="gpw-meeting-switch", daemon=True).start()

    def _run(self) -> None:
        if self._thread_init is not None:
            self._thread_init()
        opened = None
        try:
            opened = self._open_device(self.want)
            self.error = "" if opened is not None else "not connected"
        except Exception as exc:
            self.error = f"{type(exc).__name__}: {exc}"
        with self._lock:
            late = self._taken
            if not late:
                self._opened = opened
        self.done.set()
        if late and opened is not None:  # nobody is waiting for it any more
            opened.recorder.close()

    def take(self) -> Opened | None:
        """The opened device, or None if it failed or is still opening. Only the first call gets it."""
        with self._lock:
            self._taken = True
            opened, self._opened = self._opened, None
        return opened


class TrackRecorder:
    """One file: a thread that opens its device, reads blocks and writes them on the shared clock.
    After a device error it opens again, and the gap is written as silence. `wanted` names the
    device it should be on; None leaves it where it is. `open_device(None)` opens the usual one,
    and may return None for "not connected right now"."""

    def __init__(
        self,
        name: str,
        open_device: Callable[[str | None], Opened | None],
        path: Path,
        t0: float,
        *,
        wanted: Callable[[], str | None] = lambda: None,
        wait_for_sound: bool = False,
        hold: Callable[[], bool] = lambda: False,
        clock: Callable[[], float] = time.monotonic,
        sample_rate: int = SAMPLE_RATE,
        thread_init: Callable[[], None] | None = None,
    ) -> None:
        self.name = name
        self.open_device = open_device
        self.path = path
        self.t0 = t0
        self.wanted = wanted
        self.wait_for_sound = wait_for_sound  # no file until the device plays something
        self.hold = hold
        self.clock = clock
        self.sample_rate = sample_rate
        self.block = int(sample_rate * BLOCK_SECONDS)
        self.tolerance = int(sample_rate * ALIGN_TOLERANCE_SECONDS)
        self.thread_init = thread_init
        self.writer: WavAppender | None = None
        self.device_id = ""
        self.device_name = ""
        self.usual_id = ""
        self.loud_seconds = 0.0
        self.reopens = 0
        self.first_open = threading.Event()  # the first try is over, whether it worked or not
        self.open_error: Exception | None = None
        self._failures = 0  # in a row, since the last block of audio
        self._handover: _Handover | None = None
        self._refused = ("", 0.0)  # a device that would not open, and when to try it again
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, name=f"gpw-meeting-{self.name}", daemon=True)
        self._thread.start()

    def request_stop(self) -> None:
        self._stop.set()

    def join(self, timeout: float) -> None:
        if self._thread is not None:
            self._thread.join(timeout)
            if self._thread.is_alive():
                logger.warning("Meeting %s track (%s) did not stop in time", self.name, self.device_name or "not open")

    @property
    def seconds(self) -> float:
        return self.writer.seconds if self.writer is not None else 0.0

    def _elapsed_frames(self) -> int:
        return round((self.clock() - self.t0) * self.sample_rate)

    def _failed(self, what: str, exc: Exception) -> None:
        self._failures += 1
        if self._failures == 1:
            logger.warning("Meeting %s track: %s (%s: %s); it keeps trying", self.name, what, type(exc).__name__, exc)
        else:  # the first retry is immediate, then 1, 2, 4 ... seconds apart
            self._stop.wait(min(REOPEN_MAX_WAIT_SECONDS, 2.0 ** min(self._failures - 2, 10)))

    def _open(self) -> Opened | None:
        # The usual device first. While that keeps failing, the wanted one gets every other try.
        target = self.wanted() if self._failures and self._failures % 2 == 0 else None
        try:
            opened = self.open_device(target)
        except Exception as exc:
            self.open_error = exc
            self.first_open.set()
            self._failed("could not open the device", exc)
            return None
        if opened is None:
            self.first_open.set()
            self._stop.wait(DEVICE_CHECK_SECONDS)
            return None
        if target is None:
            self.usual_id = opened.device_id
        self._use(opened)
        return opened

    def _use(self, opened: Opened) -> None:
        self.device_id, self.device_name = opened.device_id, opened.name
        self.open_error = None
        self.first_open.set()
        logger.info("Meeting %s track open: %s", self.name, opened.name)

    def _run(self) -> None:
        if self.thread_init is not None:
            self.thread_init()
        opened: Opened | None = None
        try:
            while not self._stop.is_set():
                if opened is None:
                    opened = self._open()
                    if opened is None:
                        continue
                try:
                    block = to_mono(opened.recorder.record(self.block))
                except Exception as exc:
                    self._close(opened)
                    opened = None
                    self.reopens += 1
                    self._failed("the device stopped", exc)
                    continue
                self._failures = 0
                self._place(block)
                opened = self._follow(opened)
        finally:
            if self._handover is not None:
                late = self._handover.take()
                if late is not None:
                    self._close(late)
            if opened is not None:
                self._close(opened)
            if self.writer is not None:
                self.writer.close()

    def _follow(self, opened: Opened) -> Opened:
        """Move to the wanted device once it is open and ready; until then stay on this one."""
        now = self.clock()
        if self._handover is None:
            want = self.wanted()
            refused, until = self._refused
            if want is not None and want != opened.device_id and not (want == refused and now < until):
                self._handover = _Handover(want, self.open_device, self.thread_init, now)
            return opened
        handover = self._handover
        if not handover.done.is_set() and now - handover.started < SWITCH_WAIT_SECONDS:
            return opened
        self._handover = None
        new = handover.take()
        if new is None:
            self._refused = (handover.want, now + SWITCH_RETRY_SECONDS)
            logger.warning("Meeting %s track: %s did not open (%s); staying on %s",
                           self.name, handover.want, handover.error, opened.name)
            return opened
        self._close(opened)
        self._use(new)
        return new

    def _place(self, block: np.ndarray) -> None:
        if self.hold():
            block = np.zeros_like(block)
        elif peak_dbfs(block) > CALL_AUDIO_DBFS:
            self.loud_seconds += len(block) / self.sample_rate
        first = self.writer is None
        if self.writer is None:
            if self.wait_for_sound and not block.any():
                return
            self.writer = WavAppender(self.path, self.sample_rate, self.clock)
        pad, skip = align(self.writer.frames, self._elapsed_frames(), len(block), self.tolerance, first)
        if pad and not first:
            logger.info("Meeting %s track: %.2f s gap filled with silence", self.name, pad / self.sample_rate)
        elif skip:
            logger.info("Meeting %s track: %.2f s ahead of the clock; trimmed", self.name, skip / self.sample_rate)
        self.writer.write_silence(pad)
        self.writer.write(block[skip:])

    def _close(self, opened: Opened) -> None:
        try:
            opened.recorder.close()
        except Exception as exc:
            logger.info("Meeting %s track: closing the device failed (%s)", self.name, type(exc).__name__)


class MeetingCapture:
    """The tracks of one meeting, in `folder`: them.wav, them-2.wav ... (one per output that played
    something) and me.wav. A watcher thread adds outputs as they appear and looks up the call's mic."""

    def __init__(
        self,
        folder: Path,
        backend: Backend,
        capture_mic: bool = True,
        clock: Callable[[], float] = time.monotonic,
        sample_rate: int = SAMPLE_RATE,
        first_open_wait: float = FIRST_OPEN_WAIT_SECONDS,
        thread_init: Callable[[], None] | None = None,
        call_programs: frozenset[str] = frozenset(),
    ) -> None:
        self.folder = folder
        self.backend = backend
        self.capture_mic = capture_mic
        self.clock = clock
        self.sample_rate = sample_rate
        self.first_open_wait = first_open_wait
        self.thread_init = thread_init
        self.call_programs = call_programs  # whose mic the Me track follows
        self.muted = False  # "Mute my mic track" in the tray menu
        self.dictating = False  # a dictation is recording: keep it out of the Me track
        self.t0 = 0.0
        self.outputs: dict[str, TrackRecorder] = {}  # by device id; replaced, never changed in place
        self.me: TrackRecorder | None = None
        self._connected: frozenset[str] = frozenset()
        self._wanted_mic: str | None = None
        self._problems: dict[str, str] = {}
        self._looked = threading.Event()
        self._stop = threading.Event()
        self._adding = threading.Lock()  # held to add an output and to stop, so none is added after a stop
        self._watcher: threading.Thread | None = None

    def start(self) -> None:
        self.folder.mkdir(parents=True, exist_ok=True)
        self.t0 = self.clock()
        if self.capture_mic:
            self.me = TrackRecorder(
                "me", lambda name: self.backend.open_mic(self.sample_rate, name), self.folder / "me.wav", self.t0,
                wanted=lambda: self._wanted_mic, hold=lambda: self.muted or self.dictating, clock=self.clock,
                sample_rate=self.sample_rate, thread_init=self.thread_init,
            )
            self.me.start()
        self._watcher = threading.Thread(target=self._watch, name="gpw-meeting-watch", daemon=True)
        self._watcher.start()
        deadline = time.monotonic() + self.first_open_wait
        self._looked.wait(self.first_open_wait)
        while not any(t.device_name for t in self.outputs.values()):
            # One output that hangs or fails must not hold up the others.
            if time.monotonic() >= deadline or all(t.first_open.is_set() for t in self.outputs.values()):
                break
            time.sleep(0.02)
        if not any(t.device_name for t in self.outputs.values()):
            errors = [str(t.open_error) for t in self.outputs.values() if t.open_error is not None]
            reason = (errors or list(self._problems.values()) or
                      ["no speaker or headset answered" if self.outputs else "Windows has no speaker or headset"])[0]
            self.stop()
            raise CaptureError(f"Could not record the call audio: {reason}")
        if self.me is not None:
            self.me.first_open.wait(max(0.0, deadline - time.monotonic()))
            if not self.me.device_name:
                logger.warning("Meeting: the mic track is not open yet; it keeps trying and its gap is silence")

    # -- the watcher --
    def _watch(self) -> None:
        if self.thread_init is not None:
            self.thread_init()
        while not self._stop.is_set():
            self._look()
            self._looked.set()
            self._stop.wait(DEVICE_CHECK_SECONDS)

    def _look(self) -> None:
        try:
            found = self.backend.outputs()
            self._connected = frozenset(found)
            for device_id in found:
                if device_id not in self.outputs:
                    self._add_output(device_id)
            self._problems.pop("outputs", None)
        except Exception as exc:
            self._problem("outputs", "could not list the speakers and headsets", exc)
        if self.me is None or not self.call_programs:
            return
        try:
            in_use = self.backend.call_mics(self.call_programs)
            self._wanted_mic = choose_mic(in_use, self.me.device_id, self.me.usual_id)
            self._problems.pop("mics", None)
        except Exception as exc:
            self._problem("mics", "could not see which mic the call uses; staying on the same one", exc)

    def _problem(self, key: str, what: str, exc: Exception) -> None:
        if key not in self._problems:  # once, not every two seconds
            logger.warning("Meeting: %s (%s: %s)", what, type(exc).__name__, exc)
        self._problems[key] = str(exc)

    def _add_output(self, device_id: str) -> None:
        number = len(self.outputs) + 1
        name = "them" if number == 1 else f"them-{number}"

        def open_device(_wanted: str | None) -> Opened | None:
            if device_id not in self._connected:  # unplugged or turned off; it may come back
                return None
            return self.backend.open_loopback(device_id, self.sample_rate)

        track = TrackRecorder(
            name, open_device, self.folder / f"{name}.wav", self.t0, wait_for_sound=True, clock=self.clock,
            sample_rate=self.sample_rate, thread_init=self.thread_init,
        )
        with self._adding:
            if self._stop.is_set():  # listing the devices took longer than the capture lasted
                return
            self.outputs = {**self.outputs, device_id: track}
            track.start()

    # -- results --
    def _tracks(self) -> list[TrackRecorder]:
        return [*self.outputs.values(), *([self.me] if self.me is not None else [])]

    def stop(self, timeout: float = 5.0) -> float:
        length = self.elapsed()
        deadline = time.monotonic() + timeout
        with self._adding:
            self._stop.set()
        for track in self._tracks():  # complete: no output can be added any more
            track.request_stop()
        for track in self._tracks():
            track.join(max(0.1, deadline - time.monotonic()))
        if self._watcher is not None:  # last: listing the devices can hang, and it records nothing
            self._watcher.join(max(0.1, deadline - time.monotonic()))
        for track in self._tracks():
            if track.device_name:
                logger.info("Meeting %s track closed: %s sound=%.0fs", track.name, track.device_name, track.loud_seconds)
        return max((t.seconds for t in self._tracks()), default=0.0) or length

    def elapsed(self) -> float:
        return self.clock() - self.t0

    def heard_call_audio(self) -> bool:
        return any(t.loud_seconds >= HEARD_SECONDS for t in self.outputs.values())

    def no_call_audio(self) -> bool:
        """True once two minutes have passed with nothing heard from the call."""
        return self.elapsed() >= NO_CALL_AUDIO_SECONDS and not self.heard_call_audio()

    def device_names(self) -> dict[str, str]:
        names = {"them": " + ".join(t.device_name for t in self.outputs.values() if t.device_name)}
        if self.me is not None:
            names["me"] = self.me.device_name
        return names

    def call_audio(self) -> dict[str, int]:
        """Seconds of sound heard on each output: where the call actually played."""
        return {t.device_name: round(t.loud_seconds) for t in self.outputs.values() if t.device_name}


# -- the real devices --

_SOUNDCARD: Any = None
_SOUNDCARD_LOCK = threading.Lock()


def com_thread_init() -> None:
    """Join the COM multithreaded apartment, which WASAPI calls from soundcard need."""
    try:
        import ctypes

        ctypes.windll.ole32.CoInitializeEx(None, 0)  # COINIT_MULTITHREADED; S_FALSE if already joined
    except (ImportError, AttributeError, OSError):
        pass


def load_soundcard() -> Any:
    """Import soundcard on a thread of its own. Its import calls CoInitializeEx and treats COM being
    set up already on that thread (as comtypes does for auto-learn) as an error."""
    global _SOUNDCARD
    with _SOUNDCARD_LOCK:
        if _SOUNDCARD is None:
            result: dict[str, Any] = {}

            def worker() -> None:
                try:
                    import soundcard

                    result["module"] = soundcard
                except Exception as exc:  # reported below
                    result["error"] = exc

            thread = threading.Thread(target=worker, name="gpw-soundcard-import", daemon=True)
            thread.start()
            thread.join(20)
            if "module" not in result:
                error = result.get("error")
                raise CaptureError(f"Call audio capture is not available ({type(error).__name__ if error else 'timeout'}). "
                                   "Run: pip install soundcard")
            module = result["module"]
            warning = getattr(getattr(module, "mediafoundation", None), "SoundcardRuntimeWarning", None)
            if warning is not None:
                warnings.filterwarnings("ignore", category=warning)  # "data discontinuity" after a stall
            _SOUNDCARD = module
        return _SOUNDCARD


class _SoundcardRecorder:
    def __init__(self, recorder: Any) -> None:
        self._recorder = recorder
        recorder.__enter__()

    def record(self, frames: int) -> np.ndarray:
        return self._recorder.record(frames)

    def close(self) -> None:
        self._recorder.__exit__(None, None, None)


class _SounddeviceRecorder:
    def __init__(self, stream: Any) -> None:
        self._stream = stream

    def record(self, frames: int) -> np.ndarray:
        # A plain read waits forever on a mic that was unplugged.
        deadline = time.monotonic() + MIC_STALL_SECONDS
        while self._stream.read_available < frames:
            if time.monotonic() > deadline:
                raise OSError("the mic stopped sending audio")
            time.sleep(0.01)
        data, _overflowed = self._stream.read(frames)
        return data

    def close(self) -> None:
        try:
            self._stream.abort()
        finally:
            self._stream.close()


class DeviceBackend:
    """soundcard for the loopbacks, sounddevice for the mic. `pa_lock` is the dictation service's
    PortAudio lock, held while the Me track picks its mic so that never overlaps a device rescan.
    The open itself runs without it: a mic that hangs on open (a Bluetooth headset did once) must
    not stall dictation. The service skips its rescans while a meeting is being captured, so a mic
    first plugged in mid-call is not in PortAudio's list, and Me stays on the mic it has."""

    def __init__(self, input_device: int | str | None = None, pa_lock: threading.Lock | None = None) -> None:
        self.input_device = input_device
        self.pa_lock = pa_lock or threading.Lock()

    def outputs(self) -> dict[str, str]:
        return {str(s.id): str(s.name) for s in load_soundcard().all_speakers()}

    def open_loopback(self, device_id: str, sample_rate: int) -> Opened:
        loopback = load_soundcard().get_microphone(device_id, include_loopback=True)
        if str(loopback.id) != device_id:  # soundcard falls back to a similar name
            raise CaptureError("the device is no longer connected")
        return Opened(device_id, str(loopback.name), _SoundcardRecorder(loopback.recorder(samplerate=sample_rate)))

    def call_mics(self, programs: frozenset[str]) -> list[str]:
        ids = [device_id for device_id, using in mics_in_use().items() if using & programs]
        if not ids:
            return []
        names = {str(m.id): str(m.name)[:MIC_NAME_LENGTH] for m in load_soundcard().all_microphones()}
        return [names[i] for i in ids if i in names]

    def open_mic(self, sample_rate: int, name: str | None = None) -> Opened:
        import sounddevice as sd

        from .recorder import pick_input_device

        with self.pa_lock:
            index = pick_input_device(name or self.input_device, sd.query_devices(), sd.default.hostapi)
            info = sd.query_devices(index, "input") if index is not None else sd.query_devices(kind="input")
        stream = sd.InputStream(samplerate=sample_rate, channels=1, dtype="float32", device=index)
        try:
            stream.start()
        except Exception:
            stream.close()
            raise
        found = str(info["name"])
        return Opened(name or found[:MIC_NAME_LENGTH], found, _SounddeviceRecorder(stream))
