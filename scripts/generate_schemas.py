"""Generate JSON Schemas from the wire types shipped by the installed package."""

import argparse
import json
from enum import Enum
from pathlib import Path

from pydantic import BaseModel, TypeAdapter

from fasteranything.contracts import envelopes, execution_models, models

SCHEMAS = Path(__file__).resolve().parents[1] / "schemas"


def documents():
    for module in (models, execution_models, envelopes):
        for name, cls in vars(module).items():
            if name.startswith("_") or name in {"Contract", "Context"}:
                continue
            if isinstance(cls, type) and cls.__module__ == module.__name__:
                if issubclass(cls, (BaseModel, Enum)):
                    yield name, TypeAdapter(cls).json_schema()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--check", action="store_true")
    check = parser.parse_args().check
    if not check:
        SCHEMAS.mkdir(exist_ok=True)
    missing_or_changed = []
    expected = set()
    for name, schema in documents():
        path = SCHEMAS / f"{name}.json"
        expected.add(path.name)
        content = json.dumps(schema, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
        if check:
            if not path.is_file() or path.read_text(encoding="utf-8") != content:
                missing_or_changed.append(path.name)
        else:
            path.write_text(content, encoding="utf-8", newline="\n")
    extra = {path.name for path in SCHEMAS.glob("*.json")} - expected
    for name in sorted(set(missing_or_changed) | extra):
        print(f"Schema differs from the contract: {name}")
    return int(bool(missing_or_changed or extra))


if __name__ == "__main__":
    raise SystemExit(main())
