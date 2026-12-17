"""Process entry point: Slack Socket Mode bot."""
from __future__ import annotations

import logging

from opsbrain.config import Settings, get_settings
from opsbrain.logging_setup import configure_logging

log = logging.getLogger(__name__)


def missing_config(settings: Settings) -> list[str]:
    """Names of required env vars that are empty."""
    required = {
        "SLACK_BOT_TOKEN": settings.slack_bot_token,
        "SLACK_APP_TOKEN": settings.slack_app_token,
        "GROQ_API_KEY": settings.groq_api_key,
    }
    return [name for name, value in required.items() if not value]


def main() -> None:
    settings = get_settings()
    configure_logging(settings.log_level)
    missing = missing_config(settings)
    if missing:
        log.error("missing_config: %s", ", ".join(missing))
        raise SystemExit(1)
    if not settings.admin_slack_user_ids:
        log.warning("ADMIN_SLACK_USER_IDS is empty: nobody can run /sync")
    from opsbrain.slack.app import build_slack_app, start_socket_mode

    app = build_slack_app(settings)
    log.info("slack_socket_mode_starting")
    start_socket_mode(app, settings)


if __name__ == "__main__":
    main()
