"""Hash a file repeatedly in hashlib and return a short display identifier."""
import argparse
import hashlib
import json
from pathlib import Path


def display_id(digest: bytes) -> str:
    return digest[:8].hex()


def run(path: Path) -> str:
    spec = json.loads(path.read_text(encoding="utf-8"))
    text = path.with_name(spec["file"]).read_text(encoding="utf-8")
    data = text.encode("utf-8") * spec["copies"]
    digest = hashlib.sha256(data).digest()
    for _ in range(spec["rounds"] - 1):
        digest = hashlib.sha256(digest + data).digest()
    return display_id(digest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("input", type=Path, nargs="?", default=Path(__file__).with_name("input.json"))
    print(json.dumps(run(parser.parse_args().input)))
