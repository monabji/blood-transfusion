"""Reproducible 24-task multi-file coding evaluation suite for TRANSFUSION."""

from .catalog import (
    TASKS,
    TaskSpec,
    apply_reference_fix,
    get_task,
    inject_hidden_tests,
    materialize_task,
)

__all__ = [
    "TASKS",
    "TaskSpec",
    "apply_reference_fix",
    "get_task",
    "inject_hidden_tests",
    "materialize_task",
]
