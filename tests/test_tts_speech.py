"""Tests for TTS speech normalization (weekday abbreviations, 24h times, IST, INR)."""

from __future__ import annotations

import pytest

from app import tts


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("Tue–Thu 11:00–13:00 IST", "Tuesday to Thursday 11 AM to 1 PM India time"),
        ("Tuesday–Thursday 11:00–13:00 IST", "Tuesday to Thursday 11 AM to 1 PM India time"),
        ("Wed–Thu 16:00–17:30 IST", "Wednesday to Thursday 4 PM to 5:30 PM India time"),
        ("Today / Tomorrow 10:30–12:00 IST", "Today or Tomorrow 10:30 AM to 12 PM India time"),
        ("Tue–Fri 15:00–17:00 IST", "Tuesday to Friday 3 PM to 5 PM India time"),
        ("Mon, Wed and Fri at 09:00", "Monday, Wednesday and Friday at 9 AM"),
        ("Sun–Thu 10:00 to 12:00", "Sunday to Thursday 10 AM to 12 PM"),
        ("INR 35,000", "35,000 rupees"),
        ("₹35,000 total", "35,000 rupees total"),
        ("Meeting at 12:00", "Meeting at 12 PM"),
        ("Friday 11 a.m. call locked in", "Friday 11 a.m. call locked in"),
    ],
)
def test_speech_normalize(raw: str, expected: str) -> None:
    assert tts.speech_normalize(raw) == expected


def test_speech_normalize_keeps_sun_as_word() -> None:
    # "Sun" as a brand/word must not become "Sunday"
    assert tts.speech_normalize("Sun Pharma is the client") == "Sun Pharma is the client"


def test_speech_normalize_idempotent() -> None:
    once = tts.speech_normalize("Tue–Thu 11:00–13:00 IST")
    assert tts.speech_normalize(once) == once


def test_clean_text_applies_speech_normalize() -> None:
    cleaned = tts._clean_text("**Tue–Thu 11:00–13:00 IST** is your window")
    assert "Tuesday to Thursday" in cleaned
    assert "Tue" not in cleaned.replace("Tuesday", "")
    assert "*" not in cleaned
