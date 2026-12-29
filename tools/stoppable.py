"""Programs that can be told to stop in the middle and leave nothing running.

Adding a game runs for minutes in a chain of programs: launcher.py, nxremix.py import-nsp, nxnative's build script, its compilers.
Each one that is asked to end (SIGTERM, a closed terminal) asks the one it started, waits until that is gone, then tidies up.
subprocess.run cannot do this: it kills its program at once, and what that one had started runs on.
"""
from __future__ import annotations

import contextlib
import os
import signal
import subprocess
import threading
import time

GRACE = 20.0            # nxnative's build script gives its own tools 5 seconds, then 2 more


class Stopped(BaseException):
    """Someone asked this program to end. Not an Exception, so that no `except Exception` on the way holds it up."""


_asked = _told = False
_hold = 0


def _handler(sig, frame):
    global _asked, _told
    _asked = True
    if not _hold and not _told: _told = True; raise Stopped            # once: a second signal does not disturb the tidying up


@contextlib.contextmanager
def _held():
    """The signal waits while a program is being started, so it is never one nobody knows of."""
    global _hold, _told
    _hold += 1
    try: yield
    finally: _hold -= 1
    if _asked and not _hold and not _told: _told = True; raise Stopped


@contextlib.contextmanager
def catching():
    """Inside, a request to end arrives as Stopped."""
    global _asked, _told
    if threading.current_thread() is not threading.main_thread(): yield; return
    _asked = _told = False
    before = {s: signal.signal(s, _handler) for s in (signal.SIGTERM, signal.SIGHUP)}
    try: yield
    finally:
        for s, h in before.items(): signal.signal(s, h)


def start(cmd, keep: list, **kw) -> subprocess.Popen:
    """Start a program and put it in `keep` before a request to end can arrive."""
    with _held(): keep.append(subprocess.Popen(cmd, **kw))
    return keep[-1]


def _table() -> dict[int, tuple[int, str]]:
    """{pid: (parent, when it began)} of every program."""
    out = {}
    for line in subprocess.run(['ps', '-axo', 'pid=,ppid=,lstart='], capture_output=True, text=True).stdout.splitlines():
        p = line.split(None, 2)
        if len(p) == 3: out[int(p[0])] = (int(p[1]), p[2].strip())
    return out


def _below(pid: int, table) -> dict[int, str]:
    """Everything a program started, and what those started: {pid: when it began}."""
    out, todo = {}, [pid]
    while todo:
        up = todo.pop()
        for p, (parent, began) in table.items():
            if parent == up and p not in out: out[p] = began; todo.append(p)
    return out


def stop(proc: subprocess.Popen, grace: float = GRACE) -> None:
    """Ask a program to end and wait for it. What is left of it after that, and of all it started, is killed."""
    seen = _below(proc.pid, _table())
    if proc.poll() is None: proc.terminate()
    end = time.monotonic() + grace
    while proc.poll() is None and time.monotonic() < end:
        time.sleep(0.1); seen.update(_below(proc.pid, _table()))
    if proc.poll() is None: proc.kill()
    proc.wait()

    def left():
        now = _table(); return [p for p, began in seen.items() if p in now and now[p][1] == began]
    end = time.monotonic() + 2
    while left() and time.monotonic() < end: time.sleep(0.1)
    for p in left():
        with contextlib.suppress(ProcessLookupError, PermissionError): os.kill(p, signal.SIGKILL)


def run(cmd, check: bool = False, **kw) -> subprocess.CompletedProcess:
    """subprocess.run for a program that has to end cleanly when this one is asked to."""
    mine: list[subprocess.Popen] = []
    try: rc = start(cmd, mine, **kw).wait()
    except BaseException:
        if mine: stop(mine[0])
        raise
    if check and rc: raise subprocess.CalledProcessError(rc, cmd)
    return subprocess.CompletedProcess(cmd, rc)
