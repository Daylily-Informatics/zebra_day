"""Deployment-aware XDG paths for zebra_day."""

from __future__ import annotations

import os
import re
from pathlib import Path

APP_NAME = "zebra_day"


def sanitize_deployment_code(value: str | None) -> str:
    """Reject a malformed selector instead of turning it into a different name."""
    if not value or not re.fullmatch(r"[A-Za-z0-9-]{2,24}", value):
        raise RuntimeError(
            "Set ZEBRA_DAY_DEPLOYMENT_CODE to a deployment name (2–24 letters, digits or hyphens)"
        )
    return value


def get_deployment_code(deployment: str | None = None) -> str:
    """A shared shell variable or Conda environment cannot select a deployment."""
    name = sanitize_deployment_code(
        deployment if deployment is not None else os.environ.get("ZEBRA_DAY_DEPLOYMENT_CODE")
    )
    for key in ("ZEBRA_DAY_DEPLOYMENT_CODE", "DEPLOYMENT_CODE", "LSMC_DEPLOYMENT_CODE"):
        if key in os.environ and os.environ[key] != name:
            raise RuntimeError(f"{key} conflicts with deployment {name}. Select one deployment.")
    conda = os.environ.get("CONDA_DEFAULT_ENV", "")
    if conda.startswith("ZEBRA_DAY-") and conda != f"ZEBRA_DAY-{name}":
        raise RuntimeError(f"Active environment {conda} conflicts with deployment {name}")
    return name


def get_app_dir_name() -> str:
    """Return the base XDG directory name."""
    return APP_NAME


def get_config_filename() -> str:
    """Return the deployment-scoped runtime config filename."""
    return f"zebra-day-config-{get_deployment_code()}.yaml"


def _get_xdg_dir(env_var: str) -> Path:
    env_value = os.environ.get(env_var)
    if not env_value:
        raise RuntimeError(f"{env_var} is required for Zebra Day runtime paths")
    path = Path(env_value)
    if not path.is_absolute():
        raise RuntimeError(f"{env_var} must be an absolute path: {env_value}")
    return path


def get_config_dir() -> Path:
    """Return the shared zebra_day config directory."""
    base = _get_xdg_dir("XDG_CONFIG_HOME")
    config_dir = base / APP_NAME
    config_dir.mkdir(parents=True, exist_ok=True)
    return config_dir


def get_config_file_path() -> Path:
    """Use the CLI invocation's selected path, or the service's explicit environment."""
    from cli_core_yo.errors import ContextNotInitializedError
    from cli_core_yo.runtime import get_context

    try:
        selected = get_context().settings.config
    except ContextNotInitializedError:
        raw = os.environ.get("ZEBRA_DAY_CONFIG_PATH", "")
    else:
        if selected is None:
            raise RuntimeError("Select a Zebra Day configuration with --config")
        raw = selected.original
    if not raw or not Path(raw).is_absolute():
        raise RuntimeError("Provide an absolute path in --config or ZEBRA_DAY_CONFIG_PATH")
    return Path(raw).resolve()


def get_data_dir() -> Path:
    """Return the deployment-scoped data directory."""
    deployment = get_deployment_code()
    base = _get_xdg_dir("XDG_DATA_HOME")
    data_dir = base / APP_NAME / deployment
    data_dir.mkdir(parents=True, exist_ok=True)
    return data_dir


def get_state_dir() -> Path:
    """Return the deployment-scoped state directory."""
    deployment = get_deployment_code()
    base = _get_xdg_dir("XDG_STATE_HOME")
    state_dir = base / APP_NAME / deployment
    state_dir.mkdir(parents=True, exist_ok=True)
    return state_dir


def get_cache_dir() -> Path:
    """Return the deployment-scoped cache directory."""
    deployment = get_deployment_code()
    base = _get_xdg_dir("XDG_CACHE_HOME")
    cache_dir = base / APP_NAME / deployment
    cache_dir.mkdir(parents=True, exist_ok=True)
    return cache_dir


def get_logs_dir() -> Path:
    """Return the logs directory for the active deployment."""
    logs_dir = get_state_dir() / "logs"
    logs_dir.mkdir(parents=True, exist_ok=True)
    return logs_dir


def get_generated_files_dir() -> Path:
    """Return the generated-files directory for previews and artifacts."""
    files_dir = get_cache_dir() / "generated"
    files_dir.mkdir(parents=True, exist_ok=True)
    return files_dir
