"""pc_remote status must answer quickly however many processes the machine has.

On a computer with ~900 processes, asking about each one took 17 seconds per
request and froze the server meanwhile. The process ranking is now measured in
the background and requests return the last finished result.
"""
import threading
import time

import psutil

import pc_remote.system as system


def test_a_request_never_waits_for_the_process_ranking(monkeypatch):
    release = threading.Event()

    def slow_snapshot():
        release.wait(10)  # a busy machine: the pass takes a long time
        return [(10, "busy", 1.0, 50 * 2**20), (11, "idle", 0.0, 300 * 2**20)]

    monkeypatch.setattr(system, "_snapshot_processes", slow_snapshot)
    ranking = system.ProcessRanking()
    started = time.monotonic()
    assert ranking.get() == ([], None)  # nothing measured yet, and no waiting for it
    assert ranking.get() == ([], None)  # a second request does not start a second pass
    assert time.monotonic() - started < 1
    release.set()
    for _ in range(200):
        rows, age = ranking.get()
        if age is not None:
            break
        time.sleep(0.01)
    assert [r["name"] for r in rows] == ["idle", "busy"]  # no CPU history yet: ranked by memory
    assert age < 5


def test_cpu_share_comes_from_the_difference_between_two_passes(monkeypatch):
    cores = psutil.cpu_count() or 1
    ranking = system.ProcessRanking()
    ranking._previous, ranking._previous_at = {1: 100.0, 2: 50.0}, time.monotonic() - 10  # ten seconds ago
    monkeypatch.setattr(system, "_snapshot_processes", lambda: [
        (1, "worker", 105.0, 2**20),   # used 5 CPU-seconds in 10s: half a core
        (2, "sleeper", 50.0, 2**30),   # used nothing, but holds the most memory
        (3, "newcomer", 9.0, 2**20),   # not seen before: no rate yet
        (4, "protected", None, 2**20),  # the OS would not say
    ])
    ranking._sample()
    rows, age = ranking.get()
    by_name = {r["name"]: r for r in rows}
    assert abs(by_name["worker"]["cpu_percent"] - 50 / cores) < 1
    assert by_name["sleeper"]["cpu_percent"] == by_name["newcomer"]["cpu_percent"] == by_name["protected"]["cpu_percent"] == 0
    assert [r["name"] for r in rows][:2] == ["worker", "sleeper"]  # CPU first, then memory
    assert by_name["sleeper"]["memory_mb"] == 1024 and age is not None


def test_a_failed_pass_keeps_the_last_ranking(monkeypatch):
    ranking = system.ProcessRanking()
    monkeypatch.setattr(system, "_snapshot_processes", lambda: [(1, "a", 1.0, 2**20)])
    ranking._sample()

    def broken():
        raise OSError("powershell is missing")

    monkeypatch.setattr(system, "_snapshot_processes", broken)
    ranking._sample()
    assert [r["name"] for r in ranking.get()[0]] == ["a"] and ranking._sampling is False


def test_real_snapshot_lists_this_process():
    """The platform's own listing (PowerShell on Windows, psutil elsewhere) works here."""
    import os

    rows = system._snapshot_processes()
    mine = [r for r in rows if r[0] == os.getpid()]
    assert len(rows) > 5 and mine and mine[0][3] > 0  # found, with a memory figure
    assert all(isinstance(pid, int) and isinstance(name, str) for pid, name, _, _ in rows)


def test_status_reports_how_old_the_ranking_is(monkeypatch):
    monkeypatch.setattr(system, "_snapshot_processes", lambda: [(1, "a", 1.0, 2**20)])
    monkeypatch.setattr(system, "_processes", system.ProcessRanking())
    first = system._sample_status()
    assert first["top_processes"] == [] and first["top_processes_age_s"] is None
    for _ in range(200):
        later = system._sample_status()
        if later["top_processes_age_s"] is not None:
            break
        time.sleep(0.01)
    assert later["top_processes"][0]["name"] == "a" and later["cpu"]["cores"] >= 1
