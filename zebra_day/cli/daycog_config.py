"""Selected daycog configuration for Zebra CLI commands."""

from __future__ import annotations

import os
from pathlib import Path


def load_daycog_contract() -> dict[str, str]:
    """Read one selected daycog contract. Never mix account settings from several sources."""
    from daylily_auth_cognito.cli.config import CognitoConfig

    path = Path(os.environ.get("ZEBRA_DAY_DAYCOG_CONFIG_PATH", "").strip())
    if not path.is_absolute():
        raise ValueError(
            "Set ZEBRA_DAY_DAYCOG_CONFIG_PATH to an absolute daycog configuration file"
        )
    cfg = CognitoConfig.from_file(path)
    if not cfg.cognito_domain:
        raise ValueError("The selected daycog file requires COGNITO_DOMAIN")
    return {
        "region": cfg.region,
        "user_pool_id": cfg.user_pool_id,
        "app_client_id": cfg.app_client_id,
        "aws_profile": cfg.aws_profile or "",
        "cognito_domain": cfg.cognito_domain,
        "client_name": cfg.client_name or "",
        "callback_url": cfg.callback_url or "",
        "logout_url": cfg.logout_url or "",
    }
