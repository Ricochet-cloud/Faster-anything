import argparse
import sys
from collections.abc import Sequence


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="fasteranything")
    parser.add_argument(
        "command",
        choices=["doctor", "profile", "optimize", "inspect", "export", "selftest", "gui"],
    )
    args = parser.parse_args(argv)
    if args.command == "doctor":
        from .doctor import display

        display()
        return 0
    if args.command == "selftest":
        from .selftest import run

        try:
            run()
        except Exception as exc:
            print(f"SELFTEST FAILED ({type(exc).__name__})", file=sys.stderr)
            return 1
        print("SELFTEST OK (계약 무결성, tagged codec, 로컬 프로세스, 격리 워커)")
        return 0
    print(f"{args.command}: NOT_CONFIGURED (1단계 미구현 명령)", file=sys.stderr)
    return 2
