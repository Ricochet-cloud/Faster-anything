"""CLI entry point for ``python -m fasteranything.benchmarks``."""

from __future__ import annotations

import argparse
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Literal, NoReturn

from pydantic import ValidationError

from fasteranything.contracts import IntegrityError, load_strict_json
from fasteranything.execution import resolve_workspace_path

from .models import BenchmarkPhase
from .runner import (
    BenchmarkCancelledError,
    BenchmarkTimeoutError,
    execute_benchmark_request,
    write_json_atomic,
)

ExitCode = Literal[0, 1, 2, 3, 4]


class _ArgumentError(ValueError):
    """Raised by ArgumentParser instead of calling sys.exit directly."""


class _StrictArgumentParser(argparse.ArgumentParser):
    def error(self, message: str) -> NoReturn:
        raise _ArgumentError(message)


def _build_parser() -> argparse.ArgumentParser:
    parser = _StrictArgumentParser(
        prog="python -m fasteranything.benchmarks",
        description="Execute Faster-anything benchmark prepare/run protocol requests.",
    )
    parser.add_argument("--request", required=True, help="Workspace-relative request JSON path")
    parser.add_argument("--response", required=True, help="Workspace-relative response JSON path")
    parser.add_argument(
        "--workspace",
        type=Path,
        default=None,
        help="Workspace root directory (defaults to current working directory)",
    )
    parser.add_argument(
        "--spec",
        default=None,
        help="Optional workspace-relative benchmark_spec.json path",
    )
    parser.add_argument(
        "--phase",
        choices=("public", "final_confirmation"),
        default=None,
        help="Optional phase override for prepare requests",
    )
    parser.add_argument(
        "--overall-timeout-ms",
        type=int,
        default=None,
        help="Optional overall timeout budget in milliseconds",
    )
    return parser


def _resolve_workspace_file(workspace: Path, raw_path: str) -> Path:
    try:
        return resolve_workspace_path(workspace, raw_path)
    except (ValueError, RuntimeError) as exc:
        raise IntegrityError("path is outside the allowed workspace") from exc


def main(argv: Sequence[str] | None = None) -> int:
    """Run the benchmarks CLI and return standard protocol exit codes 0/1/2/3/4."""
    parser = _build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except _ArgumentError as exc:
        print(f"benchmarks CLI argument error: {exc}", file=sys.stderr)
        return 2
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 2
        return 0 if code == 0 else 2

    if args.overall_timeout_ms is not None and args.overall_timeout_ms <= 0:
        print("benchmarks CLI argument error: --overall-timeout-ms must be > 0", file=sys.stderr)
        return 2

    try:
        workspace = (args.workspace or Path.cwd()).resolve(strict=True)
        if not workspace.is_dir():
            raise OSError("workspace is not a directory")
        request_path = _resolve_workspace_file(workspace, args.request)
        response_path = _resolve_workspace_file(workspace, args.response)
        if request_path == response_path or (
            response_path.exists() and request_path.exists() and request_path.samefile(response_path)
        ):
            raise IntegrityError("request and response must be distinct files")

        if not request_path.is_file():
            raise OSError(f"request file not found: {args.request}")
        raw_bytes = request_path.read_bytes()
        raw_data = load_strict_json(raw_bytes)

        artifact_path = response_path.parent / f"{response_path.stem}.analysis.json"
        phase_arg: BenchmarkPhase | None = args.phase
        outcome = execute_benchmark_request(
            raw_data,
            workspace,
            spec_path=args.spec,
            phase=phase_arg,
            artifact_path=artifact_path,
            overall_timeout_ms=args.overall_timeout_ms,
        )
        write_json_atomic(response_path, outcome.response.model_dump(mode="json"))
        return outcome.exit_code
    except IntegrityError as exc:
        print(f"benchmarks integrity violation: {exc}", file=sys.stderr)
        return 3
    except (ValidationError, ValueError, KeyError, TypeError, UnicodeDecodeError) as exc:
        print(f"benchmarks protocol validation error: {exc}", file=sys.stderr)
        return 2
    except (BenchmarkCancelledError, BenchmarkTimeoutError, KeyboardInterrupt) as exc:
        print(f"benchmarks cancelled or timed out: {exc}", file=sys.stderr)
        return 4
    except Exception as exc:
        print(f"benchmarks internal error: {exc}", file=sys.stderr)
        return 1
