"""Deterministic 32-bit checksum and an end-to-end byte workload."""
import argparse
import json
from pathlib import Path


def checksum(data: bytes, rounds: int) -> int:
    value = 2166136261
    for _ in range(rounds):
        for byte in data:
            value = ((value ^ byte) * 16777619) & 0xFFFFFFFF
    return value


def run(path: Path) -> list[int]:
    spec = json.loads(path.read_text(encoding="utf-8"))
    data = bytes.fromhex(spec["pattern_hex"]) * spec["repeat_pattern"]
    return [checksum(data, rounds) for rounds in spec["rounds"]]


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path, nargs="?", default=Path(__file__).with_name("input.json"))
    print(json.dumps(run(parser.parse_args().input)))
