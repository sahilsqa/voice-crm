#!/usr/bin/env python3
"""Generate GroundVoice Product, Sales Value & Technical Architecture Deck (16:9 .pptx)."""

from __future__ import annotations

from pathlib import Path

from pptx import Presentation
from pptx.dml.color import RGBColor
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.text import MSO_ANCHOR, PP_ALIGN
from pptx.util import Emu, Inches, Pt

HERE = Path(__file__).resolve().parent
OUT_PPTX = HERE / "GroundVoice-Product-and-Technical-Deck.pptx"

# Brand palette matching the live GroundVoice UI
INK = RGBColor(0x10, 0x16, 0x13)
MUTED = RGBColor(0x5E, 0x6A, 0x63)
LINE = RGBColor(0xDF, 0xE5, 0xDF)
SOFT = RGBColor(0xEE, 0xF2, 0xEE)
BG = RGBColor(0xF6, 0xF7, 0xF5)
WHITE = RGBColor(0xFF, 0xFF, 0xFF)
DARK = RGBColor(0x0B, 0x14, 0x11)
DARK_CARD = RGBColor(0x14, 0x22, 0x1D)
DARK_LINE = RGBColor(0x23, 0x38, 0x30)
DARK_MUTED = RGBColor(0x9C, 0xB0, 0xA6)

ACCENT = RGBColor(0x0E, 0x9F, 0x6E)
ACCENT_BRIGHT = RGBColor(0x34, 0xD3, 0x99)
ACCENT_SOFT = RGBColor(0xE4, 0xF5, 0xEC)
AMBER = RGBColor(0xB4, 0x53, 0x09)
AMBER_SOFT = RGBColor(0xFE, 0xF3, 0xE2)
RED = RGBColor(0xB9, 0x1C, 0x1C)
RED_SOFT = RGBColor(0xFD, 0xEC, 0xEC)
BLUE = RGBColor(0x1D, 0x4E, 0xD8)
BLUE_SOFT = RGBColor(0xEB, 0xF2, 0xFE)

FONT = "DejaVu Sans"
W, H = Inches(13.333), Inches(7.5)
LIVE_URL = "https://groundvoice-420588449205.asia-southeast1.run.app"
VPS_URL = "https://voice.147.224.212.127.nip.io"


def blank_slide(prs: Presentation, bg_color: RGBColor = BG):
    slide = prs.slides.add_slide(prs.slide_layouts[6])
    bg = slide.background
    fill = bg.fill
    fill.solid()
    fill.fore_color.rgb = bg_color
    return slide


def add_rect(
    slide,
    x,
    y,
    w,
    h,
    fill=None,
    line=None,
    line_w=1.0,
    shape=MSO_SHAPE.RECTANGLE,
    radius=None,
):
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


def add_text(
    slide,
    x,
    y,
    w,
    h,
    runs,
    size=13,
    color=INK,
    bold=False,
    align=PP_ALIGN.LEFT,
    anchor=MSO_ANCHOR.TOP,
    spacing=1.18,
    space_after=4,
    font=FONT,
):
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
        r.text = str(content)
        f = r.font
        f.name = opts.get("font", font)
        f.size = Pt(opts.get("size", size))
        f.bold = opts.get("bold", bold)
        f.italic = opts.get("italic", False)
        f.color.rgb = opts.get("color", color)
    return tb


def add_pill(slide, x, y, label, fill=ACCENT_SOFT, fg=ACCENT, size=9.5, h_in=0.28, min_w_in=0.6):
    est_w = max(min_w_in, 0.38 + len(label) * (0.095 * size / 9.5))
    shp = add_rect(
        slide,
        x,
        y,
        Inches(est_w),
        Inches(h_in),
        fill=fill,
        shape=MSO_SHAPE.ROUNDED_RECTANGLE,
        radius=0.5,
    )
    tf = shp.text_frame
    tf.word_wrap = False
    tf.margin_left = tf.margin_right = Emu(0)
    tf.margin_top = tf.margin_bottom = Emu(0)
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = label
    r.font.name = FONT
    r.font.size = Pt(size)
    r.font.bold = True
    r.font.color.rgb = fg
    return shp, Inches(est_w)


def add_bullets(slide, x, y, w, h, items, size=11.5, color=INK, dot_color=ACCENT, gap=6):
    tb = slide.shapes.add_textbox(Emu(int(x)), Emu(int(y)), Emu(int(w)), Emu(int(h)))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.margin_left = tf.margin_right = Emu(0)
    tf.margin_top = tf.margin_bottom = Emu(0)
    for i, item in enumerate(items):
        p = tf.paragraphs[0] if i == 0 else tf.add_paragraph()
        p.line_spacing = 1.18
        p.space_after = Pt(gap)
        r1 = p.add_run()
        r1.text = "•  "
        r1.font.name = FONT
        r1.font.size = Pt(size)
        r1.font.bold = True
        r1.font.color.rgb = dot_color

        if isinstance(item, tuple) and len(item) == 2:
            lead, rest = item
            r2 = p.add_run()
            r2.text = lead + " "
            r2.font.name = FONT
            r2.font.size = Pt(size)
            r2.font.bold = True
            r2.font.color.rgb = color

            r3 = p.add_run()
            r3.text = rest
            r3.font.name = FONT
            r3.font.size = Pt(size)
            r3.font.color.rgb = MUTED if color == INK else DARK_MUTED
        else:
            r2 = p.add_run()
            r2.text = str(item)
            r2.font.name = FONT
            r2.font.size = Pt(size)
            r2.font.color.rgb = color
    return tb


def add_header(slide, section_num, section_label, title, subtitle=None, on_dark=False):
    top_y = Inches(0.42)
    pill_fill = ACCENT if on_dark else INK
    add_pill(slide, Inches(0.65), top_y, section_num, fill=pill_fill, fg=WHITE, size=9.5, h_in=0.26, min_w_in=0.48)
    add_text(
        slide,
        Inches(1.26),
        top_y + Inches(0.03),
        Inches(8.5),
        Inches(0.25),
        section_label.upper(),
        size=9.5,
        color=DARK_MUTED if on_dark else MUTED,
        bold=True,
    )
    add_text(
        slide,
        Inches(0.65),
        Inches(0.80),
        Inches(12.05),
        Inches(0.54),
        title,
        size=22.5,
        color=WHITE if on_dark else INK,
        bold=True,
        spacing=1.05,
    )
    if subtitle:
        add_text(
            slide,
            Inches(0.65),
            Inches(1.36),
            Inches(11.9),
            Inches(0.46),
            subtitle,
            size=12,
            color=DARK_MUTED if on_dark else MUTED,
            spacing=1.15,
        )


def add_footer(slide, page_no, total_pages=12, on_dark=False):
    col = DARK_MUTED if on_dark else MUTED
    line_col = DARK_LINE if on_dark else LINE
    add_rect(slide, Inches(0.65), H - Inches(0.58), W - Inches(1.30), Inches(0.012), fill=line_col)
    add_text(
        slide,
        Inches(0.65),
        H - Inches(0.46),
        Inches(8.0),
        Inches(0.25),
        "GroundVoice  ·  Voice-First CRM Copilot for Mera.work",
        size=8.5,
        color=col,
    )
    add_text(
        slide,
        W - Inches(1.65),
        H - Inches(0.46),
        Inches(1.0),
        Inches(0.25),
        f"{page_no:02d} / {total_pages:02d}",
        size=8.5,
        color=col,
        bold=True,
        align=PP_ALIGN.RIGHT,
    )


def add_card(
    slide,
    x,
    y,
    w,
    h,
    fill=WHITE,
    line=LINE,
    accent_bar=None,
    radius=0.05,
):
    shp = add_rect(slide, x, y, w, h, fill=fill, line=line, line_w=1.0, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=radius)
    if accent_bar is not None:
        add_rect(slide, x + Inches(0.18), y + Inches(0.02), w - Inches(0.36), Inches(0.055), fill=accent_bar)
    return shp


def add_table(slide, x, y, w, h, rows, col_widths=None, header_fill=INK, size=9.8, header_size=9.8):
    nrows, ncols = len(rows), len(rows[0])
    gt = slide.shapes.add_table(nrows, ncols, Emu(int(x)), Emu(int(y)), Emu(int(w)), Emu(int(h)))
    tbl = gt.table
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
            cell.margin_left = Inches(0.10)
            cell.margin_right = Inches(0.08)
            cell.margin_top = Inches(0.04)
            cell.margin_bottom = Inches(0.04)
            cell.vertical_anchor = MSO_ANCHOR.MIDDLE
            tf = cell.text_frame
            tf.word_wrap = True
            p = tf.paragraphs[0]
            p.line_spacing = 1.12
            r = p.add_run()
            r.text = str(val)
            r.font.name = FONT
            r.font.size = Pt(header_size if ri == 0 else size)
            r.font.bold = ri == 0 or ci == 0
            r.font.color.rgb = WHITE if ri == 0 else INK
            cell.fill.solid()
            if ri == 0:
                cell.fill.fore_color.rgb = header_fill
            elif ri % 2 == 1:
                cell.fill.fore_color.rgb = WHITE
            else:
                cell.fill.fore_color.rgb = SOFT
    return gt


def add_flow_box(
    slide,
    x,
    y,
    w,
    h,
    title,
    sub,
    fill=WHITE,
    line=LINE,
    title_color=INK,
    sub_color=MUTED,
    title_size=11.5,
    sub_size=9.5,
):
    add_rect(slide, x, y, w, h, fill=fill, line=line, line_w=1.1, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
    add_text(
        slide,
        x + Inches(0.08),
        y + Inches(0.10),
        w - Inches(0.16),
        Inches(0.32),
        title,
        size=title_size,
        color=title_color,
        bold=True,
        align=PP_ALIGN.CENTER,
    )
    add_text(
        slide,
        x + Inches(0.08),
        y + Inches(0.42),
        w - Inches(0.16),
        h - Inches(0.50),
        sub,
        size=sub_size,
        color=sub_color,
        align=PP_ALIGN.CENTER,
        spacing=1.15,
    )


def add_arrow_right(slide, x, y, w=Inches(0.28), h=Inches(0.20), color=ACCENT):
    add_rect(slide, x, y, w, h, fill=color, shape=MSO_SHAPE.RIGHT_ARROW)


# ==============================================================================
# SLIDES
# ==============================================================================

def slide_01_cover(prs: Presentation):
    s = blank_slide(prs, DARK)
    # Left emerald accent strip
    add_rect(s, Inches(0.0), Inches(0.0), Inches(0.18), H, fill=ACCENT)
    # Subtle top-right decorative orb rings (clean geometric motif)
    add_rect(s, Inches(9.5), Inches(-1.2), Inches(5.0), Inches(5.0), fill=DARK_CARD, line=DARK_LINE, shape=MSO_SHAPE.OVAL)
    add_rect(s, Inches(10.3), Inches(-0.4), Inches(3.4), Inches(3.4), fill=DARK, line=ACCENT, line_w=1.2, shape=MSO_SHAPE.OVAL)

    add_pill(s, Inches(0.85), Inches(0.85), "PRODUCT & TECHNICAL OVERVIEW", fill=DARK_CARD, fg=ACCENT_BRIGHT, size=10, h_in=0.32)

    add_text(
        s,
        Inches(0.85),
        Inches(1.45),
        Inches(8.8),
        Inches(1.2),
        "GroundVoice",
        size=52,
        color=WHITE,
        bold=True,
        spacing=1.0,
    )
    add_text(
        s,
        Inches(0.85),
        Inches(2.55),
        Inches(9.0),
        Inches(0.95),
        "Voice-First Sales Copilot & Live CRM Sync\nBuilt for B2B field reps selling Mera.work",
        size=21,
        color=ACCENT_BRIGHT,
        bold=False,
        spacing=1.25,
    )
    add_text(
        s,
        Inches(0.85),
        Inches(3.72),
        Inches(8.6),
        Inches(0.85),
        "Talk for 30 seconds after any customer meeting — GroundVoice matches the account, extracts deal stage, INR value, tasks & meetings, scores conversion likelihood with ML, coaches before the next call, and syncs live to CRM on one tap.",
        size=13,
        color=DARK_MUTED,
        spacing=1.3,
    )

    # 3 bottom stat cards
    stats = [
        ("30 sec", "Voice-to-CRM Log", "Replaces ~4 min of manual form entry per meeting"),
        ("0.81 AUC", "ML Win Scoring", "scikit-learn GBDT with top-3 drivers & peer proof"),
        ("< 500 ms", "Real-Time Voice", "Noise-gated Saaras v4 WS STT + Bulbul v4 Flash TTS"),
    ]
    for i, (num, lbl, desc) in enumerate(stats):
        cx = Inches(0.85 + i * 3.92)
        cy = Inches(4.95)
        cw = Inches(3.68)
        ch = Inches(1.55)
        add_card(s, cx, cy, cw, ch, fill=DARK_CARD, line=DARK_LINE)
        add_text(s, cx + Inches(0.24), cy + Inches(0.20), cw - Inches(0.48), Inches(0.45), num, size=24, color=ACCENT_BRIGHT, bold=True)
        add_text(s, cx + Inches(0.24), cy + Inches(0.68), cw - Inches(0.48), Inches(0.28), lbl, size=12.5, color=WHITE, bold=True)
        add_text(s, cx + Inches(0.24), cy + Inches(0.98), cw - Inches(0.48), Inches(0.45), desc, size=10, color=DARK_MUTED, spacing=1.15)

    add_text(
        s,
        Inches(0.85),
        Inches(6.82),
        Inches(11.8),
        Inches(0.32),
        f"Live:  {LIVE_URL}   ·   {VPS_URL}   ·   FastAPI · SQLite WAL · scikit-learn · Sarvam AI",
        size=9.2,
        color=DARK_MUTED,
    )


def slide_02_problem(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "01",
        "The Field Sales Challenge",
        "CRMs are built for forms, not for reps on the road",
        "B2B reps selling Mera.work (employee attendance, timesheets & productivity) lose hours to admin work and walk into calls under-prepared.",
    )

    # Left: Pain points card
    add_card(s, Inches(0.65), Inches(2.05), Inches(6.05), Inches(4.65), fill=WHITE, line=LINE, accent_bar=RED)
    add_pill(s, Inches(0.92), Inches(2.28), "TODAY'S REALITY", fill=RED_SOFT, fg=RED, size=9.5)
    add_text(s, Inches(0.92), Inches(2.68), Inches(5.5), Inches(0.4), "Why CRM adoption breaks in ground sales", size=16, bold=True)
    add_bullets(
        s,
        Inches(0.92),
        Inches(3.18),
        Inches(5.5),
        Inches(3.3),
        [
            ("4+ min of typing per meeting:", "Reps juggle 5–8 customer visits a day and skip logging notes on small phone keyboards."),
            ("Stale pipeline & lost deals:", "Deal stage, INR budget, competitor mentions, and follow-up dates live only in rep memory or WhatsApp."),
            ("Discovery blind spots:", "Reps forget to qualify decision-makers, budget, or rollout timelines before sending proposals."),
            ("No real-time sales guidance:", "Managers review deals days too late; reps lack industry proof points right before stepping into a meeting."),
        ],
        size=11.5,
        dot_color=RED,
        gap=10,
    )

    # Right: GroundVoice shift card
    add_card(s, Inches(6.95), Inches(2.05), Inches(5.73), Inches(4.65), fill=WHITE, line=LINE, accent_bar=ACCENT)
    add_pill(s, Inches(7.22), Inches(2.28), "WITH GROUNDVOICE", fill=ACCENT_SOFT, fg=ACCENT, size=9.5)
    add_text(s, Inches(7.22), Inches(2.68), Inches(5.2), Inches(0.4), "Talk, confirm, and move to the next deal", size=16, bold=True)
    add_bullets(
        s,
        Inches(7.22),
        Inches(3.18),
        Inches(5.2),
        Inches(2.1),
        [
            ("Zero manual forms:", "Just talk to the voice agent about an existing or new client — it extracts every CRM field automatically."),
            ("Safe human-in-the-loop:", "Nothing mutates CRM until the rep reviews the structured card and taps Confirm & write."),
            ("Hands-free pre-call Coach:", "Identifies exact discovery gaps, cites Mera.work peers in the same industry, and scores live win odds."),
        ],
        size=11.5,
        dot_color=ACCENT,
        gap=9,
    )

    # Metric callout row inside right card
    mini = [
        ("~85%", "Less CRM typing"),
        ("11 Slots", "Auto-tracked facts"),
        ("0 Forms", "Voice-first UX"),
    ]
    for i, (m_val, m_lbl) in enumerate(mini):
        mx = Inches(7.22 + i * 1.78)
        my = Inches(5.52)
        add_rect(s, mx, my, Inches(1.64), Inches(0.92), fill=SOFT, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.12)
        add_text(s, mx + Inches(0.10), my + Inches(0.12), Inches(1.44), Inches(0.38), m_val, size=18, color=ACCENT, bold=True, align=PP_ALIGN.CENTER)
        add_text(s, mx + Inches(0.10), my + Inches(0.54), Inches(1.44), Inches(0.30), m_lbl, size=9.5, color=MUTED, align=PP_ALIGN.CENTER)

    add_footer(s, 2)


def slide_03_product_overview(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "02",
        "What GroundVoice Is",
        "Five focused workspaces engineered around voice",
        "A lightweight, mobile-first web app (zero build step, zero external CDNs) connecting voice interactions directly to CRM state.",
    )

    tabs = [
        ("01", "Home", "Numbers & Voice Hub", ACCENT, ACCENT_SOFT, [
            "4 KPI numbers: Meetings, Due, Pipeline, CRM Synced",
            "One-tap Start Voice Log for existing or new clients",
            "Single-line Meetings (All/Due/Upcoming) & Alerts",
        ]),
        ("02", "Coach", "Hands-Free Call Prep", BLUE, BLUE_SOFT, [
            "Live voice call UI (132px emerald orb + waveform)",
            "Tracks 11 deal slots; dedupes questions & auto-syncs",
            "Same-industry Mera.work proof + IST call windows",
        ]),
        ("03", "Log", "30s Voice-to-CRM", ACCENT, ACCENT_SOFT, [
            "Sarvam Saaras v4 / Whisper / Web Speech capture",
            "Fuzzy account matching & disambiguation picker",
            "Drafts stage, INR, tasks & meetings before confirm",
        ]),
        ("04", "Pipeline", "ML-Ranked Deals", AMBER, AMBER_SOFT, [
            "Deals sorted by GBDT conversion probability",
            "Hot / Warm / Cold segmentation + top-3 drivers",
            "One-tap Re-score, Prep Call, or Log Note",
        ]),
        ("05", "MeraCRM", "Live Sample CRM", INK, SOFT, [
            "Voice Captures audit: raw transcript → CRM fields",
            "Searchable Contacts, Deals, Meetings & Tasks",
            "Interactive task checkboxes synced with Home",
        ]),
    ]

    card_w = Inches(2.28)
    gap = Inches(0.16)
    start_x = Inches(0.65)
    y = Inches(2.05)
    card_h = Inches(4.65)

    for i, (num, name, sub, col, soft_col, pts) in enumerate(tabs):
        cx = start_x + i * (card_w + gap)
        add_card(s, cx, y, card_w, card_h, fill=WHITE, line=LINE, accent_bar=col)
        add_pill(s, cx + Inches(0.18), y + Inches(0.24), f"TAB {num}", fill=soft_col, fg=col, size=8.5, h_in=0.24, min_w_in=0.62)
        add_text(s, cx + Inches(0.18), y + Inches(0.58), card_w - Inches(0.36), Inches(0.35), name, size=17, bold=True)
        add_text(s, cx + Inches(0.18), y + Inches(0.94), card_w - Inches(0.36), Inches(0.28), sub, size=10.5, color=col, bold=True)
        add_rect(s, cx + Inches(0.18), y + Inches(1.30), card_w - Inches(0.36), Inches(0.015), fill=LINE)
        add_bullets(s, cx + Inches(0.18), y + Inches(1.48), card_w - Inches(0.36), Inches(2.95), pts, size=10.2, dot_color=col, gap=10)

    add_footer(s, 3)


def slide_04_salesperson_workflow(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "03",
        "How It Helps Salespersons",
        "Daily workflow: before, during, and after every meeting",
        "Sales reps spend time selling instead of updating spreadsheets — while leadership gets clean, structured CRM data in real time.",
    )

    steps = [
        ("09:00 AM", "1. Glance at Home", "Numbers & Alerts", ACCENT,
         "See weekly meeting count, overdue tasks, and unlogged calls in 5 seconds. Zero form clutter — tap Prep or Log straight from any row."),
        ("10:30 AM", "2. Pre-Call Voice Coach", "90-Second Prep", BLUE,
         "Talk hands-free in the car. Coach checks CRM history, asks the #1 missing gap (e.g. decision-maker), cites a won manufacturing peer, and recommends an IST slot."),
        ("11:15 AM", "3. Post-Meeting Voice Log", "30-Second Debrief", AMBER,
         "Speak naturally: 'Met Rakesh at Acme Traders, wants ₹15,000 annual plan by Thursday, Competitor X involved.' AI structures stage, INR, note, task & next call."),
        ("11:16 AM", "4. Confirm & Live Sync", "Instant MeraCRM Update", ACCENT,
         "Tap Confirm & write. Atomic transaction updates contacts, deals, notes, tasks & events, re-scores ML win odds, and updates Home KPIs immediately."),
    ]

    bw = Inches(2.75)
    bh = Inches(3.25)
    y = Inches(2.15)
    sx = Inches(0.65)
    for i, (tm, title, tag, col, desc) in enumerate(steps):
        bx = sx + i * Inches(3.10)
        add_card(s, bx, y, bw, bh, fill=WHITE, line=LINE, accent_bar=col)
        add_pill(s, bx + Inches(0.20), y + Inches(0.24), tm, fill=SOFT, fg=INK, size=9, h_in=0.25)
        add_text(s, bx + Inches(0.20), y + Inches(0.62), bw - Inches(0.40), Inches(0.55), title, size=14.5, bold=True, spacing=1.1)
        add_text(s, bx + Inches(0.20), y + Inches(1.20), bw - Inches(0.40), Inches(0.26), tag, size=10.5, color=col, bold=True)
        add_text(s, bx + Inches(0.20), y + Inches(1.56), bw - Inches(0.40), Inches(1.55), desc, size=10.3, color=MUTED, spacing=1.22)
        if i < 3:
            add_arrow_right(s, bx + bw + Inches(0.04), y + Inches(1.48), Inches(0.26), Inches(0.22), color=ACCENT)

    # Bottom value callout strip
    add_card(s, Inches(0.65), Inches(5.68), Inches(12.03), Inches(1.02), fill=DARK, line=DARK_LINE)
    add_pill(s, Inches(0.90), Inches(6.00), "VOICE EXAMPLE", fill=DARK_CARD, fg=ACCENT_BRIGHT, size=9, h_in=0.28)
    add_text(
        s,
        Inches(2.70),
        Inches(5.84),
        Inches(9.75),
        Inches(0.72),
        [
            ("“Met Vikram Rao at Nova Solar Systems — interested in ₹48,000 annual plan, send proposal Friday.”", {"size": 11.2, "color": WHITE, "bold": True}),
            ("→ Auto-creates Prospect (Nova Solar)  ·  Deal (proposal, INR 48,000)  ·  CRM Note  ·  Task (due Fri)  ·  ML Score (Tier A)", {"size": 10.2, "color": ACCENT_BRIGHT}),
        ],
        spacing=1.25,
        space_after=4,
    )

    add_footer(s, 4)


def slide_05_sales_impact(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "04",
        "Business Value & ROI",
        "Concrete impact for field reps and sales leadership",
        "Comparing traditional manual CRM workflows against GroundVoice across speed, data completeness, and conversion discipline.",
    )

    # Before/After comparison table
    rows = [
        ["Sales Activity", "Traditional CRM", "With GroundVoice", "Impact"],
        ["Post-meeting CRM logging", "4–5 min typing on mobile; often skipped", "30 sec voice note + 1-tap Confirm", "~85% time saved / call"],
        ["New prospect onboarding", "10+ manual fields in multiple screens", "Mention name & company while talking", "Zero form friction"],
        ["Pre-call qualification", "Ad-hoc memory; missed budget/DM", "11-slot discovery tracker + question dedupe", "Fewer stalled deals"],
        ["Objection & proof prep", "Digging through PDFs & chat threads", "Auto-matched same-industry Mera.work peers", "Sharper pitches on-site"],
        ["Deal prioritization", "Gut feel or static stage sorting", "Live GBDT probability (Hot/Warm/Cold) + drivers", "Focus on winnable deals"],
        ["CRM auditability", "Sparse one-liners, missing next steps", "Raw transcript + structured fields in MeraCRM", "100% clean CRM hygiene"],
    ]
    add_table(
        s,
        Inches(0.65),
        Inches(2.05),
        Inches(12.03),
        Inches(3.25),
        rows,
        col_widths=[2.2, 3.3, 4.1, 2.4],
        size=10.2,
        header_size=10.2,
    )

    # Bottom 3 pillars
    pillars = [
        ("Rep Adoption First", "Designed for 390px mobile screens & 1280px desktop. No login friction or form fatigue — reps confirm drafts in 1 tap."),
        ("Explainable Coaching", "Every win score explains why (top 3 positive/negative drivers) and updates live (▲ / ▼) as reps uncover facts."),
        ("Manager Visibility", "MeraCRM captures exact spoken context alongside stage changes, INR values, competitors, tasks, and booked meetings."),
    ]
    for i, (pt, pb) in enumerate(pillars):
        px = Inches(0.65 + i * 4.10)
        add_card(s, px, Inches(5.52), Inches(3.83), Inches(1.22), fill=WHITE, line=LINE, accent_bar=ACCENT)
        add_text(s, px + Inches(0.20), Inches(5.68), Inches(3.43), Inches(0.28), pt, size=12.5, bold=True)
        add_text(s, px + Inches(0.20), Inches(5.98), Inches(3.43), Inches(0.68), pb, size=10, color=MUTED, spacing=1.18)

    add_footer(s, 5)


def slide_06_architecture(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "05",
        "Technical Architecture",
        "Layered system design: SPA to FastAPI, Voice AI & ML",
        "Modular Python backend with graceful degradation across every external AI dependency — runs cloud-native or 100% offline.",
    )

    # Layer 1: Client
    add_card(s, Inches(0.65), Inches(2.00), Inches(12.03), Inches(1.05), fill=WHITE, line=LINE)
    add_pill(s, Inches(0.85), Inches(2.14), "CLIENT LAYER", fill=ACCENT_SOFT, fg=ACCENT, size=8.5, h_in=0.24)
    add_text(s, Inches(0.85), Inches(2.44), Inches(2.4), Inches(0.50), "Vanilla HTML/CSS/JS SPA\nstatic/index.html · app.js", size=10.5, bold=True)
    client_boxes = [
        ("5-Tab Responsive UI", "Home · Coach · Log · Pipeline · CRM"),
        ("AudioWorklet Mic", "16 kHz mono Int16 PCM (~160 ms)"),
        ("WebAudio Visualizer", "28-bar AnalyserNode + 132px Orb"),
        ("Fallback Dictation", "MediaRecorder + Web Speech API"),
    ]
    for i, (t, sub) in enumerate(client_boxes):
        add_flow_box(s, Inches(3.40 + i * 2.30), Inches(2.12), Inches(2.16), Inches(0.80), t, sub, fill=SOFT, line=LINE)

    # Layer 2: Backend FastAPI
    add_card(s, Inches(0.65), Inches(3.22), Inches(12.03), Inches(1.22), fill=WHITE, line=LINE)
    add_pill(s, Inches(0.85), Inches(3.36), "API & ORCHESTRATION", fill=BLUE_SOFT, fg=BLUE, size=8.5, h_in=0.24)
    add_text(s, Inches(0.85), Inches(3.66), Inches(2.4), Inches(0.65), "FastAPI + Uvicorn\nPython 3.12+ / 3.13\napp/main.py (REST + WS)", size=10.5, bold=True)
    api_boxes = [
        ("planner.py", "Transcript → Pydantic Plan\nFuzzy match + enrich + ML"),
        ("coach.py", "11-slot coach + auto-sync\nHuman tone + proof + IST"),
        ("live_stt.py & tts.py", "WS /ws/stt NoiseGate relay\nSentence-streamed MP3"),
        ("crm.py & prep.py", "Atomic plan commits\nDashboard + MeraCRM API"),
    ]
    for i, (t, sub) in enumerate(api_boxes):
        add_flow_box(s, Inches(3.40 + i * 2.30), Inches(3.36), Inches(2.16), Inches(0.94), t, sub, fill=BLUE_SOFT, line=LINE, title_color=BLUE)

    # Layer 3: AI & ML Engines
    add_card(s, Inches(0.65), Inches(4.60), Inches(12.03), Inches(1.12), fill=WHITE, line=LINE)
    add_pill(s, Inches(0.85), Inches(4.74), "AI / ML ENGINES", fill=AMBER_SOFT, fg=AMBER, size=8.5, h_in=0.24)
    add_text(s, Inches(0.85), Inches(5.04), Inches(2.4), Inches(0.55), "Provider-Agnostic AI\nWith Deterministic\nOffline Fallbacks", size=10.5, bold=True)
    ai_boxes = [
        ("Sarvam AI Voice", "Saaras v4 STT (en-IN/hi-IN)\nBulbul v4 Flash TTS"),
        ("OpenAI-Compat LLM", "DeepSeek / OpenAI / Groq\n→ Local Rules Fallback"),
        ("scikit-learn GBDT", "app/model.joblib (300 deals)\n0.81 AUC + Top-3 Drivers"),
        ("Apollo Enrichment", "Live Apollo.io + 30d Cache\n→ mock-apollo Profiles"),
    ]
    for i, (t, sub) in enumerate(ai_boxes):
        add_flow_box(s, Inches(3.40 + i * 2.30), Inches(4.72), Inches(2.16), Inches(0.88), t, sub, fill=AMBER_SOFT, line=LINE, title_color=AMBER)

    # Layer 4: Persistence & Infra
    add_card(s, Inches(0.65), Inches(5.88), Inches(12.03), Inches(0.84), fill=DARK, line=DARK_LINE)
    add_pill(s, Inches(0.85), Inches(6.16), "DATA & CLOUD", fill=DARK_CARD, fg=ACCENT_BRIGHT, size=8.5, h_in=0.26)
    add_text(
        s,
        Inches(2.55),
        Inches(6.04),
        Inches(9.9),
        Inches(0.58),
        [
            ("SQLite WAL (11 Tables) + pysqlite3-binary  ·  Docker / Venv  ·  Cloud Run (asia-southeast1)", {"size": 11, "color": WHITE, "bold": True}),
            ("Transactional ACID writes · Idempotent plan receipts · Secret Manager ready · Auto-seeding container startup", {"size": 9.5, "color": DARK_MUTED}),
        ],
        spacing=1.22,
        space_after=3,
    )

    add_footer(s, 6)


def slide_07_voice_pipeline(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "06",
        "Real-Time Voice AI Pipeline",
        "Noise-robust Indian-English voice with 250 ms smart turn flush",
        "Engineered in app/live_stt.py, app/coach.py, app/llm.py & static/app.js so room noise, fillers, and echo never stall or pollute calls.",
    )

    # Top horizontal pipeline diagram
    stages = [
        ("1. Mic Capture", "16 kHz mono Int16 PCM\nAudioWorklet (160 ms)", SOFT, INK, 11.2),
        ("2. NoiseGate + WS", "Adaptive dBFS PCM gate\nSaaras v4 (endpointing=vad)", BLUE_SOFT, BLUE, 10.8),
        ("3. Smart Turn Aggregator", "250 ms fast / 900 ms merge\n2.2 s max hold · new-words defer", AMBER_SOFT, AMBER, 9.7),
        ("4. Echo & Clean Turn", "≥85% TTS echo guard\nclean_transcript + 11 slots", ACCENT_SOFT, ACCENT, 10.5),
        ("5. Stream TTS", "Sentence-split MP3 stream\nBulbul v4 Flash + preload", ACCENT_SOFT, ACCENT, 11.2),
    ]
    for i, (st, ssub, sf, sc, tsz) in enumerate(stages):
        sx = Inches(0.65 + i * 2.46)
        add_flow_box(s, sx, Inches(2.02), Inches(2.18), Inches(1.08), st, ssub, fill=sf, line=LINE, title_color=sc, title_size=tsz, sub_size=9.1)
        if i < 4:
            add_arrow_right(s, sx + Inches(2.21), Inches(2.46), Inches(0.22), Inches(0.18), color=ACCENT)

    # Bottom 2 engineering deep-dive cards
    add_card(s, Inches(0.65), Inches(3.26), Inches(5.98), Inches(3.46), fill=WHITE, line=LINE, accent_bar=ACCENT)
    add_text(s, Inches(0.88), Inches(3.44), Inches(5.52), Inches(0.28), "Smart Turn Aggregator, VAD & Server NoiseGate", size=13.5, bold=True)
    add_bullets(
        s,
        Inches(0.88),
        Inches(3.78),
        Inches(5.52),
        Inches(2.84),
        [
            (
                "Smart Turn Aggregator:",
                "Complete sentences (. ? ! । or ≥6 words, no trailing conjunction) flush in 250 ms (TURN_FAST_FLUSH_MS); continuing clauses use 900 ms (TURN_MERGE_MS), hard-capped at 2.2 s (TURN_MAX_HOLD_MS). vad.speech_start never defers; a partial defers only when carrying new words.",
            ),
            (
                "Noise-Robust VAD (LIVE_STT_*):",
                "Sarvam Saaras v4 (endpointing=vad) tuned to threshold=0.55, min_speech_duration_ms=350, prefix_padding_ms=300, silence_duration_ms=450 (all env-tunable).",
            ),
            (
                "Server NoiseGate (app/live_stt.py):",
                "Per-160 ms PCM chunk RMS in dBFS; adaptive floor (-50 dBFS default, 5% EMA, floor ≥ -70 dBFS) + 8 dB margin + 500 ms hangover; sub-threshold frames become equal-length silence so VAD never starves (NOISE_GATE_ENABLED=0 bypasses).",
            ),
            (
                "Measured Noise Benchmark:",
                "18.9 s speech sample + 7 s pink noise → final emitted 6 s before noise ended (~1 s after speech stopped).",
            ),
        ],
        size=9.2,
        gap=4,
    )

    add_card(s, Inches(6.83), Inches(3.26), Inches(5.85), Inches(3.46), fill=WHITE, line=LINE, accent_bar=BLUE)
    add_text(s, Inches(7.06), Inches(3.44), Inches(5.40), Inches(0.28), "Echo Guard, Filler Strip & Fallback Chain", size=13.5, bold=True)
    add_bullets(
        s,
        Inches(7.06),
        Inches(3.78),
        Inches(5.40),
        Inches(1.22),
        [
            (
                "Echo Guard & Filler Strip:",
                "Ignores rep turns echoing the coach's TTS question (≥85% token overlap); clean_transcript() strips fillers (uh/um/hmm/…), stutter repeats & duplicate sentences before storage or CRM sync.",
            ),
            (
                "Punctuated Short Turns & Barge-In:",
                "Short punctuated replies ('He is the Director.') get full spoken turns; unpunctuated <6-word fragments stay silent ack-only; barge-in needs ≥2 new words in 700 ms.",
            ),
        ],
        size=9.2,
        dot_color=BLUE,
        gap=4,
    )
    fb_rows = [
        ["Capability", "Primary Engine", "Automatic Fallback"],
        ["Live Call STT", "Sarvam Realtime WS (saaras:v4)", "saaras:v3-realtime → upload mode"],
        ["Upload STT", "Sarvam Saaras v4 (+25s ffmpeg)", "Groq / OpenAI Whisper → Web Speech"],
        ["Coach TTS", "Sarvam Bulbul v4 Flash (MP3)", "Live text captions & chat bubbles"],
    ]
    add_table(s, Inches(7.06), Inches(5.06), Inches(5.40), Inches(1.52), fb_rows, col_widths=[1.3, 1.95, 2.15], header_fill=BLUE, size=9.0, header_size=9.0)

    add_footer(s, 7)


def slide_08_extraction_and_safety(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "07",
        "AI Extraction & Safe CRM Commits",
        "Account resolution, 11-slot intelligence & idempotent CRM sync",
        "Combines multi-turn account linking, filler-free extraction, question dedupe, human tone guardrails, and ACID SQLite commits.",
    )

    # Left card: Account resolution, 11 slots, dedupe & human tone
    add_card(s, Inches(0.65), Inches(2.05), Inches(5.92), Inches(4.65), fill=WHITE, line=LINE, accent_bar=ACCENT)
    add_pill(s, Inches(0.90), Inches(2.25), "APP/COACH.PY · APP/LLM.PY · APP/PLANNER.PY", fill=ACCENT_SOFT, fg=ACCENT, size=8.5, h_in=0.24)
    add_text(s, Inches(0.90), Inches(2.58), Inches(5.42), Inches(0.32), "Account Resolution, 11 Slots & Human Tone", size=14.5, bold=True)
    add_bullets(
        s,
        Inches(0.90),
        Inches(2.96),
        Inches(5.42),
        Inches(3.60),
        [
            (
                "Multi-Turn Account Resolution:",
                "'I met Manu ji yesterday' + 'He is from Metalab Solutions, CEO' links the CRM account via fuzzy company match ('metalab solutions' ≈ 'meta labs solutions'), strips honorifics & fillers (clean_transcript), and auto-creates prospect + deal when unknown.",
            ),
            (
                "11-Slot Schema & Rate Rule:",
                "Tracks decision_maker, budget, timeline, competitor, pain, next_step, industry, amount, stage, role & employees — per-employee/per-month rates stay in budget (not amount) until a total is stated.",
            ),
            (
                "Question Dedupe (asked_slots):",
                "Persists per-session ask counts to skip any slot after 2 unanswered asks, and replaces any next_question identical to an earlier session question.",
            ),
            (
                "Human Colleague Tone:",
                "LLM prompt bans 'Noted/Got it/Okay' openers, requires reacting to the specific fact, and never repeats its previous reply; deterministic local fallback rotates phrasing the same way.",
            ),
        ],
        size=9.5,
        gap=6,
    )

    # Right card: Auto CRM sync + Confirm-before-write transaction flow
    add_card(s, Inches(6.80), Inches(2.05), Inches(5.88), Inches(4.65), fill=WHITE, line=LINE, accent_bar=AMBER)
    add_pill(s, Inches(7.05), Inches(2.25), "SYNC_TO_CRM & APP/CRM.PY — ACID WRITES", fill=AMBER_SOFT, fg=AMBER, size=8.5, h_in=0.24)
    add_text(s, Inches(7.05), Inches(2.58), Inches(5.38), Inches(0.32), "Auto CRM Sync & Transactional Plan Safety", size=14.5, bold=True)

    tx_steps = [
        (
            "1 · Full Structured Auto CRM Sync",
            "Writes structured note (decision maker, role, industry, employees, budget, timeline, competitor, pain, next step, private notes), customer title/industry/employees & deal + task on brief_complete and new details.",
        ),
        (
            "2 · Idempotent synced_state Upserts",
            "Persists synced_state (note_id, activity_id, deal_id, slots) so automatic or manual re-syncs update the same note and open task in place without duplicates.",
        ),
        (
            "3 · Log Tab Pending Plan Review",
            "POST /api/note & /api/voice stage a Pydantic-validated draft in plans (status='pending') with disambiguation picker before mutating CRM tables.",
        ),
        (
            "4 · Atomic Confirm & Receipt",
            "POST /api/plans/{id}/confirm commits customers, deals, notes, tasks, meetings & GBDT score in one SQLite transaction (already=True on retry).",
        ),
    ]
    for i, (tt, tb) in enumerate(tx_steps):
        ty = Inches(2.98 + i * 0.90)
        add_rect(s, Inches(7.05), ty, Inches(5.38), Inches(0.81), fill=SOFT, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.10)
        add_text(s, Inches(7.20), ty + Inches(0.06), Inches(5.08), Inches(0.22), tt, size=10.4, color=INK, bold=True)
        add_text(s, Inches(7.20), ty + Inches(0.28), Inches(5.08), Inches(0.49), tb, size=9.0, color=MUTED, spacing=1.10)

    add_footer(s, 8)


def slide_09_ml_and_coach(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "08",
        "ML Conversion Scoring & Coach Intelligence",
        "Explainable GBDT win prediction + deterministic sales playbooks",
        "Combines scikit-learn supervised learning (app/predict.py) with 11-slot coaching rules & auto-sync (app/coach.py).",
    )

    # Left: ML Model Spec Card
    add_card(s, Inches(0.65), Inches(2.05), Inches(6.05), Inches(4.65), fill=WHITE, line=LINE, accent_bar=ACCENT)
    add_pill(s, Inches(0.90), Inches(2.26), "GRADIENT BOOSTED DECISION TREE", fill=ACCENT_SOFT, fg=ACCENT, size=8.5, h_in=0.24)
    add_text(s, Inches(0.90), Inches(2.60), Inches(5.55), Inches(0.34), "Conversion Prediction Engine (app/predict.py)", size=14.5, bold=True)

    # Metric pills row
    m_items = [
        ("75.3%", "Accuracy"),
        ("0.809", "ROC-AUC"),
        ("300", "Training Deals"),
        ("10", "Features"),
    ]
    for i, (mv, ml) in enumerate(m_items):
        mx = Inches(0.90 + i * 1.40)
        add_rect(s, mx, Inches(3.02), Inches(1.28), Inches(0.72), fill=ACCENT_SOFT, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.12)
        add_text(s, mx, Inches(3.08), Inches(1.28), Inches(0.32), mv, size=15, color=ACCENT, bold=True, align=PP_ALIGN.CENTER)
        add_text(s, mx, Inches(3.42), Inches(1.28), Inches(0.24), ml, size=8.8, color=INK, align=PP_ALIGN.CENTER)

    add_bullets(
        s,
        Inches(0.90),
        Inches(3.92),
        Inches(5.55),
        Inches(2.62),
        [
            ("10 Feature Vector:", "employees, industry (8 sectors), seniority (5 levels), amount (INR), stage_at_capture, competitor, touches, reply_latency_hours, decision_maker, source."),
            ("Explainable Top-3 Drivers:", "Perturbation-based feature impact highlights exact factors lifting or dragging deal odds."),
            ("Actionable Tiers & Similar Wins:", "Tier A Hot (≥65%), Tier B Warm (35–64%), Tier C Cold (<35%) + cosine-similar won deals for proof."),
            ("Resilient Fallback:", "Loaded from app/model.joblib with mtime caching; seamlessly falls back to calibrated heuristics if absent."),
        ],
        size=10.2,
        gap=7,
    )

    # Right: Deterministic Sales Coach Rules
    add_card(s, Inches(6.95), Inches(2.05), Inches(5.73), Inches(4.65), fill=WHITE, line=LINE, accent_bar=BLUE)
    add_pill(s, Inches(7.20), Inches(2.26), "DETERMINISTIC SALES COACH", fill=BLUE_SOFT, fg=BLUE, size=8.5, h_in=0.24)
    add_text(s, Inches(7.20), Inches(2.60), Inches(5.25), Inches(0.34), "11-Slot Priority, Dedupe & Auto-Sync Rules", size=14.5, bold=True)
    add_bullets(
        s,
        Inches(7.20),
        Inches(3.00),
        Inches(5.25),
        Inches(3.56),
        [
            ("11 Slots & Per-Slot Priority:", "Tracks 11 slots; asks 1 missing gap in order: customer → decision_maker → budget → amount → employees → timeline → competitor → pain → next_step (plus passive role, industry, stage)."),
            ("Ask-Count Skip Rule (asked_slots):", "Never re-asks filled slots; skips any unanswered slot after 2 asks (rephrasing ask #2) and blocks duplicate session questions."),
            ("Proof by Industry (Mera.work):", "Selects real CRM peers in the same normalized industry ranked by stage (won > negotiation > proposal > qualified)."),
            ("IST Best-Time Windows:", "touches ≥ 4 → Today/Tomorrow 10:30–12:00 IST; latency ≥ 20h → 09:30–11:00 IST; retail/trading → Tue–Fri 15:00–17:00 IST; owners → Tue–Thu 11:00–13:00 IST."),
            ("Live Score Delta & Auto CRM Sync:", "Re-scores GBDT odds (▲ / ▼) per turn, separates private notes, and auto-syncs customer, deal, full note & task via synced_state."),
        ],
        size=9.6,
        dot_color=BLUE,
        gap=5.5,
    )

    add_footer(s, 9)


def slide_10_data_and_apis(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "09",
        "Database Schema & API Surface",
        "11 SQLite WAL tables (auto-migrated) and REST + WebSocket API",
        "Schema migrations run idempotently via _ensure_column in app/db.py; every voice and CRM action flows through app/main.py.",
    )

    # Left: Database Schema Table
    add_text(s, Inches(0.65), Inches(1.98), Inches(5.85), Inches(0.30), "SQLite Data Model (11 Tables · WAL · _ensure_column)", size=12.8, bold=True)
    db_rows = [
        ["Domain", "Tables", "Key Stored Data"],
        ["Core CRM", "customers, deals", "Contacts, company, title/role, industry, employees, stage, INR, DM"],
        ["Timeline", "notes, activities, events", "Clean transcript + structured note, follow-up tasks, meetings"],
        ["Voice Plans", "plans", "Pending/confirmed/cancelled JSON drafts + idempotent receipts"],
        [
            "Voice Coach",
            "coach_sessions, coach_messages",
            "11-slot JSON, asked_slots (JSON), last_asked_slot, synced_state (JSON: note_id/activity_id/deal_id/slots) via _ensure_column",
        ],
        ["Intelligence", "predictions, prep_briefs, enrichments", "GBDT probability/drivers, cached call briefs, 30d Apollo profiles"],
    ]
    add_table(s, Inches(0.65), Inches(2.32), Inches(5.88), Inches(4.36), db_rows, col_widths=[1.10, 1.72, 3.06], header_fill=INK, size=9.1, header_size=9.4)

    # Right: API Endpoints Table
    add_text(s, Inches(6.75), Inches(1.98), Inches(5.93), Inches(0.30), "FastAPI Endpoints (REST + WebSocket)", size=12.8, bold=True)
    api_rows = [
        ["Method & Route", "Purpose"],
        ["GET /api/dashboard", "Salesperson Home KPIs, weekly meetings & actionable alerts"],
        ["GET /api/crm/overview", "Sample MeraCRM: voice captures, contacts, deals, tasks, events"],
        ["POST /api/note & /api/voice", "Text or audio (clean_transcript) → AI plan draft + ML score"],
        ["POST /api/plans/{id}/confirm", "Atomic CRM write (idempotent receipt) or /cancel"],
        ["WS /ws/stt", "16 kHz PCM16 NoiseGate + TurnAggregator → Sarvam Realtime STT"],
        ["POST /api/coach/*", "start, reply (auto-sync), voice, schedule, save-note"],
        ["POST /api/coach/{id}/sync-crm", "Idempotent full CRM sync (customer, deal, note, task, score)"],
        ["GET /api/tts/stream", "Chunked audio/mpeg TTS streaming via Bulbul v4 Flash"],
        ["GET/POST /api/deals/*", "Prioritized pipeline, deal detail, GBDT re-score, call prep"],
        ["GET /api/health & /api/stats", "Active AI/voice/enrichment engines & time-saved stats"],
    ]
    add_table(s, Inches(6.75), Inches(2.32), Inches(5.93), Inches(4.36), api_rows, col_widths=[2.55, 3.38], header_fill=ACCENT, size=9.0, header_size=9.3)

    add_footer(s, 10)


def slide_11_cloud_security_qa(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "10",
        "Deployment, Security & Verification",
        "Live on Cloud Run & Oracle VPS with 79 automated pytest tests",
        "Dual HTTPS production deployments backed by strict secret hygiene and 12 zero-network pytest verification suites.",
    )

    cards = [
        (
            "Dual Live Cloud Deployments",
            ACCENT,
            ACCENT_SOFT,
            "CLOUD RUN + ORACLE VPS",
            [
                ("Google Cloud Run (asia-southeast1):", f"{LIVE_URL} — buildless Python 3.13 runtime with pysqlite3-binary & AUTO_SEED=force."),
                ("Oracle VPS (Docker + Caddy TLS):", f"{VPS_URL} — persistent SQLite WAL volume behind automatic Caddy HTTPS & WS proxy."),
                ("Zero-Config Startup:", "Procfile & Uvicorn bind dynamically to $PORT (8080 Cloud Run, 3012 Docker/local)."),
                ("Self-Contained Container:", "Dockerfile pre-runs make_data.py, train.py & seed.py + bundles ffmpeg for >30s audio chunking."),
            ],
        ),
        (
            "Security & Data Hygiene",
            BLUE,
            BLUE_SOFT,
            "ZERO HARDCODED KEYS",
            [
                ("Strict Secret Isolation:", ".env* excluded in .gitignore and .gcloudignore; API keys are never logged or returned by /api/health."),
                ("Secret Manager & Env Ready:", "SARVAM_API_KEY, FALLBACK_API_KEY & APOLLO_API_KEY mount via Secret Manager or Docker env."),
                ("Safe & Idempotent Writes:", "Log tab requires explicit Confirm & write; Coach auto-sync updates in place via synced_state."),
                ("Sanitized & Validated:", "Pydantic v2 validates payloads; clean_transcript() strips fillers before parameterized SQL writes."),
            ],
        ),
        (
            "79 Automated Tests & Probes",
            AMBER,
            AMBER_SOFT,
            "79 PYTEST CASES",
            [
                ("Full Pytest Coverage (79 Tests):", "Covers API, coach, crisp replies, natural turn, turn flush, noise gate, transcript clean, smart coach, live STT, voice conversation, home CRM & prediction."),
                ("Zero-Network Deterministic Runs:", "All STT/TTS/WS/NoiseGate/LLM flows verified offline with fake clocks, mocked transports & tmp_path DBs."),
                ("Schema & Dedupe Guards:", "Verifies _ensure_column migrations, 2-ask slot skipping, TTS echo guard & idempotent re-syncs."),
                ("Live E2E Audio Probe:", "scripts/live_check.py streams PCM + pink noise through /ws/stt to benchmark turn-flush latency."),
            ],
        ),
    ]

    cw = Inches(3.84)
    gap = Inches(0.255)
    for i, (title, col, soft, badge, pts) in enumerate(cards):
        cx = Inches(0.65) + i * (cw + gap)
        add_card(s, cx, Inches(2.05), cw, Inches(4.65), fill=WHITE, line=LINE, accent_bar=col)
        add_pill(s, cx + Inches(0.20), Inches(2.26), badge, fill=soft, fg=col, size=8.5, h_in=0.24)
        add_text(s, cx + Inches(0.20), Inches(2.60), cw - Inches(0.40), Inches(0.36), title, size=13.8, bold=True)
        add_bullets(s, cx + Inches(0.20), Inches(3.02), cw - Inches(0.40), Inches(3.54), pts, size=9.4, dot_color=col, gap=6.5)

    add_footer(s, 11)


def slide_12_economics_roadmap(prs: Presentation):
    s = blank_slide(prs, DARK)
    add_rect(s, Inches(0.0), Inches(0.0), Inches(0.18), H, fill=ACCENT)
    add_header(
        s,
        "11",
        "Economics, Roadmap & Live Demo",
        "Built to scale affordably across India's B2B field sales teams",
        "Sub-₹2 per voice-logged call with core voice & smart-coach milestones shipped and enterprise connectors next.",
        on_dark=True,
    )

    # Left: Unit Economics card
    add_card(s, Inches(0.65), Inches(2.02), Inches(5.65), Inches(3.24), fill=DARK_CARD, line=DARK_LINE)
    add_pill(s, Inches(0.90), Inches(2.22), "API UNIT ECONOMICS", fill=DARK, fg=ACCENT_BRIGHT, size=9, h_in=0.26)
    add_text(s, Inches(0.90), Inches(2.58), Inches(5.15), Inches(0.32), "Estimated Cost per Sales Call", size=15, color=WHITE, bold=True)
    econ_items = [
        ("Sarvam Saaras v4 STT:", "₹0.49 / min (~₹0.25 for a 30s debrief)"),
        ("Sarvam Bulbul v4 Flash TTS:", "₹2.00 / 1,000 chars (~₹0.40 per coached call)"),
        ("DeepSeek LLM (deepseek-chat):", "< ₹0.15 per structured extraction or turn"),
        ("Total Blended Cost:", "~₹1 – ₹2 per meeting vs ~4 min rep time saved"),
    ]
    add_bullets(s, Inches(0.90), Inches(3.00), Inches(5.15), Inches(2.10), econ_items, size=10.2, color=WHITE, dot_color=ACCENT_BRIGHT, gap=7)

    # Right: Production Roadmap card (Shipped vs Future)
    add_card(s, Inches(6.50), Inches(2.02), Inches(6.18), Inches(3.24), fill=DARK_CARD, line=DARK_LINE)
    add_pill(s, Inches(6.75), Inches(2.22), "SHIPPED & NEXT ROADMAP", fill=DARK, fg=ACCENT_BRIGHT, size=9, h_in=0.26)
    add_text(s, Inches(6.75), Inches(2.58), Inches(5.70), Inches(0.32), "Shipped Capabilities & Enterprise Next Steps", size=14.5, color=WHITE, bold=True)
    road_items = [
        ("Done — Live Voice & NoiseGate:", "Realtime streaming voice, noise-robust turn taking (250 ms flush) & filler-free clean_transcript."),
        ("Done — Smart Coach & Auto Sync:", "Account resolution, 11 slots, asked_slots question dedupe & idempotent synced_state CRM sync."),
        ("Next — Auth Gate & Production DB:", "Rep login/SSO authentication gate + managed Postgres / Firestore database."),
        ("Next — CRM Connectors & Mobile PWA:", "Multi-tenant Odoo & Zoho CRM two-way connectors + installable mobile PWA."),
    ]
    add_bullets(s, Inches(6.75), Inches(2.98), Inches(5.70), Inches(2.16), road_items, size=9.6, color=WHITE, dot_color=ACCENT_BRIGHT, gap=5.5)

    # Bottom Live Demo CTA banner
    add_card(s, Inches(0.65), Inches(5.45), Inches(12.03), Inches(1.22), fill=ACCENT, line=ACCENT)
    add_text(s, Inches(0.95), Inches(5.58), Inches(11.4), Inches(0.28), "TRY BOTH LIVE DEPLOYMENTS RIGHT NOW", size=9.8, color=ACCENT_SOFT, bold=True)
    add_text(s, Inches(0.95), Inches(5.86), Inches(11.4), Inches(0.36), f"{LIVE_URL}   ·   {VPS_URL}", size=14.5, color=WHITE, bold=True)
    add_text(
        s,
        Inches(0.95),
        Inches(6.27),
        Inches(11.4),
        Inches(0.30),
        "Home KPIs → Coach Live Voice Call (or Log Tab demo note) → Auto-synced customer, deal, structured note & task in MeraCRM.",
        size=10.3,
        color=ACCENT_SOFT,
    )

    add_footer(s, 12, on_dark=True)


def build():
    prs = Presentation()
    prs.slide_width = W
    prs.slide_height = H

    slide_01_cover(prs)
    slide_02_problem(prs)
    slide_03_product_overview(prs)
    slide_04_salesperson_workflow(prs)
    slide_05_sales_impact(prs)
    slide_06_architecture(prs)
    slide_07_voice_pipeline(prs)
    slide_08_extraction_and_safety(prs)
    slide_09_ml_and_coach(prs)
    slide_10_data_and_apis(prs)
    slide_11_cloud_security_qa(prs)
    slide_12_economics_roadmap(prs)

    prs.save(str(OUT_PPTX))
    print(f"Saved {OUT_PPTX} ({len(prs.slides)} slides, {OUT_PPTX.stat().st_size:,} bytes)")


if __name__ == "__main__":
    build()
