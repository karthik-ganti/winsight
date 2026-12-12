"""Server settings, read from environment variables (see server/README.md)."""
import os
import secrets
from dataclasses import dataclass, field
from pathlib import Path


def _env(name: str, default: str = "") -> str:
    return os.environ.get(name, default)


@dataclass
class Settings:
    data_dir: Path = field(default_factory=lambda: Path(_env("WINSIGHT_DATA_DIR", "server_data")))
    database_url: str = field(default_factory=lambda: _env("WINSIGHT_DATABASE_URL", ""))
    secret_key: str = field(default_factory=lambda: _env("WINSIGHT_SECRET_KEY", ""))
    token_hours: int = field(default_factory=lambda: int(_env("WINSIGHT_TOKEN_HOURS", "12")))
    public_url: str = field(default_factory=lambda: _env("WINSIGHT_PUBLIC_URL", "http://localhost:8000"))
    # "0" = only the first account may register (use when the server is public)
    open_registration: bool = field(default_factory=lambda: _env("WINSIGHT_OPEN_REGISTRATION", "1") != "0")
    # Alerts
    telegram_bot_token: str = field(default_factory=lambda: _env("TELEGRAM_BOT_TOKEN"))
    smtp_host: str = field(default_factory=lambda: _env("SMTP_HOST"))
    smtp_port: int = field(default_factory=lambda: int(_env("SMTP_PORT", "587")))
    smtp_user: str = field(default_factory=lambda: _env("SMTP_USER"))
    smtp_password: str = field(default_factory=lambda: _env("SMTP_PASSWORD"))
    smtp_from: str = field(default_factory=lambda: _env("SMTP_FROM"))
    vapid_subject: str = field(default_factory=lambda: _env("WINSIGHT_VAPID_SUBJECT", "mailto:admin@example.com"))
    alert_cooldown_s: int = field(default_factory=lambda: int(_env("WINSIGHT_ALERT_COOLDOWN_S", "600")))
    # Remote commands
    command_ttl_s: int = field(default_factory=lambda: int(_env("WINSIGHT_COMMAND_TTL_S", "300")))
    snapshot_retention_days: int = 7

    def __post_init__(self):
        self.data_dir.mkdir(parents=True, exist_ok=True)
        if not self.database_url:
            self.database_url = f"sqlite:///{(self.data_dir / 'winsight.db').as_posix()}"
        if not self.secret_key:
            # Dev convenience: persist a random key so tokens survive restarts.
            key_file = self.data_dir / "secret_key"
            if not key_file.exists():
                key_file.write_text(secrets.token_urlsafe(48))
            self.secret_key = key_file.read_text().strip()

    @property
    def vapid_key_path(self) -> Path:
        return self.data_dir / "vapid_private.pem"

    @property
    def signing_key_path(self) -> Path:
        return self.data_dir / "command_signing_key.pem"
