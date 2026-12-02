"""Local execution interface shared by all modules."""

from .paths import resolve_workspace_path
from .service import ExecutionService, LocalExecutionService

__all__ = ["ExecutionService", "LocalExecutionService", "resolve_workspace_path"]
