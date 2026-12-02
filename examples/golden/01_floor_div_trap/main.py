"""Python floor-division reference and a Python-only negative control."""
import argparse
import json
from pathlib import Path

MAX_ITEMS = 4096


def sum_half_floor(xs: list[int]) -> int:
    if type(xs) is not list or len(xs) > MAX_ITEMS:
        raise ValueError("expected a list of at most 4096 integers")
    if any(type(x) is not int or not -100 <= x <= 100 for x in xs):
        raise ValueError("expected integers between -100 and 100 inclusive")
    return sum(x // 2 for x in xs)


class AllFallback:
    def __init__(self) -> None:
        self.native_calls = 0
        self.fallback_calls = 0

    def __call__(self, xs: list[int]) -> int:
        self.fallback_calls += 1
        return sum_half_floor(xs)


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path, nargs="?", default=Path(__file__).with_name("input.json"))
    parser.add_argument("--all-fallback", action="store_true")
    args = parser.parse_args()
    xs = json.loads(args.input.read_text(encoding="utf-8"))
    if args.all_fallback:
        candidate = AllFallback()
        value = candidate(xs)
        print(json.dumps({"value": value, "native_calls": candidate.native_calls,
                          "fallback_calls": candidate.fallback_calls}))
    else:
        print(json.dumps({"value": sum_half_floor(xs)}))


if __name__ == "__main__":
    main()
