"""Which programs are recording from which microphone right now.

Windows keeps an audio session per program and device. A call app has an active session on the mic
it uses, whether that is the Windows default or one picked inside the app, so this is how meeting
capture finds the mic of the call. The program matters: OBS, for one, holds a mic open all day.
Read only: no mic is opened and no audio is read.

Plain ctypes on the documented COM interfaces: soundcard has no session API, and comtypes sets up
COM its own way on import, which clashes with soundcard. The calling thread must have joined COM
(meeting_capture.com_thread_init).
"""

from __future__ import annotations

import ctypes
from collections.abc import Iterator
from contextlib import contextmanager
from ctypes import byref, c_int, c_long, c_ulong, c_void_p, c_wchar_p
from typing import Any

_CLSID_ENUMERATOR = "{BCDE0395-E52F-467C-8E3D-C4579291692E}"
_IID_ENUMERATOR = "{A95664D2-9614-4F35-A746-DE8DB63617E6}"
_IID_SESSION_MANAGER2 = "{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}"
_IID_SESSION_CONTROL2 = "{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}"
_CLSCTX_ALL = 23
_CAPTURE = 1  # EDataFlow.eCapture
_DEVICE_ACTIVE = 1
_SESSION_ACTIVE = 1

# Method numbers in each interface's vtable (IUnknown is 0-2), from mmdeviceapi.h and audiopolicy.h.
_QUERY_INTERFACE, _RELEASE = 0, 2
_ENUM_AUDIO_ENDPOINTS = 3  # IMMDeviceEnumerator
_COUNT, _ITEM = 3, 4  # IMMDeviceCollection and IAudioSessionEnumerator
_ACTIVATE, _GET_ID = 3, 5  # IMMDevice
_GET_SESSION_ENUMERATOR = 5  # IAudioSessionManager2
_GET_STATE, _GET_PROCESS_ID = 3, 14  # IAudioSessionControl, IAudioSessionControl2
_QUERY_LIMITED_INFORMATION = 0x1000


def choose_mic(in_use: list[str], current: str, usual: str) -> str | None:
    """The mic the Me track should be on, given the mics that call apps are recording from.

    None means stay put: no call app is using a mic, as when one lets go of it on mute. The usual
    (dictation) mic wins when a call uses it, then the one being recorded already."""
    if not in_use:
        return None
    for name in (usual, current):
        if name in in_use:
            return name
    return in_use[0]


def _call(ptr: c_void_p, method: int, argtypes: tuple[Any, ...], *args: Any) -> int:
    table = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(c_void_p))).contents
    function = ctypes.WINFUNCTYPE(c_long, c_void_p, *argtypes)(table[method])
    result = function(ptr, *args)
    if result < 0:
        raise OSError(f"Windows audio call failed (0x{result & 0xFFFFFFFF:08X})")
    return result


@contextmanager
def _out(ptr: c_void_p, method: int, argtypes: tuple[Any, ...], *args: Any) -> Iterator[c_void_p]:
    """Call a method whose last argument returns an interface; release it afterwards."""
    result = c_void_p()
    _call(ptr, method, (*argtypes, c_void_p), *args, byref(result))
    try:
        yield result
    finally:
        _call(result, _RELEASE, ())


def _guid(text: str) -> Any:
    guid = (ctypes.c_byte * 16)()
    ctypes.windll.ole32.CLSIDFromString(c_wchar_p(text), byref(guid))
    return guid


@contextmanager
def _enumerator() -> Iterator[c_void_p]:
    ptr = c_void_p()
    result = ctypes.windll.ole32.CoCreateInstance(
        byref(_guid(_CLSID_ENUMERATOR)), None, _CLSCTX_ALL, byref(_guid(_IID_ENUMERATOR)), byref(ptr))
    if result:
        raise OSError(f"Windows audio devices are not available (0x{result & 0xFFFFFFFF:08X})")
    try:
        yield ptr
    finally:
        _call(ptr, _RELEASE, ())


def _items(collection: c_void_p) -> int:
    count = c_int()
    _call(collection, _COUNT, (c_void_p,), byref(count))
    return count.value


def _device_id(device: c_void_p) -> str:
    text = c_void_p()
    _call(device, _GET_ID, (c_void_p,), byref(text))
    try:
        return ctypes.wstring_at(text.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(text)


def _program(pid: int) -> str:
    """The program's file name in lower case ("chrome.exe"), or "" when Windows won't say."""
    kernel32 = ctypes.windll.kernel32
    kernel32.OpenProcess.restype = c_void_p
    handle = c_void_p(kernel32.OpenProcess(_QUERY_LIMITED_INFORMATION, False, pid))
    if not handle:
        return ""
    try:
        size = c_ulong(1024)
        path = ctypes.create_unicode_buffer(size.value)
        if not kernel32.QueryFullProcessImageNameW(handle, 0, path, byref(size)):
            return ""
        return path.value.rsplit("\\", 1)[-1].lower()
    finally:
        kernel32.CloseHandle(handle)


def _programs_using(device: c_void_p) -> set[str]:
    found = set()
    with (
        _out(device, _ACTIVATE, (c_void_p, c_ulong, c_void_p), byref(_guid(_IID_SESSION_MANAGER2)), _CLSCTX_ALL, None) as manager,
        _out(manager, _GET_SESSION_ENUMERATOR, ()) as sessions,
    ):
        for i in range(_items(sessions)):
            with _out(sessions, _ITEM, (c_int,), i) as session:
                state = c_int()
                _call(session, _GET_STATE, (c_void_p,), byref(state))
                if state.value != _SESSION_ACTIVE:
                    continue
                with _out(session, _QUERY_INTERFACE, (c_void_p,), byref(_guid(_IID_SESSION_CONTROL2))) as control:
                    pid = c_ulong()
                    _call(control, _GET_PROCESS_ID, (c_void_p,), byref(pid))
                    found.add(_program(pid.value))
    return found - {""}


def mics_in_use() -> dict[str, set[str]]:
    """Device id of every mic being recorded from, with the programs doing it."""
    found = {}
    with (
        _enumerator() as enumerator,
        _out(enumerator, _ENUM_AUDIO_ENDPOINTS, (c_int, c_ulong), _CAPTURE, _DEVICE_ACTIVE) as devices,
    ):
        for i in range(_items(devices)):
            with _out(devices, _ITEM, (c_ulong,), i) as device:
                programs = _programs_using(device)
                if programs:
                    found[_device_id(device)] = programs
    return found
