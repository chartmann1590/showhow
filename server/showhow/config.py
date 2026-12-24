"""Runtime configuration. Everything comes from SHOWHOW_* environment variables."""
import os
from pathlib import Path


def _env(name: str, default: str = "") -> str:
    return os.environ.get(f"SHOWHOW_{name}", default).strip()


class Config:
    def __init__(self) -> None:
        self.data_dir = Path(_env("DATA_DIR", "./data")).resolve()
        self.web_dir = Path(_env("WEB_DIR", str(Path(__file__).resolve().parents[2] / "web" / "dist")))
        self.public_url = _env("PUBLIC_URL", "http://localhost:8080").rstrip("/")
        # Other addresses the same install answers on (for example a tailnet name).
        self.extra_origins = [o.rstrip("/") for o in _env("EXTRA_ORIGINS").split(",") if o.strip()]
        self.ollama_url = _env("OLLAMA_URL", "http://localhost:11434").rstrip("/")
        self.vision_model = _env("VISION_MODEL", "qwen3-vl:4b-instruct")
        self.text_model = _env("TEXT_MODEL", "qwen3:8b")
        self.whisper_url = _env("WHISPER_URL").rstrip("/")
        self.max_upload_mb = int(_env("MAX_UPLOAD_MB", "20480"))
        self.max_steps = int(_env("MAX_STEPS", "1000"))
        self.youtube = _env("YOUTUBE", "true").lower() not in ("false", "0", "no", "off")
        self.ai_patience = int(_env("AI_PATIENCE", "7200"))  # seconds to wait for an AI server that is away
        self.session_days = int(_env("SESSION_DAYS", "30"))
        self.downloads_url = _env("DOWNLOADS_URL", "https://github.com/chartmann1590/showhow/releases/latest")
        self.push_contact = _env("PUSH_CONTACT", self.public_url)

    @property
    def rec_dir(self) -> Path:
        return self.data_dir / "recordings"


config = Config()
