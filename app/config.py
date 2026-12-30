"""Environment configuration and engine detection.

All environment lookups go through this module. Secret values are never logged.
"""

from __future__ import annotations

import math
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


def get_live_stt_vad_threshold() -> str:
    """Sarvam Realtime VAD speech threshold in [0.0, 1.0] (wire string)."""
    raw = os.environ.get("LIVE_STT_VAD_THRESHOLD", "0.55").strip()
    try:
        val = float(raw)
        if not math.isfinite(val):
            return "0.55"
        clamped = max(0.0, min(1.0, val))
        return str(clamped)
    except ValueError:
        return "0.55"


def get_live_stt_min_speech_ms() -> str:
    """Sarvam Realtime VAD minimum speech duration in ms (>= 0, wire string)."""
    raw = os.environ.get("LIVE_STT_MIN_SPEECH_MS", "350").strip()
    try:
        val = int(raw)
        return str(max(0, val))
    except ValueError:
        return "350"


def get_live_stt_prefix_padding_ms() -> str:
    """Sarvam Realtime VAD prefix padding in ms (>= 0, wire string)."""
    raw = os.environ.get("LIVE_STT_PREFIX_PADDING_MS", "300").strip()
    try:
        val = int(raw)
        return str(max(0, val))
    except ValueError:
        return "300"


def get_turn_merge_ms() -> int:
    """Normal merge window (ms) for possibly continuing Sarvam transcript.final events."""
    raw = os.environ.get("TURN_MERGE_MS", "900").strip()
    try:
        val = int(raw)
        return val if val >= 0 else 900
    except ValueError:
        return 900


def get_turn_fast_flush_ms() -> int:
    """Fast flush delay (ms) when merged pending final text looks complete."""
    raw = os.environ.get("TURN_FAST_FLUSH_MS", "250").strip()
    try:
        val = int(raw)
        return val if val >= 0 else 250
    except ValueError:
        return 250


def get_turn_max_hold_ms() -> int:
    """Hard cap (ms) on how long the oldest buffered final may be held before flushing."""
    raw = os.environ.get("TURN_MAX_HOLD_MS", "2200").strip()
    try:
        val = int(raw)
        return val if val >= 0 else 2200
    except ValueError:
        return 2200


def get_noise_gate_enabled() -> bool:
    """Whether the server-side PCM noise gate is active on /ws/stt (default enabled)."""
    raw = os.environ.get("NOISE_GATE_ENABLED", "1").strip().lower()
    if raw in ("0", "false", "no", "off"):
        return False
    return True


def get_noise_gate_floor_dbfs() -> float:
    """Initial adaptive noise floor in dBFS (default -50.0)."""
    raw = os.environ.get("NOISE_GATE_FLOOR_DBFS", "-50").strip()
    try:
        val = float(raw)
        if not math.isfinite(val):
            return -50.0
        return max(-120.0, min(0.0, val))
    except ValueError:
        return -50.0


def get_noise_gate_min_floor_dbfs() -> float:
    """Minimum clamped adaptive noise floor in dBFS (default -70.0)."""
    raw = os.environ.get("NOISE_GATE_MIN_FLOOR_DBFS", "-70").strip()
    try:
        val = float(raw)
        if not math.isfinite(val):
            return -70.0
        return max(-120.0, min(0.0, val))
    except ValueError:
        return -70.0


def get_noise_gate_margin_db() -> float:
    """Margin (dB) above the adaptive noise floor required to classify a frame as speech."""
    raw = os.environ.get("NOISE_GATE_MARGIN_DB", "8").strip()
    try:
        val = float(raw)
        if not math.isfinite(val):
            return 8.0
        return max(0.0, val)
    except ValueError:
        return 8.0


def get_noise_gate_hangover_ms() -> int:
    """Hangover duration (ms) to keep passing audio after the last speech frame."""
    raw = os.environ.get("NOISE_GATE_HANGOVER_MS", "500").strip()
    try:
        val = int(raw)
        return val if val >= 0 else 500
    except ValueError:
        return 500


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


def get_google_client_id() -> str:
    return os.environ.get("GOOGLE_OAUTH_CLIENT_ID", "").strip()


def get_google_client_secret() -> str:
    return os.environ.get("GOOGLE_OAUTH_CLIENT_SECRET", "").strip()


def get_public_base_url() -> str:
    raw = os.environ.get("PUBLIC_BASE_URL", "http://localhost:3012").strip()
    return (raw or "http://localhost:3012").rstrip("/")


def get_google_redirect_uri() -> str:
    return f"{get_public_base_url().rstrip('/')}/api/integrations/google/callback"


def is_google_calendar_configured() -> bool:
    return bool(get_google_client_id() and get_google_client_secret())


def get_app_encryption_key() -> str:
    return os.environ.get("APP_ENCRYPTION_KEY", "").strip()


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
