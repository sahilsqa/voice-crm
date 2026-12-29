"""Text-to-speech synthesis via Sarvam Bulbul v4 Flash REST and streaming APIs."""

from __future__ import annotations

import base64
from collections.abc import Iterator
import logging
import re

import httpx

from app.config import (
    get_sarvam_api_key,
    get_tts_language,
    get_tts_model,
    get_tts_speaker,
)

logger = logging.getLogger("groundvoice.tts")

SARVAM_BASE_URL = "https://api.sarvam.ai"
SARVAM_TTS_URL = f"{SARVAM_BASE_URL}/text-to-speech"
SARVAM_TTS_STREAM_URL = f"{SARVAM_BASE_URL}/text-to-speech/stream"
MAX_TTS_CHARS = 600


class TTSUnavailableError(Exception):
    """Raised when no text-to-speech engine key is configured."""


_WEEKDAY_FULL = {
    "Mon": "Monday",
    "Tue": "Tuesday",
    "Tues": "Tuesday",
    "Wed": "Wednesday",
    "Weds": "Wednesday",
    "Thu": "Thursday",
    "Thur": "Thursday",
    "Thurs": "Thursday",
    "Fri": "Friday",
    "Sat": "Saturday",
    "Sun": "Sunday",
}
_WEEKDAY_NAMES = "Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday"


def _hour_to_12(h: int, m: int) -> str:
    suffix = "AM" if h < 12 else "PM"
    h12 = h % 12
    if h12 == 0:
        h12 = 12
    return f"{h12} {suffix}" if m == 0 else f"{h12}:{m:02d} {suffix}"


def speech_normalize(text: str) -> str:
    """Expand abbreviations that TTS reads badly (weekday short forms, 24h times, IST, INR) into speech text.

    Display text stays compact ("Tue–Thu 11:00–13:00 IST"); only the text sent to Sarvam is expanded.
    """
    s = text or ""

    # 1) times: ranges "11:00–13:00" -> "11 AM to 1 PM", singles "09:30" -> "9:30 AM" (single pass)
    def _time_match(match: re.Match[str]) -> str:
        h1, m1 = int(match.group(1)), int(match.group(2))
        if not (0 <= h1 <= 23 and 0 <= m1 <= 59):
            return match.group(0)
        first = _hour_to_12(h1, m1)
        if match.group(3) is None:
            return first
        h2, m2 = int(match.group(3)), int(match.group(4))
        if not (0 <= h2 <= 23 and 0 <= m2 <= 59):
            return match.group(0)
        return f"{first} to {_hour_to_12(h2, m2)}"

    s = re.sub(
        r"\b(\d{1,2}):(\d{2})(?:\s*[–—-]\s*(\d{1,2}):(\d{2}))?\b",
        _time_match,
        s,
    )

    # 2) weekday abbreviations -> full names ("Tue–Thu" / "Tue, Wed" / "Tue and Thu")
    def _day_repl(match: re.Match[str]) -> str:
        token = match.group(0)
        if token == "Sun":
            # "Sun" is also a brand/name word; only expand it in a weekday context
            tail = s[match.end() : match.end() + 4]
            if not re.match(r"^\s*(IST|to|[–—,-])", tail):
                return token
        return _WEEKDAY_FULL.get(token, token)

    s = re.sub(
        r"\b(Mon|Tue|Tues|Wed|Weds|Thu|Thur|Thurs|Fri|Sat|Sun)\b(?!\.)",
        _day_repl,
        s,
    )
    # 3) weekday ranges "Tuesday–Thursday" / "Tuesday - Thursday" -> "Tuesday to Thursday"
    s = re.sub(
        rf"\b({_WEEKDAY_NAMES})\s*[–—-]\s*({_WEEKDAY_NAMES})\b",
        r"\1 to \2",
        s,
    )

    # 5) " / " between alternatives -> " or "
    s = re.sub(r"\s+/\s+", " or ", s)

    # 6) IST -> India time, INR/₹ amounts -> "35,000 rupees"
    s = re.sub(r"\bIST\b", "India time", s)
    s = re.sub(r"(?:\bINR\b|₹)\s*(\d[\d,]*(?:\.\d+)?)", r"\1 rupees", s)
    s = re.sub(r"\bINR\b\s*", "rupees ", s)
    return s


def _clean_text(text: str) -> str:
    """Strip markdown asterisks/backticks, normalize for speech, and trim to MAX_TTS_CHARS."""
    cleaned = re.sub(r"[*`]+", "", text or "")
    cleaned = speech_normalize(cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:MAX_TTS_CHARS].strip()


def _prepare_request(text: str, language: str | None = None) -> tuple[str, dict[str, str]]:
    """Validate API key and build Sarvam TTS request payload."""
    api_key = get_sarvam_api_key()
    if not api_key:
        raise TTSUnavailableError(
            "Text-to-speech requires SARVAM_API_KEY (Sarvam Bulbul)."
        )

    cleaned = _clean_text(text)
    if not cleaned:
        raise ValueError("Text for speech synthesis cannot be empty.")

    payload = {
        "text": cleaned,
        "language_code": (language or "").strip() or get_tts_language(),
        "model": get_tts_model(),
        "speaker": get_tts_speaker(),
        "output_audio_codec": "mp3",
    }
    return api_key, payload


def synthesize(text: str, language: str | None = None) -> bytes:
    """Synthesize text into MP3 bytes using Sarvam Bulbul TTS."""
    api_key, payload = _prepare_request(text, language=language)
    headers = {"api-subscription-key": api_key}

    with httpx.Client(timeout=60.0) as client:
        resp = client.post(SARVAM_TTS_URL, headers=headers, json=payload)
        resp.raise_for_status()
        body = resp.json()

    audios = body.get("audios") or []
    if not audios or not isinstance(audios[0], str) or not audios[0].strip():
        raise ValueError("Text-to-speech response contained no audio.")

    return base64.b64decode(audios[0])


def stream_synthesize(text: str, language: str | None = None) -> Iterator[bytes]:
    """Stream MP3 audio bytes using Sarvam Bulbul streaming TTS."""
    api_key, payload = _prepare_request(text, language=language)
    headers = {
        "api-subscription-key": api_key,
        "Content-Type": "application/json",
    }
    timeout = httpx.Timeout(60.0, connect=10.0)

    def _iter_chunks() -> Iterator[bytes]:
        with httpx.stream(
            "POST",
            SARVAM_TTS_STREAM_URL,
            headers=headers,
            json=payload,
            timeout=timeout,
        ) as resp:
            resp.raise_for_status()
            yield from resp.iter_bytes()

    return _iter_chunks()
