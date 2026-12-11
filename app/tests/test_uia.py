import threading
import time
from types import ModuleType

import pytest

from gpw import uia


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    monkeypatch.setattr(uia, "_module", None)


def test_threads_starting_together_build_the_file_once(monkeypatch):
    built = ModuleType("UIAutomationClient")
    inside, most, calls = [0], [0], [0]
    count = threading.Lock()

    def build():
        with count:
            inside[0] += 1
            calls[0] += 1
            most[0] = max(most[0], inside[0])
        time.sleep(0.05)  # long enough that a second thread would overlap without the lock
        with count:
            inside[0] -= 1
        return built

    monkeypatch.setattr(uia, "_build", build)
    results = []
    threads = [threading.Thread(target=lambda: results.append(uia.load_uia())) for _ in range(6)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert most[0] == 1 and calls[0] == 1
    assert results == [built] * 6


def test_a_garbled_file_is_deleted_and_rebuilt_once(monkeypatch, caplog):
    built = ModuleType("UIAutomationClient")
    attempts, dropped = [], []

    def build():
        attempts.append(1)
        if len(attempts) == 1:
            raise SyntaxError("unmatched ')'")
        return built

    monkeypatch.setattr(uia, "_build", build)
    monkeypatch.setattr(uia, "_drop_cache", lambda: dropped.append(1))
    assert uia.load_uia() is built
    assert len(attempts) == 2 and len(dropped) == 1
    assert "rebuilding" in caplog.text


def test_a_rebuild_that_still_fails_is_reported_not_looped(monkeypatch):
    def build():
        raise SyntaxError("unmatched ')'")

    monkeypatch.setattr(uia, "_build", build)
    monkeypatch.setattr(uia, "_drop_cache", lambda: None)
    with pytest.raises(SyntaxError):
        uia.load_uia()


def test_missing_comtypes_is_not_mistaken_for_a_garbled_file(monkeypatch):
    def build():
        raise ImportError("No module named 'comtypes'")

    dropped = []
    monkeypatch.setattr(uia, "_build", build)
    monkeypatch.setattr(uia, "_drop_cache", lambda: dropped.append(1))
    with pytest.raises(ImportError):
        uia.load_uia()
    assert dropped == []
