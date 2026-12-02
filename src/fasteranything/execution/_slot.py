"""Serialize supervised work across threads and processes using the same user temp dir."""

import errno
import os
import sys
import tempfile
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from time import sleep

_local_lock = threading.RLock()
_local_state = threading.local()
DELEGATED_SLOT = "FA_INTERNAL_EXECUTION_SLOT"


@contextmanager
def slot(check: Callable[[], None]) -> Iterator[None]:
    while not _local_lock.acquire(timeout=0.025):
        check()
    try:
        check()
        if getattr(_local_state, "held", False):
            yield
            return
        uid = os.getuid() if hasattr(os, "getuid") else "user"
        default_path = Path(tempfile.gettempdir()) / f"fasteranything-{uid}-execution-v1.lock"
        # The supervising service owns the outer lock for the entire module call.
        path = Path(os.environ.get(DELEGATED_SLOT, default_path))
        with path.open("a+b") as handle:
            if sys.platform == "win32":
                import msvcrt

                if handle.tell() == 0:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
            else:
                import fcntl
            while True:
                check()
                try:
                    if sys.platform == "win32":
                        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
                    else:
                        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    sleep(0.025)
                else:
                    break
            _local_state.held = True
            try:
                yield
            finally:
                _local_state.held = False
                if sys.platform == "win32":
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                # Closing the descriptor releases POSIX flock even after an exception.
    finally:
        _local_lock.release()
