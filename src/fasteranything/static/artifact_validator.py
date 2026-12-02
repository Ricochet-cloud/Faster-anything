"""Validate candidate artifacts for integrity and workspace safety."""

import hashlib
from pathlib import Path
from typing import Any

from fasteranything.contracts import CandidateArtifact, SourceSnapshot


class ArtifactValidator:
    """Validates candidate artifact files."""

    def __init__(self, workspace: Path) -> None:
        self.workspace = workspace.resolve()
        self.errors: list[str] = []

    def validate(self, candidate: CandidateArtifact, all_snapshot_files: list[Path]) -> bool:
        """
        Validate candidate artifact:
        - File paths exist and are within workspace
        - SHA256 hashes match
        - No symlink/junction escapes
        - No path traversal

        Returns True if valid, False otherwise.
        """
        self.errors.clear()

        # Validate manifest snapshot files
        if not self._validate_snapshot(candidate.candidate_manifest, all_snapshot_files):
            return False

        # Validate wrapper file
        if not self._validate_file(candidate.wrapper):
            return False

        # Validate build file (optional but should exist)
        if candidate.build:
            if not self._validate_file(candidate.build):
                return False

        # Validate binary file (optional)
        if candidate.binary:
            if not self._validate_file(candidate.binary):
                return False

        return len(self.errors) == 0

    def _validate_snapshot(self, snapshot: SourceSnapshot, all_files: list[Path]) -> bool:
        """Validate files in snapshot."""
        for file_digest in snapshot.files:
            path_str = file_digest.path

            # Check path safety
            if not self._is_safe_path(path_str):
                self.errors.append(f"Path traversal risk: {path_str}")
                return False

            # Check if file exists
            full_path = self.workspace / path_str
            if not full_path.exists():
                self.errors.append(f"File not found: {path_str}")
                return False

            # Verify SHA256
            if not self._verify_hash(full_path, file_digest.sha256):
                self.errors.append(f"Hash mismatch: {path_str}")
                return False

        return True

    def _validate_file(self, file_digest: Any) -> bool:
        """Validate a single file (wrapper, build, binary)."""
        path_str = file_digest.path

        # Check path safety
        if not self._is_safe_path(path_str):
            self.errors.append(f"Path traversal risk: {path_str}")
            return False

        # Check if file exists
        full_path = self.workspace / path_str
        if not full_path.exists():
            self.errors.append(f"File not found: {path_str}")
            return False

        # Verify SHA256
        if not self._verify_hash(full_path, file_digest.sha256):
            self.errors.append(f"Hash mismatch: {path_str}")
            return False

        # Check for symlinks/junctions
        if full_path.is_symlink():
            self.errors.append(f"Symlink not allowed: {path_str}")
            return False

        return True

    @staticmethod
    def _is_safe_path(path_str: str) -> bool:
        """Check for path traversal attempts."""
        # Reject absolute paths
        if Path(path_str).is_absolute():
            return False

        # Reject .. traversal
        if ".." in path_str:
            return False

        # Reject leading slashes after normalization
        normalized = Path(path_str).as_posix()
        if normalized.startswith("/"):
            return False

        return True

    @staticmethod
    def _verify_hash(file_path: Path, expected_sha256: str) -> bool:
        """Verify file SHA256 hash."""
        sha256_hash = hashlib.sha256()

        try:
            with open(file_path, "rb") as f:
                for chunk in iter(lambda: f.read(4096), b""):
                    sha256_hash.update(chunk)
        except (IOError, OSError):
            return False

        actual_hash = sha256_hash.hexdigest()
        return actual_hash == expected_sha256.lower()

    def get_errors(self) -> list[str]:
        """Get validation error messages."""
        return self.errors.copy()
