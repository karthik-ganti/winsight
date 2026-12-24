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
    # "Keep me signed in" (the Android app): longer sessions, token kept in encrypted storage
    remember_days: int = field(default_factory=lambda: int(_env("WINSIGHT_REMEMBER_DAYS", "30")))
    public_url: str = field(default_factory=lambda: _env("WINSIGHT_PUBLIC_URL", "http://localhost:8000"))
    # "0" = only the first account may register (use when the server is public)
    open_registration: bool = field(default_factory=lambda: _env("WINSIGHT_OPEN_REGISTRATION", "1") != "0")
    # "Sign in with Google" (Android app): the OAuth Web client id(s) Google ID tokens must be
    # issued to, comma-separated (not secret). Empty = Google sign-in off.
    google_client_ids: list[str] = field(default_factory=lambda: [
        c.strip() for c in _env("WINSIGHT_GOOGLE_CLIENT_IDS").split(",") if c.strip()])
    # Alerts
    telegram_bot_token: str = field(default_factory=lambda: _env("TELEGRAM_BOT_TOKEN"))
    smtp_host: str = field(default_factory=lambda: _env("SMTP_HOST"))
    smtp_port: int = field(default_factory=lambda: int(_env("SMTP_PORT", "587")))
    smtp_user: str = field(default_factory=lambda: _env("SMTP_USER"))
    smtp_password: str = field(default_factory=lambda: _env("SMTP_PASSWORD"))
    smtp_from: str = field(default_factory=lambda: _env("SMTP_FROM"))
    vapid_subject: str = field(default_factory=lambda: _env("WINSIGHT_VAPID_SUBJECT", "mailto:admin@example.com"))
    alert_cooldown_s: int = field(default_factory=lambda: int(_env("WINSIGHT_ALERT_COOLDOWN_S", "600")))
    # Agent installer: a link (e.g. a GitHub release asset), or the file at <data_dir>/downloads/
    agent_download_url: str = field(default_factory=lambda: _env("WINSIGHT_AGENT_DOWNLOAD_URL"))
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

    @property
    def agent_installer_path(self) -> Path:
        return self.data_dir / "downloads" / "WinSight-Agent-Setup.exe"

    @property
    def fcm_key_path(self) -> Path:
        """Firebase service-account key (secret; app push is off when the file is missing)."""
        return Path(_env("WINSIGHT_FCM_KEY", str(self.data_dir / "fcm_service_account.json")))

    @property
    def app_apk_path(self) -> Path:
        return self.data_dir / "downloads" / "WinSight.apk"

    @property
    def app_download(self) -> str | None:
        """Where the "Get the Android app" links point, or None to hide them."""
        return "/download/app" if self.app_apk_path.is_file() else None

    @property
    def agent_download(self) -> str | None:
        """Where the dashboard's "Download agent" button points, or None to hide it."""
        if self.agent_download_url:
            return self.agent_download_url
        return "/download/agent" if self.agent_installer_path.is_file() else None
