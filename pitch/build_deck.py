#!/usr/bin/env python3
"""Build GroundVoice technical + product deck (16:9 .pptx) with python-pptx.

Run with:  /home/sahil/.hermes/tools/python-3.14.9+20261021-linux-x64/bin/python3 build_deck.py
Output:    GroundVoice-Architecture-Deck.pptx  (+ PDF via soffice, PNGs via pdftoppm)
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Inches, Pt

HERE = Path(__file__).resolve().parent
OUT = HERE / "GroundVoice-Architecture-Deck.pptx"

# ---- brand palette (matches the live app) ----
INK = RGBColor(0x10, 0x16, 0x13)
MUTED = RGBColor(0x68, 0x73, 0x6C)
LINE = RGBColor(0xE3, 0xE7, 0xE2)
SOFT = RGBColor(0xF1, 0xF4, 0xF0)
BG = RGBColor(0xF6, 0xF7, 0xF5)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
ACCENT = RGBColor(0x0E, 0x9F, 0x6E)
ACCENT_SOFT = RGBColor(0xE4, 0xF5, 0xEC)
DARK = RGBColor(0x0B, 0x12, 0x10)
AMBER = RGBColor(0xB4, 0x53, 0x09)
AMBER_SOFT = RGBColor(0xFE, 0xF3, 0xE2)
RED = RGBColor(0xB9, 0x1C, 0x1C)

FONT = "Arial"
W, H = Inches(13.333), Inches(7.5)


def _rgb(hex_str: str) -> RGBColor:
    hex_str = hex_str.lstrip("#")
    return RGBColor(int(hex_str[0:2], 16), int(hex_str[2:4], 16), int(hex_str[4:6], 16))


def blank(prs: Presentation):
    return prs.slides.add_slide(prs.slide_layouts[6])


def rect(slide, x, y, w, h, fill=None, line=None, line_w=1.0, shape=MSO_SHAPE.RECTANGLE, radius=None):
    shp = slide.shapes.add_shape(shape, Emu(int(x)), Emu(int(y)), Emu(int(w)), Emu(int(h)))
    if fill is None:
        shp.fill.background()
    else:
        shp.fill.solid()
        shp.fill.fore_color.rgb = fill
    if line is None:
        shp.line.fill.background()
    else:
        shp.line.color.rgb = line
        shp.line.width = Pt(line_w)
    shp.shadow.inherit = False
    if radius is not None and shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        try:
            shp.adjustments[0] = radius
        except Exception:
            pass
    if shp.has_text_frame:
        shp.text_frame.text = ""
    return shp


def text(slide, x, y, w, h, runs, size=14, color=INK, bold=False, align=PP_ALIGN.LEFT,
         anchor=MSO_ANCHOR.TOP, spacing=1.15, space_after=0, font=FONT, glow=None):
    """runs: a string or list of strings (each a paragraph) or list of (text, dict) tuples."""
    tb = slide.shapes.add_textbox(Emu(int(x)), Emu(int(y)), Emu(int(w)), Emu(int(h)))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = Emu(0)
    tf.margin_top = tf.margin_bottom = Emu(0)
    tf.vertical_anchor = anchor
    paras = runs if isinstance(runs, list) else [runs]
    for i, item in enumerate(paras):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.alignment = align
        p.line_spacing = spacing
        p.space_after = Pt(space_after)
        if isinstance(item, tuple):
            content, opts = item
        else:
            content, opts = item, {}
        r = p.add_run()
        r.text = content
        f = r.font
        f.name = opts.get("font", font)
        f.size = Pt(opts.get("size", size))
        f.bold = opts.get("bold", bold)
        f.italic = opts.get("italic", False)
        col = opts.get("color", color)
        f.color.rgb = col if isinstance(col, RGBColor) else _rgb(col)
    return tb


def bullets(slide, x, y, w, h, items, size=13, color=INK, dot_color=ACCENT, gap=6):
    """Simple dot bullets drawn with a leading run."""
    tb = slide.shapes.add_textbox(Emu(int(x)), Emu(int(y)), Emu(int(w)), Emu(int(h)))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = Emu(0)
    tf.margin_top = tf.margin_bottom = Emu(0)
    for i, item in enumerate(items):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.line_spacing = 1.12
        p.space_after = Pt(gap)
        r1 = p.add_run()
        r1.text = "•  "
        r1.font.name = FONT
        r1.font.size = Pt(size)
        r1.font.color.rgb = dot_color
        r1.font.bold = True
        if isinstance(item, tuple):
            content, bold = item
        else:
            content, bold = item, False
        r2 = p.add_run()
        r2.text = content
        r2.font.name = FONT
        r2.font.size = Pt(size)
        r2.font.bold = bold
        r2.font.color.rgb = color
    return tb


def pill(slide, x, y, label, fill=ACCENT_SOFT, fg=ACCENT, size=10.5, pad=0.14, bold=True):
    lines = label.count("\n") + 1
    w = Inches(0.30 + len(label) * (0.082 * size / 10.5) + pad * 2)
    h = Inches(0.30 + (lines - 1) * 0.22)
    shp = rect(slide, x, y, w, h, fill=fill, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.5)
    tf = shp.text_frame
    tf.margin_left = tf.margin_right = Emu(0)
    tf.margin_top = tf.margin_bottom = Emu(0)
    tf.word_wrap = False
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = label
    r.font.name = FONT
    r.font.size = Pt(size)
    r.font.bold = bold
    r.font.color.rgb = fg
    return shp, w


def kicker(slide, label, num=None):
    y = Inches(0.52)
    if num is not None:
        pill(slide, Inches(0.8), y - Inches(0.03), num, fill=INK, fg=WHITE, size=10)
        xx = Inches(1.52)
    else:
        xx = Inches(0.8)
    text(slide, xx, y, Inches(8), Inches(0.3), label.upper(), size=10.5, color=MUTED, bold=True)


def header(slide, title, kicker_label=None, num=None, sub=None, on_dark=False):
    if kicker_label:
        kicker(slide, kicker_label, num)
    col = WHITE if on_dark else INK
    text(slide, Inches(0.8), Inches(0.92), Inches(11.7), Inches(0.9), title, size=30, color=col, bold=True, spacing=1.02)
    if sub:
        text(slide, Inches(0.8), Inches(1.78), Inches(11.3), Inches(0.5), sub, size=14,
             color=RGBColor(0xB9, 0xC6, 0xBD) if on_dark else MUTED)


def footer(slide, label, page_no, on_dark=False):
    col = RGBColor(0x8A, 0x97, 0x90) if on_dark else MUTED
    text(slide, Inches(0.8), H - Inches(0.52), Inches(8), Inches(0.25), label, size=9, color=col)
    text(slide, W - Inches(1.6), H - Inches(0.52), Inches(0.8), Inches(0.25), f"{page_no:02d}", size=9,
         color=col, align=PP_ALIGN.RIGHT, bold=True)


def card(slide, x, y, w, h, title, body, accent=ACCENT, fill=WHITE, title_size=14, body_size=11.5,
         num=None, line=LINE):
    shp = rect(slide, x, y, w, h, fill=fill, line=line, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.06)
    pad = Inches(0.26)
    cy = y + pad - Inches(0.02)
    if num is not None:
        text(slide, x + pad, cy, Inches(0.5), Inches(0.3), num, size=12, color=accent, bold=True)
        cy += Inches(0.28)
    text(slide, x + pad, cy, w - 2 * pad, Inches(0.35), title, size=title_size, color=INK, bold=True)
    ty = cy + Inches(0.36)
    text(slide, x + pad, ty, w - 2 * pad, h - (ty - y) - Inches(0.15), body, size=body_size, color=MUTED,
         spacing=1.18)
    return shp


def arrow(slide, x, y, w, h, color=ACCENT):
    return rect(slide, x, y, w, h, fill=color, shape=MSO_SHAPE.RIGHT_ARROW)


def box(slide, x, y, w, h, title, sub=None, fill=WHITE, line=LINE, accent=ACCENT, title_size=12, sub_size=10,
        title_col=INK, w_line=1.0):
    shp = rect(slide, x, y, w, h, fill=fill, line=line, line_w=w_line, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
    tf = shp.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = Inches(0.08)
    tf.margin_top = tf.margin_bottom = Inches(0.04)
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = title
    r.font.name = FONT
    r.font.size = Pt(title_size)
    r.font.bold = True
    r.font.color.rgb = title_col
    if sub:
        p2 = tf.add_paragraph()
        p2.alignment = PP_ALIGN.CENTER
        r2 = p2.add_run()
        r2.text = sub
        r2.font.name = FONT
        r2.font.size = Pt(sub_size)
        r2.font.color.rgb = MUTED
    return shp


def table(slide, x, y, w, h, rows, col_widths=None, header_fill=INK, header_fg=WHITE, size=10.5,
          row_fill_alt=SOFT, header_size=10.5):
    """rows: list of list of strings; first row is header."""
    nrows, ncols = len(rows), len(rows[0])
    gt = slide.shapes.add_table(nrows, ncols, Emu(int(x)), Emu(int(y)), Emu(int(w)), Emu(int(h)))
    tbl = gt.table
    # disable banded default styling gives weird colors -> set explicitly
    tbl.first_row = True
    tbl.horz_banding = False
    if col_widths:
        total = sum(col_widths)
        for i, cw in enumerate(col_widths):
            tbl.columns[i].width = Emu(int(w * cw / total))
    for ri, row in enumerate(rows):
        tbl.rows[ri].height = Emu(int(h / nrows))
        for ci, val in enumerate(row):
            cell = tbl.cell(ri, ci)
            cell.margin_left = Inches(0.1)
            cell.margin_right = Inches(0.08)
            cell.margin_top = Inches(0.03)
            cell.margin_bottom = Inches(0.03)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            tf = cell.text_frame
            tf.word_wrap = True
            p = tf.paragraphs[0]
            r = p.add_run()
            r.text = str(val)
            r.font.name = FONT
            r.font.size = Pt(header_size if ri == 0 else size)
            r.font.bold = ri == 0 or ci == 0
            r.font.color.rgb = header_fg if ri == 0 else INK
            cell.fill.solid()
            if ri == 0:
                cell.fill.fore_color.rgb = header_fill
            else:
                cell.fill.fore_color.rgb = WHITE if ri % 2 == 0 else row_fill_alt
    return gt


def image(slide, path, x, y, w=None, h=None, radius=True, border=True):
    if not Path(path).exists():
        return
    pic = slide.shapes.add_picture(str(path), Emu(int(x)), Emu(int(y)),
                                   width=Emu(int(w)) if w else None, height=Emu(int(h)) if h else None)
    if border:
        ln = pic.line
        ln.color.rgb = LINE
        ln.width = Pt(1.0)
    return pic


def notes(slide, txt):
    slide.notes_slide.notes_text_frame.text = txt


# =====================================================================
# SLIDES
# =====================================================================
def build():
    prs = Presentation()
    prs.slide_width = W
    prs.slide_height = H
    pno = 1

    # ---------- 1. COVER ----------
    s = blank(prs)
    rect(s, 0, 0, W, H, fill=DARK)
    # soft radial-ish glow blobs via large ovals
    g1 = rect(s, W - Inches(5.2), -Inches(1.6), Inches(7.0), Inches(7.0), fill=RGBColor(0x0F, 0x3D, 0x2E), shape=MSO_SHAPE.OVAL)
    g2 = rect(s, W - Inches(3.4), Inches(2.2), Inches(4.6), Inches(4.6), fill=RGBColor(0x0C, 0x2E, 0x23), shape=MSO_SHAPE.OVAL)
    g3 = rect(s, W - Inches(2.9), Inches(2.6), Inches(2.6), Inches(2.6), fill=ACCENT, shape=MSO_SHAPE.OVAL)
    pill(s, Inches(0.9), Inches(0.85), "HACKATHON PROJECT  ·  2026", fill=RGBColor(0x1B, 0x2B, 0x24), fg=RGBColor(0x7E, 0xE0, 0xB4), size=10.5)
    text(s, Inches(0.9), Inches(2.05), Inches(8.4), Inches(1.5), "GroundVoice", size=64, color=WHITE, bold=True, spacing=0.95)
    text(s, Inches(0.9), Inches(3.45), Inches(7.6), Inches(1.7),
         "A voice-first sales copilot that runs on a phone call — it listens to the rep, asks the questions they missed, scores the deal and logs the CRM.",
         size=18, color=RGBColor(0xC8, 0xD6, 0xCE), spacing=1.25)
    _, ww = pill(s, Inches(0.9), Inches(5.35), "Sarvam STT + TTS", fill=RGBColor(0x1B, 0x2B, 0x24), fg=WHITE, size=11)
    pill(s, Inches(0.9) + ww + Inches(0.16), Inches(5.35), "DeepSeek LLM", fill=RGBColor(0x1B, 0x2B, 0x24), fg=WHITE, size=11)
    _, ww2 = pill(s, Inches(0.9) + ww + Inches(0.16), Inches(5.35), "DeepSeek LLM", fill=RGBColor(0x1B, 0x2B, 0x24), fg=WHITE, size=11)
    pill(s, Inches(0.9) + ww + ww2 + Inches(0.32), Inches(5.35), "GBDT conversion model", fill=RGBColor(0x1B, 0x2B, 0x24), fg=WHITE, size=11)
    text(s, Inches(0.9), Inches(6.55), Inches(8), Inches(0.4), "live: voice.147.224.212.127.nip.io   ·   repo: github.com/sahilsqa / voice-crm",
         size=10.5, color=RGBColor(0x7E, 0x91, 0x88))
    notes(s, "GroundVoice — voice-first CRM copilot for sales reps selling Mera.work (employee monitoring). "
             "Built end-to-end: voice call UI, real-time streaming STT, conversational coach, GBDT scoring, CRM writes.")
    pno += 1

    # ---------- 2. THE PROBLEM ----------
    s = blank(prs)
    rect(s, 0, 0, W, H, fill=BG)
    header(s, "Sales teams lose the deal in the gap between the meeting and the CRM.",
           kicker_label="The problem", num="01",
           sub="A field rep finishes a call and types nothing — or writes a one-liner that tells the next person nothing.")
    cw = Inches(3.7)
    gap = Inches(0.28)
    y0 = Inches(2.6)
    cards = [
        ("The rep forgets", "Memory after a 40-minute meeting is partial. Stage, budget, competitor, timeline — most of it is never written down."),
        ("The CRM stays stale", "Notes arrive days later, if at all. Managers plan from a pipeline that doesn't match reality."),
        ("The next call starts cold", "No win probability, no proof point, no best time to call — the rep improvises again."),
    ]
    for i, (t, b) in enumerate(cards):
        card(s, Inches(0.8) + i * (cw + gap), y0, cw, Inches(2.35), t, b, num=f"0{i+1}", title_size=17, body_size=13)
    text(s, Inches(0.8), Inches(5.45), Inches(11.7), Inches(0.8),
         "GroundVoice closes the gap: the rep talks to an agent for 60 seconds after the meeting — the agent asks the missing questions, scores the deal live, and the CRM is filled from the conversation.",
         size=15, color=INK, spacing=1.3)
    footer(s, "GroundVoice · Hackathon 2026", pno)
    pno += 1

    # ---------- 3. WHAT IT IS (product in one breath) ----------
    s = blank(prs)
    rect(s, 0, 0, W, H, fill=WHITE)
    header(s, "A sales copilot you actually talk to.", kicker_label="The product", num="02",
           sub="Three tabs. One loop: prepare → talk → the CRM updates itself.")
    # left: three tabs mock cards
    tabs = [
        ("Coach", "Pick a customer. The agent knows the deal, asks one missed question at a time and tells you how to win it.", ACCENT_SOFT, ACCENT),
        ("Log", "Talk or type what happened. Review the extracted stage, amount, note and task — then Confirm & write.", SOFT, INK),
        ("Pipeline", "Every deal ranked by win likelihood, with activity, notes and history on tap.", SOFT, INK),
    ]
    tx = Inches(0.8)
    tw = Inches(3.55)
    for i, (name, desc, bg, fg) in enumerate(tabs):
        y = Inches(2.55) + i * Inches(1.38)
        rect(s, tx, y, tw, Inches(1.2), fill=bg, line=LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.1)
        pill(s, tx + Inches(0.22), y + Inches(0.18), name, fill=fg, fg=WHITE if fg != INK else WHITE, size=11)
        text(s, tx + Inches(0.22), y + Inches(0.6), tw - Inches(0.44), Inches(0.5), desc, size=11.5, color=INK if bg != SOFT else MUTED)
    # right: call screen screenshot
    image(s, "/tmp/deck-shots/call-screen.png", Inches(7.1), Inches(2.3), h=Inches(4.6))
    # caption right of phone
    text(s, Inches(9.55), Inches(2.6), Inches(3.2), Inches(0.4), "Voice call view", size=13, bold=True, color=INK)
    text(s, Inches(9.55), Inches(3.0), Inches(3.2), Inches(2.6),
         "A full-screen call UI, not a chat box:\npulsing orb, live waveform from the mic, captions of what you and the coach said, Mute / End / Notes, and the coach's answers spoken back in ~2 s.",
         size=11.5, color=MUTED, spacing=1.22)
    footer(s, "GroundVoice · Hackathon 2026", pno)
    pno += 1

    # ---------- 4. THE CONVERSATION LOOP ----------
    s = blank(prs)
    rect(s, 0, 0, W, H, fill=BG)
    header(s, "The loop: listen → think → speak → write.", kicker_label="How a call works", num="03",
           sub="One turn = your speech in, the coach's reply out, the deal state updated.")
    # 5-step pipeline
    steps = [
        ("1", "Rep talks", "Mic audio streams as 16 kHz PCM over a WebSocket while you speak.", ACCENT),
        ("2", "Sarvam hears", "Saaras v4 realtime STT returns partial text, then a final transcript 0.45 s after you stop.", RGBColor(0x0E, 0x7A, 0x8C)),
        ("3", "Coach thinks", "DeepSeek reply in ~1.2 s + deterministic slot extraction, re-scoring, next question.", RGBColor(0x5B, 0x21, 0xB6)),
        ("4", "Sarvam speaks", "Bulbul v4 Flash streams sentence-by-sentence MP3 (~0.3 s to first audio).", RGBColor(0xB4, 0x53, 0x09)),
        ("5", "CRM updates", "Confirm & write commits deal, note, task, meeting in one SQLite transaction.", RGBColor(0x0F, 0x76, 0x6E)),
    ]
    bw = Inches(2.18)
    bgap = Inches(0.16)
    for i, (num, t, b, col) in enumerate(steps):
        x = Inches(0.8) + i * (bw + bgap)
        rect(s, x, Inches(2.55), bw, Inches(2.65), fill=WHITE, line=LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
        pill(s, x + Inches(0.2), Inches(2.72), num, fill=col, fg=WHITE, size=11)
        text(s, x + Inches(0.2), Inches(3.2), bw - Inches(0.4), Inches(0.4), t, size=14, bold=True, color=INK)
        text(s, x + Inches(0.2), Inches(3.6), bw - Inches(0.4), Inches(1.5), b, size=10.5, color=MUTED, spacing=1.18)
        if i < 4:
            arrow(s, x + bw + Inches(0.01), Inches(3.72), Inches(0.14), Inches(0.3), color=RGBColor(0xC5, 0xCE, 0xC8))
    # natural turn-taking strip
    rect(s, Inches(0.8), Inches(5.5), Inches(11.73), Inches(1.15), fill=WHITE, line=LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
    text(s, Inches(1.05), Inches(5.68), Inches(2.6), Inches(0.3), "Natural turn-taking", size=13, bold=True, color=INK)
    text(s, Inches(3.5), Inches(5.66), Inches(8.8), Inches(0.9),
         "Short pauses don't make the coach jump in: finals are merged over a 1.5 s window, a rep mid-briefing gets a short “Got it” ack with no new question, and the next question only comes once the briefing is complete.",
         size=11.5, color=MUTED, spacing=1.22)
    footer(s, "GroundVoice · measured on the live deployment", pno)
    pno += 1

    # ---------- 5. VOICE UX: latency engineering ----------
    s = blank(prs)
    rect(s, 0, 0, W, H, fill=WHITE)
    header(s, "Voice that keeps up with a human conversation.", kicker_label="Latency engineering", num="04",
           sub="The first version was 10 s per turn. It now starts speaking ~2 s after the rep stops — and streams the rest.")
    rows = [
        ["Stage", "v1 (record → upload → reply)", "now (streaming loop)", "Measured"],
        ["Speech → text", "record full utterance, 800 ms VAD, REST STT ~2.0 s", "streaming WebSocket + Sarvam VAD, final 0.45 s after stop", "0.45 s"],
        ["LLM reply", "DeepSeek ~1.3 s (350–450 char answers)", "DeepSeek ~1.2 s, replies capped at 220 chars / 30 words", "1.2 s"],
        ["Text → audio", "full MP3 synthesised then played, ~3.1 s", "sentence-split, streamed TTS, next sentence preloaded", "0.3 s TTFB"],
        ["Turn total", "~10 s dead air", "~2 s to first audio, continuous after", "-80%"],
    ]
    table(s, Inches(0.8), Inches(2.5), Inches(11.73), Inches(2.9), rows, col_widths=[1.5, 3.4, 4.2, 1.3], size=10.5)
    # little comparison bars
    y = Inches(5.45)
    text(s, Inches(0.8), y, Inches(2), Inches(0.3), "Turn latency", size=11, color=MUTED, bold=True)
    rect(s, Inches(0.8), y + Inches(0.38), Inches(11.73), Inches(0.34), fill=SOFT, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.5)
    rect(s, Inches(0.8), y + Inches(0.38), Inches(8.2), Inches(0.34), fill=RGBColor(0xD9, 0xDE, 0xDA), shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.5)
    text(s, Inches(9.2), y + Inches(0.41), Inches(3.2), Inches(0.3), "before · ~10 s", size=10, color=MUTED)
    rect(s, Inches(0.8), y + Inches(0.84), Inches(1.7), Inches(0.34), fill=ACCENT, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.5)
    text(s, Inches(2.65), y + Inches(0.87), Inches(3.2), Inches(0.3), "after · ~2 s to first audio", size=10, color=ACCENT, bold=True)
    footer(s, "GroundVoice · measured on voice.147.224.212.127.nip.io", pno)
    pno += 1

    # ---------- 6. ARCHITECTURE ----------
    s = blank(prs)
    rect(s, 0, 0, W, H, fill=BG)
    header(s, "Technical architecture — everything under the hood.", kicker_label="How it is built", num="05",
           sub="One FastAPI service + SQLite + a single-page frontend. Three external AI APIs, two of them from Sarvam.")
    # layers
    lx, lw = Inches(0.8), Inches(11.73)
    # Browser layer
    rect(s, lx, Inches(2.42), lw, Inches(1.28), fill=WHITE, line=LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.05)
    pill(s, lx + Inches(0.2), Inches(2.56), "BROWSER", fill=INK, fg=WHITE, size=9.5)
    text(s, lx + Inches(0.2), Inches(2.95), Inches(2.4), Inches(0.4), "Single-page app", size=12.5, bold=True, color=INK)
    text(s, lx + Inches(2.6), Inches(2.92), Inches(8.9), Inches(0.7),
         "Vanilla HTML/CSS/JS (no framework, no build) · inline SVG icons · AudioWorklet mic capture → 16 kHz PCM · WebSocket for live audio · call view with orb, waveform, captions · fetch for REST.",
         size=10.5, color=MUTED, spacing=1.18)
    arrow(s, lx + lw / 2 - Inches(0.16), Inches(3.72), Inches(0.32), Inches(0.28))
    # App layer
    rect(s, lx, Inches(4.06), lw, Inches(1.42), fill=WHITE, line=LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.05)
    pill(s, lx + Inches(0.2), Inches(4.2), "SERVER", fill=ACCENT, fg=WHITE, size=9.5)
    text(s, lx + Inches(0.2), Inches(4.58), Inches(2.4), Inches(0.4), "FastAPI + Uvicorn", size=12.5, bold=True, color=INK)
    mods = [
        ("live_stt.py", "WS relay + turn merge"),
        ("coach.py", "slots · best time · proof · reply"),
        ("predict.py", "GBDT scoring + drivers"),
        ("planner.py / crm.py", "plan → confirm → CRM"),
        ("tts.py · stt.py", "Sarvam Bulbul · Saaras"),
        ("llm.py · enrich.py", "DeepSeek structured JSON"),
    ]
    mx = lx + Inches(2.6)
    mw = Inches(1.46)
    for i, (m, d) in enumerate(mods):
        x = mx + i * (mw + Inches(0.06))
        rect(s, x, Inches(4.22), mw, Inches(1.06), fill=SOFT, line=LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.12)
        text(s, x + Inches(0.06), Inches(4.36), mw - Inches(0.12), Inches(0.3), m, size=8.5, bold=True, color=INK, align=PP_ALIGN.CENTER)
        text(s, x + Inches(0.06), Inches(4.66), mw - Inches(0.12), Inches(0.55), d, size=7.5, color=MUTED, align=PP_ALIGN.CENTER, spacing=1.05)
    arrow(s, lx + lw / 2 - Inches(0.16), Inches(5.5), Inches(0.32), Inches(0.28))
    # Data + external layer
    rect(s, lx, Inches(5.8), Inches(5.75), Inches(1.12), fill=WHITE, line=LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.05)
    pill(s, lx + Inches(0.2), Inches(5.9), "DATA", fill=INK, fg=WHITE, size=9)
    text(s, lx + Inches(0.2), Inches(6.26), Inches(5.2), Inches(0.6),
         "SQLite (WAL) · 12 tables: customers, deals, notes, activities, events, enrichments, plans, predictions, prep_briefs, coach_sessions, coach_messages · GBDT model.joblib",
         size=9.5, color=MUTED, spacing=1.15)
    rect(s, lx + Inches(5.98), Inches(5.8), Inches(5.75), Inches(1.12), fill=WHITE, line=LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.05)
    pill(s, lx + Inches(5.98) + Inches(0.2), Inches(5.9), "EXTERNAL APIS", fill=RGBColor(0x0E, 0x7A, 0x8C), fg=WHITE, size=9)
    ext = [("Sarvam Saaras v4", "realtime STT"), ("Sarvam Bulbul v4", "streaming TTS"), ("DeepSeek chat", "OpenAI-compat. LLM"), ("Apollo (optional)", "mock fallback")]
    for i, (n, d) in enumerate(ext):
        x = lx + Inches(6.18) + (i % 2) * Inches(2.7)
        yy = Inches(6.3) + (i // 2) * Inches(0.34)
        text(s, x, yy, Inches(1.6), Inches(0.25), n, size=8.5, bold=True, color=INK)
        text(s, x + Inches(1.62), yy + Inches(0.01), Inches(1.05), Inches(0.25), d, size=8, color=MUTED)
    footer(s, "GroundVoice · Hackathon 2026", pno)
    pno += 1

    # ---------- 7. STACK TABLE ----------
    s = blank(prs)
    rect(s, 0, 0, W, H, fill=WHITE)
    header(s, "Languages, libraries and infrastructure.", kicker_label="The stack", num="06",
           sub="Nothing exotic: Python, vanilla JS, SQLite — and five small dependencies.")
    left = [
        ["Layer", "What we use", "Why"],
        ["Language", "Python 3.12 · JavaScript (ES2020) · SQL · HTML/CSS", "one backend, zero frontend build step"],
        ["Web framework", "FastAPI + Uvicorn (REST + WebSocket)", "async WS relay, pydantic validation"],
        ["AI orchestration", "pydantic schemas + JSON-mode calls", "typed LLM outputs, validated"],
        ["Database", "SQLite (WAL mode) + raw SQL via sqlite3", "one file, transactional confirm"],
        ["ML", "scikit-learn GradientBoostingClassifier · numpy · joblib", "300 historical deals → win probability"],
        ["Voice", "sarvamai 0.1.52 SDK · websockets · ffmpeg (chunking)", "Sarvam realtime STT + Bulbul TTS"],
        ["HTTP", "httpx (sync + stream)", "TTS streaming, STT REST, LLM"],
    ]
    table(s, Inches(0.8), Inches(2.5), Inches(11.73), Inches(3.5), left, col_widths=[1.55, 4.6, 3.3], size=10)
    text(s, Inches(0.8), Inches(6.25), Inches(11.7), Inches(0.9),
         "Deployment: Docker image (python:3.12-slim) → single container on an Oracle Cloud ARM VPS, Caddy reverse proxy with auto-HTTPS on voice.147.224.212.127.nip.io. "
         "Config via environment variables only; no secrets in the repo. 45 pytest tests, all offline.",
         size=11, color=MUTED, spacing=1.25)
    footer(s, "GroundVoice · Hackathon 2026", pno)
    pno += 1

    # ---------- 8. CONVERSATIONAL COACH ----------
    s = blank(prs)
    rect(s, 0, 0, W, H, fill=BG)
    header(s, "The coach brain: what it knows, what it asks, what it says.", kicker_label="Conversational agent", num="07",
           sub="Every turn is grounded in the CRM record — and the agent decides the next question deterministically.")
    # left column: gap question priority
    rect(s, Inches(0.8), Inches(2.5), Inches(5.55), Inches(4.05), fill=WHITE, line=LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.05)
    text(s, Inches(1.05), Inches(2.7), Inches(5), Inches(0.35), "Slot-filling priority (first missing wins)", size=13.5, bold=True, color=INK)
    slots = ["customer", "decision maker", "budget / amount", "timeline", "competitor", "pain point", "next step"]
    for i, sl in enumerate(slots):
        yy = Inches(3.22) + i * Inches(0.42)
        pill(s, Inches(1.05), yy, f"{i+1}", fill=ACCENT if i < 3 else SOFT, fg=WHITE if i < 3 else MUTED, size=9.5)
        text(s, Inches(1.5), yy - Inches(0.01), Inches(4.2), Inches(0.32), sl, size=12, color=INK)
    text(s, Inches(1.05), Inches(6.2), Inches(5.1), Inches(0.25), "Slots are extracted from every message (regex + LLM) and stored on the session.", size=9.5, color=MUTED)
    # right column: three info blocks
    rx = Inches(6.6)
    rw = Inches(5.93)
    blocks = [
        ("Can it convert?", "Gradient-boosted decision tree trained on 300 historical deals (110 won, 36.7%) scores 10 features — employees, industry, seniority, amount, stage, competitor, touches, reply latency, decision-maker, source — with top drivers and similar won deals.", ACCENT),
        ("What to say", "3–5 talking points, a natural opening line, the likeliest objection with a counter, and 1–3 same-industry proof points (“clients like Narmada Packaging use Mera.work…”).", RGBColor(0x5B, 0x21, 0xB6)),
        ("When to call", "Deterministic rule engine: touches ≥ 4 → today; slow reply latency → early in the day; owner/director → Tue–Thu 11:00–13:00 IST, each with the reason.", RGBColor(0xB4, 0x53, 0x09)),
    ]
    for i, (t, b, col) in enumerate(blocks):
        yy = Inches(2.5) + i * Inches(1.38)
        rect(s, rx, yy, rw, Inches(1.22), fill=WHITE, line=LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.07)
        rect(s, rx, yy + Inches(0.12), Inches(0.06), Inches(0.98), fill=col)
        text(s, rx + Inches(0.28), yy + Inches(0.14), rw - Inches(0.5), Inches(0.3), t, size=12.5, bold=True, color=INK)
        text(s, rx + Inches(0.28), yy + Inches(0.48), rw - Inches(0.5), Inches(0.7), b, size=9.5, color=MUTED, spacing=1.14)
    footer(s, "GroundVoice · Hackathon 2026", pno)
    pno += 1

    # ---------- 9. VOICE PIPELINE DETAIL ----------
    s = blank(prs)
    rect(s, 0, 0, W, H, fill=WHITE)
    header(s, "The voice pipeline, step by step.", kicker_label="Streaming audio", num="08",
           sub="No recording, no upload, no 10-second wait. Audio flows both ways while the call is live.")
    # diagram
    y = Inches(2.55)
    # Browser mic
    box(s, Inches(0.8), y, Inches(2.0), Inches(1.1), "Browser mic", "AudioWorklet · 16 kHz PCM", fill=SOFT)
    arrow(s, Inches(2.9), y + Inches(0.4), Inches(0.34), Inches(0.3))
    box(s, Inches(3.32), y, Inches(2.1), Inches(1.1), "/ws/stt", "FastAPI WebSocket relay", fill=ACCENT_SOFT, line=ACCENT)
    arrow(s, Inches(5.52), y + Inches(0.4), Inches(0.34), Inches(0.3))
    box(s, Inches(5.94), y, Inches(2.25), Inches(1.1), "Sarvam Saaras v4", "realtime WS · VAD · partials", fill=SOFT)
    arrow(s, Inches(8.29), y + Inches(0.4), Inches(0.34), Inches(0.3))
    box(s, Inches(8.72), y, Inches(1.9), Inches(1.1), "Coach", "DeepSeek + rules", fill=SOFT)
    arrow(s, Inches(10.72), y + Inches(0.4), Inches(0.34), Inches(0.3))
    box(s, Inches(11.15), y, Inches(1.38), Inches(1.1), "Bulbul TTS", "stream MP3", fill=SOFT)
    # return arrows + notes
    text(s, Inches(0.8), y + Inches(1.35), Inches(11.7), Inches(0.35),
         "Events back to the browser: ready → speech_start → partial (live caption) → final (merged over 1.5 s) → reply → audio streamed sentence by sentence.",
         size=11, color=MUTED)
    # three fact cards
    facts = [
        ("0.45 s", "transcript.final after the rep stops speaking (Sarvam VAD, silence 450 ms)", ACCENT),
        ("1.5 s", "turn-merge window: short pauses don't trigger a coach reply", RGBColor(0x0E, 0x7A, 0x8C)),
        ("0.27 s", "TTFB of the streaming TTS request for the first sentence", RGBColor(0xB4, 0x53, 0x09)),
    ]
    for i, (big, cap, col) in enumerate(facts):
        x = Inches(0.8) + i * Inches(3.96)
        rect(s, x, Inches(4.5), Inches(3.75), Inches(1.55), fill=BG, line=LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
        text(s, x + Inches(0.3), Inches(4.62), Inches(3.2), Inches(0.65), big, size=32, bold=True, color=col)
        text(s, x + Inches(0.3), Inches(5.32), Inches(3.2), Inches(0.65), cap, size=11, color=MUTED, spacing=1.18)
    text(s, Inches(0.8), Inches(6.3), Inches(11.7), Inches(0.5),
         "Fallback path: if the socket can't connect, the same call screen records a clip and posts it to /api/coach/{id}/voice — no feature is lost.",
         size=10.5, color=MUTED)
    footer(s, "GroundVoice · measured on the live deployment", pno)
    pno += 1

    # ---------- 10. CRM ----------
    s = blank(prs)
    rect(s, 0, 0, W, H, fill=BG)
    header(s, "A real CRM behind it — not a demo table.", kicker_label="The CRM", num="09",
           sub="Every conversation writes structured records; the pipeline is scored by the model, not by opinion.")
    # left: schema list
    rect(s, Inches(0.8), Inches(2.5), Inches(6.0), Inches(4.05), fill=WHITE, line=LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.05)
    text(s, Inches(1.05), Inches(2.68), Inches(5.4), Inches(0.35), "SQLite schema (12 tables)", size=13.5, bold=True, color=INK)
    schema = [
        ("customers", "26 seeded companies — name, industry, employees, city, seniority"),
        ("deals", "stage, INR amount, competitor, touches, decision-maker, won"),
        ("notes", "rep notes + full transcripts, linked to deal"),
        ("activities · events", "follow-up tasks, calendar meetings"),
        ("predictions · prep_briefs", "scored snapshots, cached call prep"),
        ("coach_sessions · coach_messages", "voice/text conversation state + transcript"),
        ("plans · enrichments", "pending CRM writes; Apollo or mock profile"),
    ]
    for i, (t, d) in enumerate(schema):
        yy = Inches(3.15) + i * Inches(0.47)
        text(s, Inches(1.05), yy, Inches(2.35), Inches(0.3), t, size=10.5, bold=True, color=ACCENT)
        text(s, Inches(3.35), yy, Inches(3.3), Inches(0.3), d, size=9.5, color=MUTED)
    # right: screenshot pipeline + note
    image(s, "/tmp/deck-shots/pipeline-desktop.png", Inches(7.05), Inches(2.5), w=Inches(5.5))
    text(s, Inches(7.05), Inches(5.95), Inches(5.5), Inches(0.8),
         "Pipeline ranks all 14 live deals by model win probability; each deal opens to Activity / Notes / History, win-chance bar, Re-score, Prep call and Log a note.",
         size=10.5, color=MUTED, spacing=1.2)
    footer(s, "GroundVoice · Hackathon 2026", pno)
    pno += 1

    # ---------- 11. DATA + MODEL ----------
    s = blank(prs)
    rect(s, 0, 0, W, H, fill=WHITE)
    header(s, "Scoring with a model, not a hunch.", kicker_label="Predictability", num="10",
           sub="A gradient-boosted decision tree trained on 300 simulated historical deals — explainable to the rep.")
    # features list
    feats = ["employees", "industry", "seniority", "amount (INR)", "stage", "competitor", "touches", "reply latency", "decision maker", "lead source"]
    rect(s, Inches(0.8), Inches(2.5), Inches(5.6), Inches(2.55), fill=BG, line=LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.06)
    text(s, Inches(1.05), Inches(2.66), Inches(5), Inches(0.3), "10 input features", size=13, bold=True, color=INK)
    for i, f in enumerate(feats):
        cx = Inches(1.05) + (i % 2) * Inches(2.6)
        yy = Inches(3.1) + (i // 2) * Inches(0.36)
        text(s, cx, yy, Inches(2.4), Inches(0.3), f"•  {f}", size=11, color=INK)
    # model stats
    stats = [("120", "trees · depth 3"), ("75%", "accuracy on 300 deals"), ("0.81", "ROC-AUC"), ("A / B / C", "≥65% / 35–64% / <35%")]
    for i, (big, cap) in enumerate(stats):
        x = Inches(6.7) + (i % 2) * Inches(3.0)
        yy = Inches(2.5) + (i // 2) * Inches(1.32)
        rect(s, x, yy, Inches(2.85), Inches(1.2), fill=BG, line=LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
        text(s, x + Inches(0.22), yy + Inches(0.12), Inches(2.5), Inches(0.5), big, size=21, bold=True, color=ACCENT)
        text(s, x + Inches(0.22), yy + Inches(0.66), Inches(2.5), Inches(0.4), cap, size=10, color=MUTED)
    # explainability strip
    rect(s, Inches(0.8), Inches(5.25), Inches(11.73), Inches(1.3), fill=ACCENT_SOFT, line=LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.06)
    text(s, Inches(1.05), Inches(5.42), Inches(2.5), Inches(0.3), "Explainable per deal", size=12.5, bold=True, color=INK)
    text(s, Inches(3.4), Inches(5.4), Inches(8.9), Inches(0.9),
         "Every score returns its top 3 drivers with impact (e.g. “Active competitor in deal −13%”, “Advanced stage (negotiation) +6%”) and the 3 most similar won deals — so the rep sees why, not just a number. Heuristic fallback if the model file is missing.",
         size=11, color=MUTED, spacing=1.2)
    footer(s, "GroundVoice · Hackathon 2026", pno)
    pno += 1

    # ---------- 12. LLM LAYER ----------
    s = blank(prs)
    rect(s, 0, 0, W, H, fill=BG)
    header(s, "The AI layer: typed outputs, provider-agnostic, with a no-key fallback.", kicker_label="LLM", num="11",
           sub="Every model call is a validated JSON object — never free text parsed by regex.")
    # chain
    chain = [
        ("DeepSeek chat", "OpenAI-compatible /chat/completions · FALLBACK_BASE_URL defaults to api.deepseek.com · max_tokens 400", ACCENT),
        ("Gemini", "optional · google-genai is NOT used anymore (removed)", RGBColor(0x8A, 0x97, 0x90)),
        ("Local rules", "deterministic extractor + reply templates when no key is set — tests run entirely offline", RGBColor(0x0E, 0x7A, 0x8C)),
    ]
    for i, (t, d, col) in enumerate(chain):
        x = Inches(0.8) + i * Inches(4.0)
        rect(s, x, Inches(2.55), Inches(3.75), Inches(1.5), fill=WHITE, line=LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
        rect(s, x + Inches(0.22), Inches(2.72), Inches(0.5), Inches(0.5), fill=col, shape=MSO_SHAPE.OVAL)
        text(s, x + Inches(0.22), Inches(2.82), Inches(0.5), Inches(0.3), str(i + 1), size=12, bold=True, color=WHITE, align=PP_ALIGN.CENTER)
        text(s, x + Inches(0.85), Inches(2.75), Inches(2.8), Inches(0.35), t, size=13, bold=True, color=INK)
        text(s, x + Inches(0.22), Inches(3.32), Inches(3.35), Inches(0.65), d, size=10, color=MUTED, spacing=1.15)
        if i < 2:
            arrow(s, x + Inches(3.78), Inches(3.15), Inches(0.2), Inches(0.28), color=RGBColor(0xB9, 0xC2, 0xBC))
    # structured outputs list
    rect(s, Inches(0.8), Inches(4.35), Inches(5.7), Inches(2.2), fill=WHITE, line=LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.06)
    text(s, Inches(1.05), Inches(4.52), Inches(5), Inches(0.3), "Structured schemas (pydantic)", size=13, bold=True, color=INK)
    for i, (m, d) in enumerate([("LLMPlanExtraction", "customer, deal, note, tasks, meeting, signals"),
                                 ("CoachTurn", "slot_updates, reply, next_question, talking_points"),
                                 ("PrepBrief", "questions, offer, objection, opening, checklist")]):
        text(s, Inches(1.05), Inches(4.95) + i * Inches(0.5), Inches(2.3), Inches(0.3), m, size=10.5, bold=True, color=ACCENT)
        text(s, Inches(3.35), Inches(4.95) + i * Inches(0.5), Inches(3.0), Inches(0.4), d, size=9.5, color=MUTED)
    rect(s, Inches(6.75), Inches(4.35), Inches(5.78), Inches(2.2), fill=WHITE, line=LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.06)
    text(s, Inches(7.0), Inches(4.52), Inches(5), Inches(0.3), "What we removed / fixed", size=13, bold=True, color=INK)
    bullets(s, Inches(7.0), Inches(4.95), Inches(5.3), Inches(1.5), [
        "Gemini dependency gone — one provider path, one fallback.",
        "Replies capped at 30 words / 220 chars for speech.",
        "Slot extraction runs deterministically before the LLM.",
        "Prompt forbids invented customer facts.",
    ], size=10, gap=4)
    footer(s, "GroundVoice · Hackathon 2026", pno)
    pno += 1

    # ---------- 13. API SURFACE ----------
    s = blank(prs)
    rect(s, 0, 0, W, H, fill=WHITE)
    header(s, "API surface: 22 endpoints + one WebSocket.", kicker_label="Interfaces", num="12",
           sub="REST for everything, one socket for streaming audio. All JSON, all typed.")
    api = [
        ["Method", "Path", "What it does"],
        ["WS", "/ws/stt", "Bidirectional PCM16 audio ↔ Sarvam realtime STT events (ready · speech_start · partial · final)"],
        ["GET", "/api/health", "active engines: llm, stt, live_stt, tts, enrich + model loaded"],
        ["POST", "/api/coach/start", "open a session for a customer: deal, slots, conversion, proof, best time"],
        ["POST", "/api/coach/{id}/reply", "one rep message → slot updates, re-score, crisp coach reply"],
        ["POST", "/api/coach/{id}/voice", "uploaded audio turn (fallback): transcribe → reply → optional TTS"],
        ["POST", "/api/coach/{id}/schedule · /save-note", "book a meeting into events; persist private notes"],
        ["GET", "/api/tts/stream?text=", "streamed MP3 for a sentence (Sarvam Bulbul)"],
        ["GET", "/api/deals · /api/deals/{id}", "pipeline list and full deal detail with prediction + notes"],
        ["POST", "/api/plans/{id}/confirm", "transactional CRM write: deal + note + task + meeting"],
    ]
    table(s, Inches(0.8), Inches(2.45), Inches(11.73), Inches(4.1), api, col_widths=[0.8, 3.9, 7.9], size=9.8)
    footer(s, "GroundVoice · Hackathon 2026", pno)
    pno += 1

    # ---------- 14. UX ----------
    s = blank(prs)
    rect(s, 0, 0, W, H, fill=BG)
    header(s, "One screen for the call, three tabs for everything else.", kicker_label="Interface", num="13",
           sub="Mobile-first (390×844) and desktop (1280×800). No framework, no CDN, one CSS token file.")
    image(s, "/tmp/deck-shots/coach-session.png", Inches(0.8), Inches(2.45), h=Inches(4.2))
    image(s, "/tmp/deck-shots/call-screen.png", Inches(3.2), Inches(2.45), h=Inches(4.2))
    image(s, "/tmp/deck-shots/pipeline-detail.png", Inches(5.9), Inches(2.45), w=Inches(6.6))
    text(s, Inches(0.8), Inches(6.75), Inches(11.7), Inches(0.4),
         "Light theme, emerald accent, 44px touch targets, accessible focus rings, reduced-motion guards, bottom-sheet notes during the call.",
         size=10, color=MUTED)
    footer(s, "GroundVoice · Hackathon 2026", pno)
    pno += 1

    # ---------- 15. DEPLOYMENT ----------
    s = blank(prs)
    rect(s, 0, 0, W, H, fill=DARK)
    header(s, "Live now: one container, HTTPS, no build step.", kicker_label="Deployment", num="14",
           sub="https://voice.147.224.212.127.nip.io", on_dark=True)
    # deploy diagram
    y = Inches(2.6)
    cols = [
        ("Docker image", "python:3.12-slim\npip install -r requirements.txt\nffmpeg for >30 s clips\nmake_data → train → seed", RGBColor(0x1B, 0x2B, 0x24), WHITE),
        ("Oracle Cloud VPS", "ARM · 2 vCPU · 12 GB\ncontainer :3012\nSQLite volume data/\n.env injected, chmod 600", RGBColor(0x1B, 0x2B, 0x24), WHITE),
        ("Caddy", "reverse proxy\nvoice.147.224.212.127.nip.io\n→ 127.0.0.1:3012\nauto HTTPS", RGBColor(0x1B, 0x2B, 0x24), WHITE),
        ("Clients", "Chrome desktop\nmobile Safari / Chrome\none origin, one origin,\nno CORS", RGBColor(0x0F, 0x3D, 0x2E), WHITE),
    ]
    for i, (t, d, bg, fg) in enumerate(cols):
        x = Inches(0.8) + i * Inches(3.05)
        rect(s, x, y, Inches(2.8), Inches(2.35), fill=bg, line=RGBColor(0x24, 0x3A, 0x30), shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
        text(s, x + Inches(0.25), y + Inches(0.2), Inches(2.3), Inches(0.35), f"0{i+1}", size=11, bold=True, color=RGBColor(0x7E, 0xE0, 0xB4))
        text(s, x + Inches(0.25), y + Inches(0.52), Inches(2.35), Inches(0.35), t, size=13.5, bold=True, color=fg)
        text(s, x + Inches(0.25), y + Inches(0.95), Inches(2.35), Inches(1.2), d, size=10, color=RGBColor(0xC8, 0xD6, 0xCE), spacing=1.2)
        if i < 3:
            arrow(s, x + Inches(2.83), y + Inches(1.0), Inches(0.18), Inches(0.28), color=RGBColor(0x2A, 0x6B, 0x52))
    # env config chips
    text(s, Inches(0.8), Inches(5.35), Inches(6), Inches(0.3), "Environment variables (secrets server-side only)", size=12, bold=True, color=WHITE)
    envs = ["SARVAM_API_KEY", "LIVE_STT_MODEL", "TURN_MERGE_MS", "FALLBACK_API_KEY", "FALLBACK_BASE_URL", "FALLBACK_MODEL", "TTS_MODEL", "TTS_SPEAKER", "APOLLO_API_KEY"]
    x = Inches(0.8)
    for e in envs:
        _, ww = pill(s, x, Inches(5.78), e, fill=RGBColor(0x1B, 0x2B, 0x24), fg=RGBColor(0x7E, 0xE0, 0xB4), size=9.5)
        x += ww + Inches(0.1)
        if x > Inches(11.6):
            x = Inches(0.8)
            break
    text(s, Inches(0.8), Inches(6.45), Inches(11.7), Inches(0.4),
         "Restart on deploy: docker compose up -d --build · health check /api/health reports each engine.",
         size=10, color=RGBColor(0x8A, 0x97, 0x90))
    footer(s, "GroundVoice · Hackathon 2026", pno, on_dark=True)
    pno += 1

    # ---------- 16. WHAT'S NEXT ----------
    s = blank(prs)
    rect(s, 0, 0, W, H, fill=WHITE)
    header(s, "What is left before this ships to a sales team.", kicker_label="Roadmap", num="15",
           sub="The core loop works end-to-end today. These are the production items.")
    items = [
        ("Login + custom domain", "Currently open on the nip.io host; add an auth gate (email OTP or password) and a subdomain such as voice.craftmode.co.", "next"),
        ("Auth per rep", "Rep identity is a name in the header — move to real accounts so notes and pipeline are per-user.", "next"),
        ("Phone channel", "Sarvam Voice Agents (telephony) can put the same conversation on a real phone number for reps without the app.", "later"),
        ("CRUD + sync", "Read-only pipeline today; add deal editing and push/pull to Odoo or another CRM.", "later"),
        ("Evals on real calls", "Replace simulated 300-deal history with won/lost export; add transcript regression tests.", "later"),
    ]
    for i, (t, d, tag) in enumerate(items):
        yy = Inches(2.55) + i * Inches(0.88)
        rect(s, Inches(0.8), yy, Inches(11.73), Inches(0.76), fill=BG if i % 2 == 0 else WHITE, line=LINE,
             shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
        pill(s, Inches(1.05), yy + Inches(0.2), tag.upper(), fill=ACCENT if tag == "next" else AMBER_SOFT,
             fg=WHITE if tag == "next" else AMBER, size=8.5)
        text(s, Inches(2.15), yy + Inches(0.14), Inches(3.2), Inches(0.4), t, size=12.5, bold=True, color=INK)
        text(s, Inches(5.5), yy + Inches(0.14), Inches(6.9), Inches(0.5), d, size=10.5, color=MUTED, spacing=1.12)
    footer(s, "GroundVoice · Hackathon 2026", pno)
    pno += 1

    # ---------- 17. CLOSING ----------
    s = blank(prs)
    rect(s, 0, 0, W, H, fill=DARK)
    rect(s, W - Inches(4.6), -Inches(1.4), Inches(6.4), Inches(6.4), fill=RGBColor(0x0F, 0x3D, 0x2E), shape=MSO_SHAPE.OVAL)
    text(s, Inches(0.9), Inches(2.2), Inches(8.4), Inches(1.6),
         "Talk for a minute.\nThe CRM writes itself.", size=44, color=WHITE, bold=True, spacing=1.05)
    text(s, Inches(0.9), Inches(4.35), Inches(8.2), Inches(1.0),
         "GroundVoice · a voice-first sales copilot for Mera.work.",
         size=17, color=RGBColor(0xC8, 0xD6, 0xCE))
    text(s, Inches(0.9), Inches(5.75), Inches(8.2), Inches(0.9),
         "Live: https://voice.147.224.212.127.nip.io\nRepo: ~/voice-crm  ·  branch feat/natural-turn  ·  45 tests",
         size=12, color=RGBColor(0x8A, 0x97, 0x90), spacing=1.4)
    footer(s, "GroundVoice · Hackathon 2026", pno, on_dark=True)

    prs.save(str(OUT))
    print(f"saved {OUT} ({len(prs.slides)} slides)")


if __name__ == "__main__":
    build()
