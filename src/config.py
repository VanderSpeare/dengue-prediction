"""
config.py – Centralised configuration loader for Dengue Prediction System.

Loads environment variables from .env file (if present) using python-dotenv,
then exposes typed settings throughout the application.

Usage:
    from config import settings
    api_key = settings.GEMINI_API_KEY
"""
import os
import sys
import logging
from pathlib import Path

logger = logging.getLogger(__name__)

# Locate .env in the project root (two levels up from src/config.py)
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_ENV_FILE = _PROJECT_ROOT / ".env"


def _load_dotenv() -> None:
    """Load .env file using python-dotenv (if installed), else skip silently."""
    try:
        from dotenv import load_dotenv
        if _ENV_FILE.exists():
            load_dotenv(dotenv_path=_ENV_FILE, override=False)
            logger.debug(f"Loaded .env from {_ENV_FILE}")
        else:
            logger.debug(".env file not found – relying on system environment variables.")
    except ImportError:
        logger.debug("python-dotenv not installed – relying on system environment variables.")


_load_dotenv()

DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
_DEPRECATED_GEMINI_PREFIXES = ("gemini-1.5", "gemini-2.0", "gemini-2.5")


def _get_env_or_secret(key: str, default: str | None = None) -> str | None:
    """Read a config value from environment variables, falling back to st.secrets if loaded."""
    val = os.getenv(key)
    if val is not None and str(val).strip():
        return str(val).strip()
    st = sys.modules.get("streamlit")
    if st is not None:
        try:
            secrets = getattr(st, "secrets", None)
            if secrets is not None and key in secrets:
                sval = secrets[key]
                if sval is not None and str(sval).strip():
                    return str(sval).strip()
        except Exception:
            pass
    return default


class _Settings:
    """Typed access to all environment variables used by the application."""

    # ---- Gemini / Google AI ------------------------------------------
    @property
    def GEMINI_API_KEY(self) -> str | None:
        """Primary Google Gemini API key."""
        return _get_env_or_secret("GEMINI_API_KEY") or _get_env_or_secret("GOOGLE_API_KEY")

    @property
    def GEMINI_MODEL(self) -> str:
        """Gemini model name (default: gemini-3.5-flash-lite).
        Active verified models:
          gemini-3.5-flash-lite  <- fastest, cheapest (default / recommended)
          gemini-3.7-flash       <- high-speed, agentic
          gemini-3.8-flash       <- newer high-speed flash
          gemini-3.1-pro-preview <- most capable
        Legacy gemini-1.5 / 2.0 / 2.5 values automatically fall back to DEFAULT_GEMINI_MODEL.
        """
        raw = (_get_env_or_secret("GEMINI_MODEL", DEFAULT_GEMINI_MODEL) or DEFAULT_GEMINI_MODEL).strip()
        if raw.lower().startswith(_DEPRECATED_GEMINI_PREFIXES):
            logger.warning(
                "Deprecated GEMINI_MODEL=%r detected; falling back to %r.",
                raw,
                DEFAULT_GEMINI_MODEL,
            )
            return DEFAULT_GEMINI_MODEL
        return raw

    # ---- Google Maps (optional) --------------------------------------
    @property
    def GOOGLE_MAPS_API_KEY(self) -> str | None:
        return _get_env_or_secret("GOOGLE_MAPS_API_KEY")

    # ---- Open-Meteo Weather (optional) --------------------------------
    @property
    def OPEN_METEO_API_URL(self) -> str:
        return os.getenv(
            "OPEN_METEO_API_URL",
            "https://archive-api.open-meteo.com/v1/archive"
        )

    # ---- WeatherAPI.com (ưu tiên cho dữ liệu thời tiết lịch sử) ------
    @property
    def WEATHERAPI_KEY(self) -> str | None:
        """API key của WeatherAPI.com (https://www.weatherapi.com).
        Lấy tại: https://www.weatherapi.com/my/
        Biến .env: WEATHERAPI_KEY
        """
        return _get_env_or_secret("WEATHERAPI_KEY") or _get_env_or_secret("WEATHER_API_KEY")

    # ---- Logging -------------------------------------------------------
    @property
    def LOG_LEVEL(self) -> str:
        return os.getenv("LOG_LEVEL", "INFO").upper()

    def __repr__(self) -> str:
        key = self.GEMINI_API_KEY
        masked = (key[:8] + "***") if key and key != "your_gemini_api_key_here" else "NOT SET"
        return (
            f"<Settings GEMINI_API_KEY={masked} "
            f"GEMINI_MODEL={self.GEMINI_MODEL} "
            f"LOG_LEVEL={self.LOG_LEVEL}>"
        )


settings = _Settings()
