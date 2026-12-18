"""Configuration lue depuis l'environnement (fichier .env sur le VPS)."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()


def _bool(name: str, default: bool) -> bool:
    return os.getenv(name, str(default)).strip().lower() in {"1", "true", "yes", "oui"}


@dataclass(frozen=True)
class Settings:
    model: str = os.getenv("GCITT_MODEL", "claude-opus-5-5")
    effort: str = os.getenv("GCITT_EFFORT", "high")
    max_budget_usd: float = float(os.getenv("GCITT_MAX_BUDGET_USD", "5"))
    db_path: Path = Path(os.getenv("GCITT_DB_PATH", "data/gcitt.db"))
    # Serveur Playwright MCP (réseau Docker Paperclip), ex. http://playwright-mcp:8931/mcp. Vide = désactivé.
    playwright_mcp_url: str = os.getenv("PLAYWRIGHT_MCP_URL", "").strip()

    admin_user: str = os.getenv("GCITT_ADMIN_USER", "direction")
    admin_password: str = os.getenv("GCITT_ADMIN_PASSWORD", "")
    public_base_url: str = os.getenv("GCITT_PUBLIC_BASE_URL", "http://localhost:8000").rstrip("/")

    smtp_host: str = os.getenv("SMTP_HOST", "")
    smtp_port: int = int(os.getenv("SMTP_PORT", "587"))
    smtp_user: str = os.getenv("SMTP_USER", "")
    smtp_password: str = os.getenv("SMTP_PASSWORD", "")
    smtp_starttls: bool = _bool("SMTP_STARTTLS", True)
    mail_from_name: str = os.getenv("MAIL_FROM_NAME", "GCITT BENIN")
    mail_from_address: str = os.getenv("MAIL_FROM_ADDRESS", "")
    mail_reply_to: str = os.getenv("MAIL_REPLY_TO", "")
    mail_daily_limit: int = int(os.getenv("MAIL_DAILY_LIMIT", "40"))
    mail_postal_address: str = os.getenv("MAIL_POSTAL_ADDRESS", "GCITT BENIN SA, Bénin")


settings = Settings()
