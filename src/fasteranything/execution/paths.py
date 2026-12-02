"""Portable workspace path policy shared by the executor and module adapters."""

import hashlib
import os
from pathlib import Path

from fasteranything.contracts.canonical import check_relative


def resolve_workspace_path(workspace: Path, relative: str) -> Path:
    root = workspace.resolve(strict=True)
    if relative == ".":
        return root
    path = root.joinpath(check_relative(relative)).resolve()
    if not path.is_relative_to(root):
        raise ValueError("workspace boundary crossed")
    return path


def manifest(cwd: Path) -> dict[str, str]:
    result: dict[str, str] = {}
    for directory, dirs, files in os.walk(cwd, followlinks=False):
        parent = Path(directory)
        # Skip links and Windows directory junctions; never hash an external tree.
        dirs[:] = [
            d for d in dirs if not (parent / d).is_symlink() and not (parent / d).is_junction()
        ]
        for name in files:
            path = parent / name
            if not path.is_symlink() and path.is_file():
                rel = path.relative_to(cwd).as_posix()
                with resolve_workspace_path(cwd, rel).open("rb") as source:
                    result[rel] = hashlib.file_digest(source, "sha256").hexdigest()
    return result
