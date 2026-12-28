"""Environment configuration and engine detection.

All environment lookups go through this module. Secret values are never logged.
"""

from __future__ import annotations

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env", override=False)

STAGES: list[str] = [
    "new",
    "contacted",
    "qualified",
    "proposal",
    "negotiation",
    "won",
    "lost",
]


def get_port() -> int:
    raw = os.environ.get("PORT", "3012").strip()
    try:
        return int(raw)
    except ValueError:
        return 3012


def get_db_path() -> Path:
    raw = os.environ.get("DB_PATH", "").strip()
    if raw:
        p = Path(raw)
        return p if p.is_absolute() else (BASE_DIR / p)
    return BASE_DIR / "data" / "app.db"


def get_model_path() -> Path:
    raw = os.environ.get("MODEL_PATH", "").strip()
    if raw:
        p = Path(raw)
        return p if p.is_absolute() else (BASE_DIR / p)
    return BASE_DIR / "app" / "model.joblib"


def get_seed_customers_path() -> Path:
    raw = os.environ.get("SEED_CUSTOMERS_PATH", "").strip()
    if raw:
        p = Path(raw)
        return p if p.is_absolute() else (BASE_DIR / p)
    return BASE_DIR / "data" / "seed_customers.json"


def get_history_deals_path() -> Path:
    raw = os.environ.get("HISTORY_DEALS_PATH", "").strip()
    if raw:
        p = Path(raw)
        return p if p.is_absolute() else (BASE_DIR / p)
    return BASE_DIR / "data" / "history_deals.csv"


def get_sarvam_api_key() -> str:
    return os.environ.get("SARVAM_API_KEY", "").strip()


def get_stt_language() -> str:
    return os.environ.get("STT_LANGUAGE", "en-IN").strip() or "en-IN"


def get_live_stt_url() -> str:
    default_url = "wss://api.sarvam.ai/speech-to-text-realtime/ws"
    return os.environ.get("LIVE_STT_URL", default_url).strip() or default_url


def get_live_stt_model() -> str:
    return os.environ.get("LIVE_STT_MODEL", "saaras:v4").strip() or "saaras:v4"


def get_live_stt_silence_ms() -> int:
    raw = os.environ.get("LIVE_STT_SILENCE_MS", "450").strip()
    try:
        val = int(raw)
        return val if val > 0 else 450
    except ValueError:
        return 450


def get_turn_merge_ms() -> int:
    """Debounce window (ms) for merging consecutive Sarvam transcript.final events."""
    raw = os.environ.get("TURN_MERGE_MS", "1500").strip()
    try:
        val = int(raw)
        return val if val >= 0 else 1500
    except ValueError:
        return 1500


def get_live_stt_language() -> str:
    raw = os.environ.get("LIVE_STT_LANGUAGE", "").strip()
    return raw or get_stt_language()


def is_live_stt_enabled() -> bool:
    raw = os.environ.get("LIVE_STT_ENABLED", "").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    return bool(get_sarvam_api_key())


def get_tts_model() -> str:
    return os.environ.get("TTS_MODEL", "bulbul:v4-flash").strip() or "bulbul:v4-flash"


def get_tts_speaker() -> str:
    return os.environ.get("TTS_SPEAKER", "simran_en_customer").strip() or "simran_en_customer"


def get_tts_language() -> str:
    return os.environ.get("TTS_LANGUAGE", "en-IN").strip() or "en-IN"


def get_stt_api_key() -> str:
    return os.environ.get("STT_API_KEY", "").strip()


def get_stt_base_url() -> str:
    url = os.environ.get("STT_BASE_URL", "https://api.groq.com/openai/v1").strip()
    return (url or "https://api.groq.com/openai/v1").rstrip("/")


def get_stt_model() -> str:
    return os.environ.get("STT_MODEL", "whisper-large-v3-turbo").strip() or "whisper-large-v3-turbo"


def get_fallback_api_key() -> str:
    return os.environ.get("FALLBACK_API_KEY", "").strip()


def get_fallback_base_url() -> str:
    url = os.environ.get("FALLBACK_BASE_URL", "https://api.deepseek.com").strip()
    return (url or "https://api.deepseek.com").rstrip("/")


def get_fallback_model() -> str:
    return os.environ.get("FALLBACK_MODEL", "deepseek-chat").strip() or "deepseek-chat"


def get_apollo_api_key() -> str:
    return os.environ.get("APOLLO_API_KEY", "").strip()


def detect_engines() -> dict[str, str]:
    """Return active engine names for /api/health (never exposes keys)."""
    has_fallback = bool(get_fallback_api_key())
    has_sarvam = bool(get_sarvam_api_key())
    has_stt = bool(get_stt_api_key())
    has_apollo = bool(get_apollo_api_key())

    if has_fallback:
        base = get_fallback_base_url().lower()
        model = get_fallback_model().lower()
        llm_engine = "fallback"
        for name in ("deepseek", "openai", "groq", "openrouter", "together", "fireworks", "ollama"):
            if name in base or name in model:
                llm_engine = name
                break
    else:
        llm_engine = "local"

    if has_sarvam:
        stt_engine = "sarvam-saaras"
    elif has_stt:
        stt_base = get_stt_base_url().lower()
        if "groq" in stt_base:
            stt_engine = "groq-whisper"
        elif "openai" in stt_base:
            stt_engine = "openai-whisper"
        else:
            stt_engine = "whisper"
    else:
        stt_engine = "none"

    tts_engine = "sarvam-bulbul" if has_sarvam else "none"
    live_stt_engine = "sarvam-realtime" if is_live_stt_enabled() else "none"

    return {
        "llm": llm_engine,
        "stt": stt_engine,
        "live_stt": live_stt_engine,
        "tts": tts_engine,
        "enrich": "apollo" if has_apollo else "mock-apollo",
    }
