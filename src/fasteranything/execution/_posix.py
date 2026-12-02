"""Run a nested process group until its caller exits or closes the lifetime pipe."""

import os
import select
import signal
import subprocess
import sys
from contextlib import suppress
from pathlib import Path


def main() -> int:
    if sys.platform == "win32":
        raise RuntimeError("POSIX process groups are required")
    lifetime = int(sys.argv[1])
    error_file = Path(sys.argv[2])
    delegates = sys.argv[3] == "delegate"
    receipts = os.pipe() if delegates else None
    child = None
    code = 1
    try:
        if receipts:
            os.environ["FA_INTERNAL_TREE_RECEIPT"] = str(receipts[1])
        child = subprocess.Popen(
            sys.argv[4:], process_group=0, pass_fds=(receipts[1],) if receipts else ()
        )
        while child.poll() is None:
            if select.select([lifetime], [], [], 0.02)[0]:
                break
    except OSError:
        error_file.touch()
    finally:
        if child is not None:
            with suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGKILL)
            code = child.wait()
        if receipts:
            os.close(receipts[1])
            # Descendant supervisors close their receipt after reaping their groups.
            os.read(receipts[0], 1)
            os.close(receipts[0])
    if code < 0:
        os.kill(os.getpid(), -code)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
