from __future__ import annotations

import json
import os
from pathlib import Path

_ENV_LOADED = False


def ensure_env_loaded() -> None:
    global _ENV_LOADED
    if _ENV_LOADED:
        return
    try:
        from dotenv import load_dotenv
    except ImportError:
        pass
    else:
        load_dotenv(Path.cwd() / ".env")
    _ENV_LOADED = True


def resolve_credentials_path(explicit: str | None = None) -> str | None:
    """Return path to a service-account JSON file for Vertex AI."""
    ensure_env_loaded()
    if explicit:
        p = Path(explicit).expanduser()
        if p.is_file():
            return str(p.resolve())

    for key in ("GOOGLE_APPLICATION_CREDENTIALS", "GCP_CREDENTIALS_JSON"):
        raw = (os.environ.get(key) or "").strip()
        if not raw:
            continue
        if raw.startswith("{"):
            # Inline JSON in env (single-line only)
            path = Path.cwd() / ".gcp-credentials.runtime.json"
            path.write_text(raw, encoding="utf-8")
            os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = str(path.resolve())
            return str(path.resolve())
        p = Path(raw).expanduser()
        if p.is_file():
            os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = str(p.resolve())
            return str(p.resolve())

    for candidate in ("gcp-credentials.json", "service-account.json"):
        p = Path.cwd() / candidate
        if p.is_file():
            os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = str(p.resolve())
            return str(p.resolve())
    return None


def resolve_gcp_project_id(cfg_value: str | None = None) -> str | None:
    ensure_env_loaded()
    return (cfg_value or os.environ.get("GCP_PROJECT_ID") or "").strip() or None


def resolve_gcp_region(cfg_value: str | None = None) -> str:
    ensure_env_loaded()
    return (cfg_value or os.environ.get("GCP_REGION") or "us-central1").strip()


def log_vertex_config_missing_once() -> None:
    print(
        json.dumps(
            {
                "news_llm_disabled": True,
                "reason": "Set GCP_PROJECT_ID and GCP_CREDENTIALS_JSON (path to service account JSON) in .env",
            },
            ensure_ascii=False,
        )
    )
