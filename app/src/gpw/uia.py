"""Load Windows UI Automation's type library once, for every part of the app that reads the screen.

comtypes turns UIAutomationCore.dll into a Python file the first time it is used, and again after a
Windows update changes the DLL. Screen names and auto-learn start on their own threads at the same
moment; on Dec 11 both rebuilt that file at once and it came out garbled, which switched screen
reading off with no warning. So the build runs under one lock, and a garbled file is deleted and
rebuilt once instead of leaving screen reading off until someone repairs it by hand.
"""

from __future__ import annotations

import importlib
import logging
import sys
import threading
from pathlib import Path
from types import ModuleType

log = logging.getLogger(__name__)

# comtypes names its generated files after the type library's GUID and version.
_TYPELIB = "_944DE083_8FB8_45CF_BCB7_C477ACB2F897_"
_FRIENDLY = "UIAutomationClient"

_lock = threading.Lock()
_module: ModuleType | None = None


def _build() -> ModuleType:
    import comtypes.client

    comtypes.client.GetModule("UIAutomationCore.dll")
    from comtypes.gen import UIAutomationClient

    return UIAutomationClient


def _drop_cache() -> None:
    """Forget and delete comtypes' generated UI Automation files, so the next build writes them fresh."""
    for name in list(sys.modules):
        short = name.rpartition(".")[2]
        if name.startswith("comtypes.gen.") and (short == _FRIENDLY or short.startswith(_TYPELIB)):
            del sys.modules[name]
    import comtypes.gen

    for folder in comtypes.gen.__path__:
        root = Path(folder)
        for pattern in (
            f"{_FRIENDLY}.py",
            f"{_TYPELIB}*.py",
            f"__pycache__/{_FRIENDLY}.*.pyc",
            f"__pycache__/{_TYPELIB}*.pyc",
        ):
            for path in root.glob(pattern):
                path.unlink(missing_ok=True)
    importlib.invalidate_caches()


def load_uia() -> ModuleType:
    """Return comtypes' UIAutomationClient module, building it on one thread at a time."""
    global _module
    with _lock:
        if _module is None:
            try:
                _module = _build()
            except SyntaxError as exc:
                log.warning("UI Automation's generated file was garbled (%s); rebuilding it", exc.msg)
                _drop_cache()
                _module = _build()
        return _module
