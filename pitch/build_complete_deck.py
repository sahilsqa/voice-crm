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


def add_flow_box(slide, x, y, w, h, title, sub, fill=WHITE, line=LINE, title_color=INK, sub_color=MUTED):
    add_rect(slide, x, y, w, h, fill=fill, line=line, line_w=1.1, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
    add_text(
        slide,
        x + Inches(0.10),
        y + Inches(0.10),
        w - Inches(0.20),
        Inches(0.32),
        title,
        size=11.5,
        color=title_color,
        bold=True,
        align=PP_ALIGN.CENTER,
    )
    add_text(
        slide,
        x + Inches(0.10),
        y + Inches(0.42),
        w - Inches(0.20),
        h - Inches(0.50),
        sub,
        size=9.5,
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
        ("< 500 ms", "Real-Time Voice", "Sarvam Saaras v4 WS STT + Bulbul v4 Flash TTS"),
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
        Inches(11.6),
        Inches(0.32),
        f"Live Deployment:  {LIVE_URL}   ·   FastAPI · SQLite WAL · scikit-learn · Sarvam AI · Google Cloud Run",
        size=9.5,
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
        ("6 Slots", "Auto-tracked gaps"),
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
            "Tracks 6 discovery slots; asks 1 gap at a time",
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
        ["Pre-call qualification", "Ad-hoc memory; missed budget/DM", "6-slot discovery checklist + 1 gap at a time", "Fewer stalled deals"],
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
        ("coach.py", "6-slot discovery state\nCrisp reply + proof + IST"),
        ("live_stt.py & tts.py", "WS /ws/stt Sarvam relay\nSentence-streamed MP3"),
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
        "Low-latency Indian-English voice with natural turn-taking",
        "Engineered in app/live_stt.py, app/stt.py, app/tts.py & static/app.js so reps can talk freely without awkward interruptions.",
    )

    # Top horizontal pipeline diagram
    stages = [
        ("1. Mic Capture", "16 kHz mono Int16 PCM\nAudioWorklet (~160 ms)", SOFT, INK),
        ("2. WS Bridge", "WS /ws/stt → AsyncSarvamAI\nSaaras v4 (stream=fast)", BLUE_SOFT, BLUE),
        ("3. Turn Merge", "450 ms VAD endpointing\n1500 ms debounce buffer", AMBER_SOFT, AMBER),
        ("4. Coach Turn", "Slot extract + GBDT score\nCrisp reply ≤ 30 words", ACCENT_SOFT, ACCENT),
        ("5. Stream TTS", "Sentence-split MP3 stream\nBulbul v4 Flash + preload", ACCENT_SOFT, ACCENT),
    ]
    for i, (st, ssub, sf, sc) in enumerate(stages):
        sx = Inches(0.65 + i * 2.46)
        add_flow_box(s, sx, Inches(2.05), Inches(2.18), Inches(1.08), st, ssub, fill=sf, line=LINE, title_color=sc)
        if i < 4:
            add_arrow_right(s, sx + Inches(2.21), Inches(2.49), Inches(0.22), Inches(0.18), color=ACCENT)

    # Bottom 2 engineering deep-dive cards
    add_card(s, Inches(0.65), Inches(3.36), Inches(5.88), Inches(3.34), fill=WHITE, line=LINE, accent_bar=ACCENT)
    add_text(s, Inches(0.90), Inches(3.55), Inches(5.38), Inches(0.30), "Natural Conversational Engineering", size=14, bold=True)
    add_bullets(
        s,
        Inches(0.90),
        Inches(3.92),
        Inches(5.38),
        Inches(2.65),
        [
            ("Turn-Merge Window (TURN_MERGE_MS=1500):", "Holds consecutive transcript.final chunks during pauses so multi-clause thoughts merge into 1 turn."),
            ("Mid-Briefing Ack-Only (_is_continuing):", "Detects unfinished fragments (<6 words or trailing 'and'/'so') — extracts slots silently with a ≤40 char ack and no TTS."),
            ("Smart Barge-In Guard:", "While Coach speaks, speech_start only interrupts playback if a live partial grows by ≥2 words within 700 ms."),
            ("Crisp-Reply Contract:", "Enforces 1–2 short sentences (≤30 words, 220 char cap, 600 char TTS backstop) for snappy spoken turns."),
        ],
        size=9.9,
        gap=6,
    )

    add_card(s, Inches(6.80), Inches(3.38), Inches(5.88), Inches(3.32), fill=WHITE, line=LINE, accent_bar=BLUE)
    add_text(s, Inches(7.05), Inches(3.58), Inches(5.38), Inches(0.32), "Multi-Tier Resilient Fallback Chain", size=14.5, bold=True)
    fb_rows = [
        ["Capability", "Primary Engine", "Automatic Fallback"],
        ["Live Voice Call STT", "Sarvam Realtime WS (saaras:v4)", "saaras:v3-realtime → MediaRecorder upload"],
        ["Audio Upload STT", "Sarvam Saaras v4 (+25s ffmpeg)", "Groq / OpenAI Whisper → Web Speech API"],
        ["Spoken Coach TTS", "Sarvam Bulbul v4 Flash (MP3)", "Text captions & chat bubbles (non-blocking)"],
        ["Voice Audio UI", "WebAudio AnalyserNode 28-bar", "CSS fallback animation + reduced-motion"],
    ]
    add_table(s, Inches(7.05), Inches(4.02), Inches(5.38), Inches(2.48), fb_rows, col_widths=[1.5, 1.9, 2.0], header_fill=BLUE, size=9.2, header_size=9.2)

    add_footer(s, 7)


def slide_08_extraction_and_safety(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "07",
        "AI Extraction & Safe CRM Commits",
        "Structured intelligence with strict human-in-the-loop guarantees",
        "Every voice debrief passes through Pydantic schema validation, fuzzy customer resolution, and transactional SQLite commits.",
    )

    # Left card: LLM extraction & provider flexibility
    add_card(s, Inches(0.65), Inches(2.05), Inches(5.88), Inches(4.65), fill=WHITE, line=LINE, accent_bar=ACCENT)
    add_pill(s, Inches(0.90), Inches(2.26), "APP/LLM.PY & APP/PLANNER.PY", fill=ACCENT_SOFT, fg=ACCENT, size=8.5, h_in=0.24)
    add_text(s, Inches(0.90), Inches(2.60), Inches(5.38), Inches(0.34), "Structured Extraction & Account Matching", size=15, bold=True)
    add_bullets(
        s,
        Inches(0.90),
        Inches(3.02),
        Inches(5.38),
        Inches(3.45),
        [
            ("Provider-Agnostic OpenAI-Compatible API:", "Works out of the box with DeepSeek (default), OpenAI, Groq, OpenRouter, Together, Fireworks, or Ollama via FALLBACK_BASE_URL / MODEL / API_KEY."),
            ("Deterministic Local Rule Engine:", "When no API key is set or network fails, regex + heuristic extractors keep every endpoint functional offline."),
            ("Pydantic Contract Validation:", "Validates LLMPlanExtraction (customer, deal stage/INR/competitor, note, tasks, meeting, 4 deal signals, confidence)."),
            ("Fuzzy Matching & Disambiguation:", "Scores candidates by name, company, phone & email; blocks accidental overwrites when multiple matches exist (e.g., two 'Rakesh' accounts) and auto-creates new prospects cleanly."),
            ("30-Day Cached Enrichment:", "Apollo.io profile lookup (employees, revenue, tech stack, hiring signals) cached in SQLite with mock-apollo fallback."),
        ],
        size=10.5,
        gap=8,
    )

    # Right card: Confirm-before-write transaction flow
    add_card(s, Inches(6.80), Inches(2.05), Inches(5.88), Inches(4.65), fill=WHITE, line=LINE, accent_bar=AMBER)
    add_pill(s, Inches(7.05), Inches(2.26), "APP/CRM.PY — ACID COMMIT", fill=AMBER_SOFT, fg=AMBER, size=8.5, h_in=0.24)
    add_text(s, Inches(7.05), Inches(2.60), Inches(5.38), Inches(0.34), "Confirm-Before-Write Transactional Safety", size=15, bold=True)

    tx_steps = [
        ("Step 1 · Pending Plan", "POST /api/note or /api/voice stores draft in plans (status='pending'). Zero CRM tables are touched yet."),
        ("Step 2 · Inline Review & Override", "Rep edits stage pills, INR value, note, task, or selects the exact matched account if ambiguous."),
        ("Step 3 · Atomic Transaction", "POST /api/plans/{id}/confirm writes customers, deals, notes, activities, events & predictions inside one SQLite commit."),
        ("Step 4 · Idempotent Receipt", "Re-submitting confirm returns the saved receipt with already=True — never duplicates notes, tasks, or meetings."),
    ]
    for i, (tt, tb) in enumerate(tx_steps):
        ty = Inches(3.06 + i * 0.86)
        add_rect(s, Inches(7.05), ty, Inches(5.38), Inches(0.76), fill=SOFT, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.10)
        add_text(s, Inches(7.22), ty + Inches(0.08), Inches(5.05), Inches(0.24), tt, size=11, color=INK, bold=True)
        add_text(s, Inches(7.22), ty + Inches(0.34), Inches(5.05), Inches(0.38), tb, size=9.6, color=MUTED, spacing=1.12)

    add_footer(s, 8)


def slide_09_ml_and_coach(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "08",
        "ML Conversion Scoring & Coach Intelligence",
        "Explainable GBDT win prediction + deterministic sales playbooks",
        "Combines scikit-learn supervised learning (app/predict.py) with deterministic domain rules (app/coach.py) for trustworthy coaching.",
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
    add_text(s, Inches(7.20), Inches(2.60), Inches(5.25), Inches(0.34), "Zero-Hallucination Coaching Guardrails", size=14.5, bold=True)
    add_bullets(
        s,
        Inches(7.20),
        Inches(3.02),
        Inches(5.25),
        Inches(3.52),
        [
            ("Strict 6-Slot Gap Priority:", "Never re-asks known CRM facts. Asks one missing slot in order: customer → decision_maker → budget → timeline → competitor → pain → next_step."),
            ("IST Best-Time Call Windows:", "touches ≥ 4 → urgent Today/Tomorrow 10:30–12:00 IST; slow replies (≥20h) → 09:30–11:00 IST; retail/trading → Tue–Fri 15:00–17:00 IST; owners → Tue–Thu 11:00–13:00 IST."),
            ("Same-Industry Mera.work Proof:", "Queries real CRM peers in the same industry ranked by stage (won > negotiation > proposal > qualified)."),
            ("Live Score Movement:", "Recalculates GBDT win odds after every rep turn and renders ▲ / ▼ probability delta immediately."),
            ("Private Internal Notes:", "Separates internal coaching notes ('Private — only visible to you') from customer talking points."),
        ],
        size=10.2,
        dot_color=BLUE,
        gap=7,
    )

    add_footer(s, 9)


def slide_10_data_and_apis(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "09",
        "Database Schema & API Surface",
        "11 SQLite WAL tables and a clean REST + WebSocket API",
        "Everything captured by voice, Coach, or dashboard flows through a single normalized schema (app/db.py) and FastAPI contract (app/main.py).",
    )

    # Left: Database Schema Table
    add_text(s, Inches(0.65), Inches(1.98), Inches(5.8), Inches(0.30), "SQLite Data Model (11 Tables · WAL Mode)", size=13, bold=True)
    db_rows = [
        ["Domain", "Tables", "Key Stored Data"],
        ["Core CRM", "customers, deals", "Contacts, company, industry, stage, INR, touches, decision_maker"],
        ["Timeline", "notes, activities, events", "Transcript + note body, follow-up tasks (open/done), meetings"],
        ["Voice Plans", "plans", "Pending/confirmed/cancelled JSON drafts + idempotent receipts"],
        ["Voice Coach", "coach_sessions, coach_messages", "6-slot discovery JSON, turn history, booked slots, score deltas"],
        ["Intelligence", "predictions, prep_briefs, enrichments", "GBDT probability/drivers, cached call briefs, 30d Apollo profiles"],
    ]
    add_table(s, Inches(0.65), Inches(2.32), Inches(5.85), Inches(4.35), db_rows, col_widths=[1.25, 1.85, 2.75], header_fill=INK, size=9.4, header_size=9.5)

    # Right: API Endpoints Table
    add_text(s, Inches(6.75), Inches(1.98), Inches(5.9), Inches(0.30), "FastAPI Endpoints (REST + WebSocket)", size=13, bold=True)
    api_rows = [
        ["Method & Route", "Purpose"],
        ["GET /api/dashboard", "Salesperson Home KPIs, weekly meetings & actionable alerts"],
        ["GET /api/crm/overview", "Sample MeraCRM: voice captures, contacts, deals, tasks, events"],
        ["POST /api/note & /api/voice", "Text or audio → AI plan draft (matched account + ML score)"],
        ["POST /api/plans/{id}/confirm", "Atomic CRM write (idempotent receipt) or /cancel"],
        ["WS /ws/stt", "16 kHz PCM16 streaming bridge to Sarvam Realtime STT"],
        ["POST /api/coach/*", "start, reply, voice (upload fallback), schedule, save-note"],
        ["GET /api/tts/stream", "Chunked audio/mpeg TTS streaming via Bulbul v4 Flash"],
        ["GET/POST /api/deals/*", "Prioritized pipeline, deal detail, GBDT re-score, call prep"],
        ["GET /api/health & /api/stats", "Active AI/voice/enrichment engines & time-saved stats"],
    ]
    add_table(s, Inches(6.75), Inches(2.32), Inches(5.93), Inches(4.35), api_rows, col_widths=[2.45, 3.48], header_fill=ACCENT, size=9.2, header_size=9.5)

    add_footer(s, 10)


def slide_11_cloud_security_qa(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "10",
        "Deployment, Security & Verification",
        "Live on Cloud Run with clean security & 48 automated tests",
        "Portable across local Python venv, Docker Compose, and serverless Google Cloud Run.",
    )

    cards = [
        (
            "Google Cloud Run Deployment",
            ACCENT,
            ACCENT_SOFT,
            "LIVE IN ASIA-SOUTHEAST1",
            [
                ("Buildless Python 3.13 Runtime:", "Deployed via gcloud alpha run deploy --no-build --base-image=python313 --run-upload with vendored Linux x86_64 wheels."),
                ("Portable SQLite Layer:", "Bundles pysqlite3-binary fallback for minimal container images; runs on writable /tmp/app.db with AUTO_SEED=force."),
                ("Zero-Config Startup:", "Procfile runs python3 -m app.main binding dynamically to $PORT (8080 on Cloud Run, 3012 locally)."),
                ("Docker & Local Parity:", "Dockerfile pre-runs make_data.py, train.py & seed.py + installs ffmpeg for >30s audio chunking."),
            ],
        ),
        (
            "Security & Secrets Hygiene",
            BLUE,
            BLUE_SOFT,
            "ZERO HARDCODED KEYS",
            [
                ("Strict Secret Isolation:", ".env* excluded in both .gitignore and .gcloudignore; API keys are never logged or returned by /api/health."),
                ("Cloud Secret Manager Ready:", "Production API keys (SARVAM_API_KEY, FALLBACK_API_KEY, APOLLO_API_KEY) mount via --set-secrets on upgraded GCP projects."),
                ("Human-Confirmed Writes:", "No autonomous CRM mutation — every voice update requires explicit confirmation before SQLite commit."),
                ("Input Validation:", "All API payloads validated with Pydantic v2 schemas; SQL queries fully parameterized."),
            ],
        ),
        (
            "Testing & Browser Verification",
            AMBER,
            AMBER_SOFT,
            "48 PYTEST CASES",
            [
                ("Comprehensive Pytest Suite:", "Covers test_api, test_coach, test_crisp_replies, test_live_stt, test_natural_turn, test_predict, test_voice_conversation, test_home_crm."),
                ("Zero-Network Deterministic Tests:", "All AI/STT/TTS/LLM flows verified offline with mocked transports and isolated tmp_path SQLite databases."),
                ("Browser UI Verified:", "Verified across Home KPIs, Meetings filters, MeraCRM Voice Captures, Contacts, Deals, and Tasks."),
                ("Live E2E Audio Probe:", "scripts/live_check.py streams sample audio through /ws/stt to benchmark latency milestones."),
            ],
        ),
    ]

    cw = Inches(3.84)
    gap = Inches(0.255)
    for i, (title, col, soft, badge, pts) in enumerate(cards):
        cx = Inches(0.65) + i * (cw + gap)
        add_card(s, cx, Inches(2.05), cw, Inches(4.65), fill=WHITE, line=LINE, accent_bar=col)
        add_pill(s, cx + Inches(0.20), Inches(2.26), badge, fill=soft, fg=col, size=8.5, h_in=0.24)
        add_text(s, cx + Inches(0.20), Inches(2.60), cw - Inches(0.40), Inches(0.36), title, size=14, bold=True)
        add_bullets(s, cx + Inches(0.20), Inches(3.04), cw - Inches(0.40), Inches(3.48), pts, size=10.0, dot_color=col, gap=8)

    add_footer(s, 11)


def slide_12_economics_roadmap(prs: Presentation):
    s = blank_slide(prs, DARK)
    add_rect(s, Inches(0.0), Inches(0.0), Inches(0.18), H, fill=ACCENT)
    add_header(
        s,
        "11",
        "Economics, Roadmap & Live Demo",
        "Built to scale affordably across India's B2B field sales teams",
        "Sub-₹2 per voice-logged call with a clear path from pilot to full enterprise CRM integration.",
        on_dark=True,
    )

    # Left: Unit Economics card
    add_card(s, Inches(0.65), Inches(2.02), Inches(5.75), Inches(3.22), fill=DARK_CARD, line=DARK_LINE)
    add_pill(s, Inches(0.90), Inches(2.22), "API UNIT ECONOMICS", fill=DARK, fg=ACCENT_BRIGHT, size=9, h_in=0.26)
    add_text(s, Inches(0.90), Inches(2.58), Inches(5.25), Inches(0.32), "Estimated Cost per Sales Call", size=15, color=WHITE, bold=True)
    econ_items = [
        ("Sarvam Saaras v4 STT:", "₹0.49 / min (~₹0.25 for a 30s debrief)"),
        ("Sarvam Bulbul v4 Flash TTS:", "₹2.00 / 1,000 chars (~₹0.40 per coached call)"),
        ("DeepSeek LLM (deepseek-chat):", "< ₹0.15 per structured extraction or turn"),
        ("Total Blended Cost:", "~₹1 – ₹2 per meeting vs ~4 min rep time saved"),
    ]
    add_bullets(s, Inches(0.90), Inches(3.00), Inches(5.25), Inches(2.08), econ_items, size=10.3, color=WHITE, dot_color=ACCENT_BRIGHT, gap=7)

    # Right: Production Roadmap card
    add_card(s, Inches(6.65), Inches(2.02), Inches(6.03), Inches(3.22), fill=DARK_CARD, line=DARK_LINE)
    add_pill(s, Inches(6.90), Inches(2.22), "PRODUCTION ROADMAP", fill=DARK, fg=ACCENT_BRIGHT, size=9, h_in=0.26)
    add_text(s, Inches(6.90), Inches(2.58), Inches(5.5), Inches(0.32), "Next Milestones Beyond Prototype", size=15, color=WHITE, bold=True)
    road_items = [
        ("1. Cloud Persistence & Auth:", "Upgrade SQLite to Firestore / Cloud SQL + Firebase Auth SSO."),
        ("2. Secret Manager Live Voice:", "Mount Sarvam + LLM keys via Secret Manager for hands-free calls."),
        ("3. External CRM Connectors:", "Two-way sync for HubSpot, Zoho CRM, Salesforce & Calendar."),
        ("4. Multilingual Field Rollout:", "Auto-detect Hindi, Hinglish, Tamil, Marathi & Kannada via Saaras v4."),
    ]
    add_bullets(s, Inches(6.90), Inches(3.00), Inches(5.5), Inches(2.08), road_items, size=10.3, color=WHITE, dot_color=ACCENT_BRIGHT, gap=7)

    # Bottom Live Demo CTA banner
    add_card(s, Inches(0.65), Inches(5.45), Inches(12.03), Inches(1.22), fill=ACCENT, line=ACCENT)
    add_text(s, Inches(0.95), Inches(5.60), Inches(11.4), Inches(0.32), "TRY IT LIVE RIGHT NOW", size=10, color=ACCENT_SOFT, bold=True)
    add_text(s, Inches(0.95), Inches(5.88), Inches(11.4), Inches(0.36), LIVE_URL, size=18, color=WHITE, bold=True)
    add_text(
        s,
        Inches(0.95),
        Inches(6.28),
        Inches(11.4),
        Inches(0.30),
        "Home KPIs → Start Voice Log → Tap 'Use demo note' → Confirm & write → Open MeraCRM tab to inspect every captured CRM field.",
        size=10.5,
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
