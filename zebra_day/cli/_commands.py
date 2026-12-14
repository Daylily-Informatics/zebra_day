"""Explicit cli-core-yo registration helpers for zebra_day."""

from __future__ import annotations

import inspect
from collections.abc import Callable, Sequence
from typing import Any

from cli_core_yo.registry import CommandRegistry
from cli_core_yo.spec import CommandPolicy

ZEBRA_RUNTIME_TAG = "zebra-runtime"

EXEMPT = CommandPolicy(mutates_state=False, runtime_guard="exempt")
EXEMPT_JSON = CommandPolicy(mutates_state=False, supports_json=True, runtime_guard="exempt")
EXEMPT_MUTATING = CommandPolicy(mutates_state=True, runtime_guard="exempt")
EXEMPT_MUTATING_JSON = CommandPolicy(
    mutates_state=True,
    supports_json=True,
    runtime_guard="exempt",
)
EXEMPT_MUTATING_INTERACTIVE = CommandPolicy(
    mutates_state=True,
    interactive=True,
    runtime_guard="exempt",
)

REQUIRED = CommandPolicy(
    mutates_state=False, runtime_guard="required", prereq_tags=frozenset({ZEBRA_RUNTIME_TAG})
)
REQUIRED_JSON = CommandPolicy(
    mutates_state=False,
    supports_json=True,
    runtime_guard="required",
    prereq_tags=frozenset({ZEBRA_RUNTIME_TAG}),
)
REQUIRED_MUTATING = CommandPolicy(
    mutates_state=True,
    runtime_guard="required",
    prereq_tags=frozenset({ZEBRA_RUNTIME_TAG}),
)
REQUIRED_MUTATING_JSON = CommandPolicy(
    mutates_state=True,
    supports_json=True,
    runtime_guard="required",
    prereq_tags=frozenset({ZEBRA_RUNTIME_TAG}),
)
REQUIRED_MUTATING_INTERACTIVE = CommandPolicy(
    mutates_state=True,
    interactive=True,
    runtime_guard="required",
    prereq_tags=frozenset({ZEBRA_RUNTIME_TAG}),
)
REQUIRED_LONG_RUNNING = CommandPolicy(
    mutates_state=False,
    long_running=True,
    runtime_guard="required",
    prereq_tags=frozenset({ZEBRA_RUNTIME_TAG}),
)
REQUIRED_MUTATING_LONG_RUNNING = CommandPolicy(
    mutates_state=True,
    long_running=True,
    runtime_guard="required",
    prereq_tags=frozenset({ZEBRA_RUNTIME_TAG}),
)

COLLECT = CommandPolicy(
    mutates_state=True,
    supports_json=True,
    supports_jsonl=True,
    long_running=True,
    runtime_guard="required",
    prereq_tags=frozenset({ZEBRA_RUNTIME_TAG}),
)
FORWARD = CommandPolicy(
    mutates_state=True,
    forward_args=True,
    runtime_guard="required",
    prereq_tags=frozenset({ZEBRA_RUNTIME_TAG}),
)

CommandDef = tuple[str, Callable[..., Any], CommandPolicy]


def help_text(callback: Callable[..., Any]) -> str:
    """Return deterministic CLI help text from the callback docstring."""
    return inspect.getdoc(callback) or ""


def register_group_commands(
    registry: CommandRegistry,
    group_path: str,
    group_help: str,
    commands: Sequence[CommandDef],
) -> None:
    """Register one explicit command group and its command callbacks."""
    registry.add_group(group_path, help_text=group_help)
    for name, callback, policy in commands:
        registry.add_command(
            group_path,
            name,
            callback,
            help_text=help_text(callback),
            policy=policy,
        )
