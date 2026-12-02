"""Canonical protocol JSON. Only the envelope's top-level self hash is excluded."""

import hashlib
import json
import math
import re
from collections.abc import Mapping
from pathlib import Path, PureWindowsPath
from typing import Any


class IntegrityError(ValueError):
    """A workspace path, content digest or request/response binding was violated."""


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate JSON key: {key!r}")
        result[key] = value
    return result


def _finite(number: str) -> float:
    value = float(number)
    if not math.isfinite(value):
        raise ValueError("non-finite JSON number")
    return value


def load_strict_json(text: str | bytes) -> Any:
    if isinstance(text, bytes):
        text = text.decode("utf-8")
    return json.loads(text, object_pairs_hook=_pairs, parse_float=_finite, parse_constant=_finite)


def canonical_bytes(obj: Any) -> bytes:
    if isinstance(obj, Mapping):
        obj = {key: value for key, value in obj.items() if key != "request_sha256"}
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
    ).encode("utf-8")


def compute_request_sha256(obj: Any) -> str:
    return hashlib.sha256(canonical_bytes(obj)).hexdigest()


def check_relative(path: str) -> str:
    # One wire spelling on all hosts; reject NT device names, ADS and traversal.
    parts = path.split("/")
    if (
        any(p in {"", ".", ".."} or p.endswith((" ", ".")) for p in parts)
        or re.search(r'[<>:"\\|?*\x00-\x1f]', path)
        or PureWindowsPath(path).drive
        or any(PureWindowsPath(p).is_reserved() for p in parts)
    ):
        raise IntegrityError("expected a workspace-relative POSIX path")
    return path


def resolve_file(root: Path, relative: str) -> Path:
    check_relative(relative)
    root = root.resolve(strict=True)
    try:
        path = (root / relative).resolve(strict=True)
        if not path.is_relative_to(root) or not path.is_file():
            raise IntegrityError("artifact outside workspace or not a file")
        return path
    except (OSError, RuntimeError) as exc:
        raise IntegrityError("artifact path unavailable") from exc
