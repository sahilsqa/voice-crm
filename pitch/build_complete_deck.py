#!/usr/bin/env python3
"""Generate GroundVoice Multi-Tenant SaaS Product & Technical Architecture Deck (16:9 .pptx)."""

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
TOTAL_PAGES = 13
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
        p.line_spacing = 1.16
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
        size=22.0,
        color=WHITE if on_dark else INK,
        bold=True,
        spacing=1.05,
    )
    if subtitle:
        add_text(
            slide,
            Inches(0.65),
            Inches(1.36),
            Inches(11.95),
            Inches(0.46),
            subtitle,
            size=11.8,
            color=DARK_MUTED if on_dark else MUTED,
            spacing=1.15,
        )


def add_footer(slide, page_no, total_pages=TOTAL_PAGES, on_dark=False):
    col = DARK_MUTED if on_dark else MUTED
    line_col = DARK_LINE if on_dark else LINE
    add_rect(slide, Inches(0.65), H - Inches(0.58), W - Inches(1.30), Inches(0.012), fill=line_col)
    add_text(
        slide,
        Inches(0.65),
        H - Inches(0.46),
        Inches(8.8),
        Inches(0.25),
        "GroundVoice  ·  Voice-First CRM Copilot for B2B Field Sales",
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
            cell.margin_left = Inches(0.09)
            cell.margin_right = Inches(0.07)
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
        sub.split("\n") if isinstance(sub, str) else sub,
        size=sub_size,
        color=sub_color,
        align=PP_ALIGN.CENTER,
        spacing=1.15,
        space_after=1,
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
    # Subtle top-right decorative orb rings
    add_rect(s, Inches(9.5), Inches(-1.2), Inches(5.0), Inches(5.0), fill=DARK_CARD, line=DARK_LINE, shape=MSO_SHAPE.OVAL)
    add_rect(s, Inches(10.3), Inches(-0.4), Inches(3.4), Inches(3.4), fill=DARK, line=ACCENT, line_w=1.2, shape=MSO_SHAPE.OVAL)

    add_pill(s, Inches(0.85), Inches(0.82), "MULTI-TENANT SAAS  ·  PRODUCT & TECHNICAL DECK", fill=DARK_CARD, fg=ACCENT_BRIGHT, size=9.5, h_in=0.32)

    add_text(
        s,
        Inches(0.85),
        Inches(1.42),
        Inches(8.8),
        Inches(1.15),
        "GroundVoice",
        size=52,
        color=WHITE,
        bold=True,
        spacing=1.0,
    )
    add_text(
        s,
        Inches(0.85),
        Inches(2.50),
        Inches(9.2),
        Inches(0.95),
        "Voice-first CRM copilot for B2B field sales\nMulti-tenant SaaS configured for any sales team in 5 minutes",
        size=20.5,
        color=ACCENT_BRIGHT,
        bold=False,
        spacing=1.25,
    )
    add_text(
        s,
        Inches(0.85),
        Inches(3.68),
        Inches(8.8),
        Inches(0.90),
        "Talk for 30 seconds after any customer visit — GroundVoice resolves the account, extracts deal stage, INR value, tasks & meetings, pushes invites to Google Calendar, scores conversion likelihood with ML, coaches before the next call, and auto-syncs live to your workspace CRM.",
        size=12.8,
        color=DARK_MUTED,
        spacing=1.28,
    )

    # 3 bottom stat cards
    stats = [
        ("30 sec", "Voice Debrief & Sync", "Replaces ~4 min of mobile form entry with auto-synced CRM updates"),
        ("5 min", "Multi-Tenant Setup", "4 vertical templates, workspaces, roles & 3-step onboarding wizard"),
        ("< 500 ms", "Indian Voice & ML", "Noise-gated Saaras v4 WS STT + Bulbul v4 Flash TTS · 0.81 AUC GBDT"),
    ]
    for i, (num, lbl, desc) in enumerate(stats):
        cx = Inches(0.85 + i * 3.92)
        cy = Inches(4.92)
        cw = Inches(3.68)
        ch = Inches(1.58)
        add_card(s, cx, cy, cw, ch, fill=DARK_CARD, line=DARK_LINE)
        add_text(s, cx + Inches(0.24), cy + Inches(0.20), cw - Inches(0.48), Inches(0.45), num, size=24, color=ACCENT_BRIGHT, bold=True)
        add_text(s, cx + Inches(0.24), cy + Inches(0.68), cw - Inches(0.48), Inches(0.28), lbl, size=12.5, color=WHITE, bold=True)
        add_text(s, cx + Inches(0.24), cy + Inches(0.98), cw - Inches(0.48), Inches(0.48), desc, size=9.8, color=DARK_MUTED, spacing=1.15)

    add_text(
        s,
        Inches(0.85),
        Inches(6.82),
        Inches(11.8),
        Inches(0.32),
        f"Live:  {LIVE_URL}   ·   {VPS_URL}   ·   FastAPI · SQLite WAL (19 Tables) · Sarvam AI · Google Calendar",
        size=9.0,
        color=DARK_MUTED,
    )


def slide_02_problem(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "01",
        "The Field Sales Challenge",
        "CRMs are built for forms, not for B2B reps on the road",
        "Field-sales teams across SaaS, distribution & services lose hours to admin work — leaving leaders with blind pipelines and reps without coaching.",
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
        Inches(3.32),
        [
            ("4+ min of typing per visit:", "Reps juggle 5–8 customer visits a day and skip logging notes on small phone keyboards."),
            ("No CRM hygiene:", "Deal stage, budget, competitor mentions, and follow-up dates stay trapped in rep memory or WhatsApp chats."),
            ("No live coaching:", "Managers review deals days too late; reps forget to qualify decision-makers, budgets, or timelines before quoting."),
            ("No proof on-site:", "Reps lack same-industry customer proof and objection counters right before walking into a buyer meeting."),
        ],
        size=11.3,
        dot_color=RED,
        gap=9,
    )

    # Right: GroundVoice shift card
    add_card(s, Inches(6.95), Inches(2.05), Inches(5.73), Inches(4.65), fill=WHITE, line=LINE, accent_bar=ACCENT)
    add_pill(s, Inches(7.22), Inches(2.28), "WITH GROUNDVOICE", fill=ACCENT_SOFT, fg=ACCENT, size=9.5)
    add_text(s, Inches(7.22), Inches(2.68), Inches(5.2), Inches(0.4), "Talk, auto-sync, and coach on every deal", size=16, bold=True)
    add_bullets(
        s,
        Inches(7.22),
        Inches(3.18),
        Inches(5.2),
        Inches(2.15),
        [
            ("Zero manual forms:", "Talk hands-free after any visit — GroundVoice extracts stage, INR value, tasks & meetings automatically."),
            ("Idempotent auto-sync:", "Updates customer, deal, structured note, task & Google Calendar invite in place with no duplicates."),
            ("Product-aware AI Agent:", "Surfaces discovery gaps, workspace peer proof & live ML win odds tailored to whatever your team sells."),
        ],
        size=11.2,
        dot_color=ACCENT,
        gap=8.5,
    )

    # Metric callout row inside right card
    mini = [
        ("~85%", "Less CRM typing"),
        ("11 Slots", "Auto-tracked facts"),
        ("5 Min", "Team setup"),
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
        "Product Overview",
        "Four voice-first workspaces — built multi-tenant from day one",
        "A lightweight, mobile-first web app (zero build step, zero external CDNs) pairing 4 core tabs with workspaces, roles & product profiles.",
    )

    tabs = [
        ("01", "Home", "Numbers & Voice Hub", ACCENT, ACCENT_SOFT, [
            "4 live KPIs: Meetings, Due, Pipeline, CRM Synced",
            "One-tap Start AI Agent for existing or new clients",
            "Single-line Meetings (All/Due/Upcoming) & Alerts",
        ]),
        ("02", "AI Agent", "Hands-Free Call Coach", BLUE, BLUE_SOFT, [
            "Live voice call UI (132px emerald orb + waveform)",
            "Tracks 11 slots + question dedupe & auto CRM sync",
            "Workspace-tailored proof points + IST call windows",
        ]),
        ("03", "Pipeline", "ML-Ranked Deals", AMBER, AMBER_SOFT, [
            "Deals sorted by GBDT conversion probability",
            "Hot / Warm / Cold segmentation + top-3 drivers",
            "One-tap Re-score, Talk to AI Agent, or Open CRM",
        ]),
        ("04", "Workspace CRM", "Dynamic Branded CRM", INK, SOFT, [
            "CRM label adapts to your product profile",
            "AI Captures audit: clean transcript → CRM fields",
            "Contacts, Deals, Tasks, Calendar links & .ics export",
        ]),
    ]

    card_w = Inches(2.85)
    gap = Inches(0.21)
    start_x = Inches(0.65)
    y = Inches(2.02)
    card_h = Inches(3.52)

    for i, (num, name, sub, col, soft_col, pts) in enumerate(tabs):
        cx = start_x + i * (card_w + gap)
        add_card(s, cx, y, card_w, card_h, fill=WHITE, line=LINE, accent_bar=col)
        add_pill(s, cx + Inches(0.18), y + Inches(0.22), f"TAB {num}", fill=soft_col, fg=col, size=8.5, h_in=0.24, min_w_in=0.62)
        add_text(s, cx + Inches(0.18), y + Inches(0.54), card_w - Inches(0.36), Inches(0.34), name, size=16.0, bold=True)
        add_text(s, cx + Inches(0.18), y + Inches(0.88), card_w - Inches(0.36), Inches(0.26), sub, size=10.2, color=col, bold=True)
        add_rect(s, cx + Inches(0.18), y + Inches(1.20), card_w - Inches(0.36), Inches(0.015), fill=LINE)
        add_bullets(s, cx + Inches(0.18), y + Inches(1.34), card_w - Inches(0.36), Inches(2.08), pts, size=9.8, dot_color=col, gap=8)

    # Bottom multi-tenant & onboarding strip
    add_card(s, Inches(0.65), Inches(5.72), Inches(12.03), Inches(1.02), fill=DARK, line=DARK_LINE)
    add_pill(s, Inches(0.90), Inches(6.04), "MULTI-TENANT LAYER", fill=DARK_CARD, fg=ACCENT_BRIGHT, size=8.8, h_in=0.28)
    add_text(
        s,
        Inches(3.12),
        Inches(5.86),
        Inches(9.35),
        Inches(0.76),
        [
            ("Workspaces, Roles, Product Profile & 3-Step First-Run Onboarding", {"size": 11.4, "color": WHITE, "bold": True}),
            ("Signup creates an isolated tenant (owner / manager / rep), launches a skippable 3-step tour (What do you sell → Add first prospect → Record first debrief) with template cards, and manages team invites, product profile & Google Calendar in Settings.", {"size": 9.5, "color": DARK_MUTED}),
        ],
        spacing=1.22,
        space_after=4,
    )

    add_footer(s, 3)


def slide_04_product_profile(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "03",
        "Product Profile & Vertical Templates",
        "Configured for any B2B product in 5 minutes",
        "Every workspace owns a product_profiles record — zero hard-coded strings across prompts, coach questions, proof points, or CRM labels.",
    )

    # Left card: Configurable profile + 4 ship-in templates
    add_card(s, Inches(0.65), Inches(2.02), Inches(6.18), Inches(4.70), fill=WHITE, line=LINE, accent_bar=ACCENT)
    add_pill(s, Inches(0.90), Inches(2.22), "PRODUCT_PROFILES + 4 SHIP-IN TEMPLATES", fill=ACCENT_SOFT, fg=ACCENT, size=8.5, h_in=0.24)
    add_text(s, Inches(0.90), Inches(2.54), Inches(5.68), Inches(0.32), "What every workspace configures in Settings", size=14.5, bold=True)
    add_text(
        s,
        Inches(0.90),
        Inches(2.88),
        Inches(5.68),
        Inches(0.70),
        "Product name, category, pricing model, value props, competitors, proof points, discovery questions, CRM label & deal title template — editable via Settings UI or PUT /api/profile.",
        size=9.8,
        color=MUTED,
        spacing=1.2,
    )

    tpl_rows = [
        ["Template Preset", "Sample Product", "CRM Label"],
        ["Mera.work (Default)", "Mera.work (Monitoring)", "MeraCRM"],
        ["B2B SaaS", "CloudOps Suite", "Workspace CRM"],
        ["Industrial & Wholesale", "SupplyLink Industrial", "Dealer CRM"],
        ["Agency & Prof. Services", "GrowthDesk Advisory", "Client CRM"],
    ]
    add_table(
        s,
        Inches(0.90),
        Inches(3.64),
        Inches(5.68),
        Inches(2.10),
        tpl_rows,
        col_widths=[2.15, 2.08, 1.45],
        header_fill=INK,
        size=9.3,
        header_size=9.3,
    )
    add_text(
        s,
        Inches(0.90),
        Inches(5.86),
        Inches(5.68),
        Inches(0.72),
        "One-click template apply (POST /api/profile/apply-template) seeds all prompts, local rule fallbacks & competitor regexes — Mera.work remains a preset, never a hardcoded dependency.",
        size=9.3,
        color=MUTED,
        spacing=1.18,
    )

    # Right card: Same app for a Solar EPC company + 3-step onboarding
    add_card(s, Inches(7.05), Inches(2.02), Inches(5.63), Inches(4.70), fill=WHITE, line=LINE, accent_bar=BLUE)
    add_pill(s, Inches(7.30), Inches(2.22), "ZERO HARD-CODED STRINGS · VERIFIED", fill=BLUE_SOFT, fg=BLUE, size=8.5, h_in=0.24)
    add_text(s, Inches(7.30), Inches(2.54), Inches(5.13), Inches(0.32), "Same app speaking for a Solar EPC team", size=14.5, bold=True)

    # Dark example box inside right card
    add_rect(s, Inches(7.30), Inches(2.94), Inches(5.13), Inches(2.02), fill=DARK, line=DARK_LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.08)
    add_text(
        s,
        Inches(7.48),
        Inches(3.04),
        Inches(4.78),
        Inches(1.86),
        [
            ("Workspace: SolarGrid EPC  ·  CRM Label: SolarCRM", {"size": 10.0, "color": ACCENT_BRIGHT, "bold": True}),
            ("Competitors: Tata Power Solar, Loom Solar  ·  Pricing: ₹42k / kW turnkey", {"size": 8.9, "color": DARK_MUTED}),
            ("Deal Title: “Nova Textile — SolarGrid EPC Plan”", {"size": 9.3, "color": WHITE, "bold": True}),
            ("Coach Opener & Proof: Asks roof capacity, DISCOM net-metering & quotes peer textile rooftop payback — 0 occurrences of “Mera” across plan, coach, prep & CRM APIs.", {"size": 9.0, "color": DARK_MUTED}),
        ],
        spacing=1.18,
        space_after=4,
    )

    add_text(s, Inches(7.30), Inches(5.10), Inches(5.13), Inches(0.26), "3-Step First-Run Onboarding Wizard (Skippable)", size=11.5, bold=True, color=INK)
    onb_steps = [
        ("1. What do you sell?", "Pick a template card or customize product"),
        ("2. Add first prospect", "Create your first contact & company"),
        ("3. Record debrief", "Guided 30s voice debrief into live CRM"),
    ]
    for i, (st, sd) in enumerate(onb_steps):
        ox = Inches(7.30 + i * 1.74)
        add_rect(s, ox, Inches(5.42), Inches(1.64), Inches(1.12), fill=SOFT, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.10)
        add_text(s, ox + Inches(0.08), Inches(5.50), Inches(1.48), Inches(0.36), st, size=9.2, color=BLUE, bold=True, align=PP_ALIGN.CENTER, spacing=1.08)
        add_text(s, ox + Inches(0.08), Inches(5.90), Inches(1.48), Inches(0.56), sd, size=8.3, color=MUTED, align=PP_ALIGN.CENTER, spacing=1.10)

    add_footer(s, 4)


def slide_05_team_access_isolation(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "04",
        "Team, Access & Tenant Isolation",
        "Role-based workspaces, invite links & strict 404 tenant isolation",
        "Email + password accounts, HttpOnly session cookies, RBAC checks, and workspace_id scoping across every REST route and WebSocket.",
    )

    # Left: Role matrix table + Invite / Signup flow
    add_text(s, Inches(0.65), Inches(1.98), Inches(6.05), Inches(0.28), "Workspace Role Matrix (owner / manager / rep)", size=12.8, bold=True)
    role_rows = [
        ["Capability / Endpoint", "Owner", "Manager", "Rep"],
        ["Voice debrief, AI Coach, Pipeline & CRM", "✓", "✓", "✓"],
        ["Google Calendar OAuth & .ics export", "✓", "✓", "✓"],
        ["Edit Product Profile & apply templates", "✓", "✓", "Read-only"],
        ["Create, view & revoke team invites", "✓", "✓", "✗ (403)"],
        ["Manage members & change roles", "✓", "✗ (403)", "✗ (403)"],
        ["Workspace-scoped DELETE actions", "Scoped", "Scoped", "Scoped"],
    ]
    add_table(
        s,
        Inches(0.65),
        Inches(2.30),
        Inches(6.05),
        Inches(2.86),
        role_rows,
        col_widths=[3.15, 0.92, 1.00, 0.98],
        header_fill=INK,
        size=9.2,
        header_size=9.3,
    )

    # Bottom-left card: Accounts & Invites
    add_card(s, Inches(0.65), Inches(5.32), Inches(6.05), Inches(1.40), fill=WHITE, line=LINE, accent_bar=BLUE)
    add_text(s, Inches(0.88), Inches(5.46), Inches(5.60), Inches(0.26), "Accounts, Team Invites & Legacy Demo Adoption", size=11.8, bold=True)
    add_bullets(
        s,
        Inches(0.88),
        Inches(5.76),
        Inches(5.60),
        Inches(0.90),
        [
            ("Invite Links:", "POST /api/workspace/invites generates a 7-day hashed token link (/invite/{token}) to onboard teammates into a role."),
            ("Seamless Bootstrap:", "First signup adopts existing demo data; /api/me hydrates user, role, workspace & product profile."),
        ],
        size=9.3,
        dot_color=BLUE,
        gap=4,
    )

    # Right: Security & Isolation Card
    add_card(s, Inches(6.95), Inches(2.00), Inches(5.73), Inches(4.72), fill=WHITE, line=LINE, accent_bar=ACCENT)
    add_pill(s, Inches(7.20), Inches(2.20), "AUTH MIDDLEWARE & ISOLATION (APP/AUTH.PY)", fill=ACCENT_SOFT, fg=ACCENT, size=8.5, h_in=0.24)
    add_text(s, Inches(7.20), Inches(2.54), Inches(5.25), Inches(0.32), "Privacy, Session Security & Hard Isolation", size=14.5, bold=True)
    add_bullets(
        s,
        Inches(7.20),
        Inches(2.94),
        Inches(5.25),
        Inches(3.66),
        [
            ("Default-Deny Auth Middleware:", "Protects every /api/* route except signup, login, logout, health, Google OAuth callback & invite accept."),
            ("WebSocket Session Guard:", "WS /ws/stt checks the gv_session HttpOnly cookie on handshake before opening Sarvam Realtime."),
            ("Cryptographic Hygiene:", "Passwords hashed with scrypt + 16-byte random salt; session & invite tokens stored SHA-256 hashed; Google OAuth tokens Fernet-encrypted at rest."),
            ("Strict Workspace Isolation (404):", "All 11 CRM/AI tables + product_profiles are scoped by workspace_id; cross-tenant resource IDs return 404 (verified in test_isolation.py)."),
            ("Scoped Writes & Portability:", "DELETE endpoints verify workspace ownership; RFC 5545 .ics export ships today with workspace CSV export next on the roadmap."),
        ],
        size=9.7,
        dot_color=ACCENT,
        gap=7,
    )

    add_footer(s, 5)


def slide_06_integrations(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "05",
        "Calendar & Workflow Integrations",
        "Google Calendar OAuth auto-push with zero-setup .ics fallback",
        "Every meeting booked via deal confirmation, manual scheduler, or voice coach pushes straight to the rep's Google Calendar.",
    )

    # Top flow diagram: Confirm deal -> Meeting created -> Auto-push -> Rep's Google Calendar
    flow_steps = [
        ("1. Confirm / Book", "Confirm plan, /api/meetings\nor /api/coach/*/schedule", SOFT, INK),
        ("2. Meeting Created", "Saved in workspace-scoped\nevents + activities tables", BLUE_SOFT, BLUE),
        ("3. Auto-Push (gcal.py)", "Fernet token decrypt + refresh\n→ Google Calendar API", AMBER_SOFT, AMBER),
        ("4. Rep's Calendar", "google_event_id & link saved\n+ one-click .ics fallback", ACCENT_SOFT, ACCENT),
    ]
    bw = Inches(2.74)
    for i, (ft, fsub, ffill, fcol) in enumerate(flow_steps):
        fx = Inches(0.65 + i * 3.10)
        add_flow_box(s, fx, Inches(2.04), bw, Inches(1.12), ft, fsub, fill=ffill, line=LINE, title_color=fcol, title_size=11.5, sub_size=9.4)
        if i < 3:
            add_arrow_right(s, fx + bw + Inches(0.05), Inches(2.49), Inches(0.26), Inches(0.20), color=ACCENT)

    # Bottom-left card: Google Calendar OAuth details
    add_card(s, Inches(0.65), Inches(3.38), Inches(5.95), Inches(3.34), fill=WHITE, line=LINE, accent_bar=BLUE)
    add_pill(s, Inches(0.90), Inches(3.58), "APP/GCAL.PY  ·  OAUTH 2.0 + FERNET", fill=BLUE_SOFT, fg=BLUE, size=8.5, h_in=0.24)
    add_text(s, Inches(0.90), Inches(3.92), Inches(5.45), Inches(0.32), "Automated Google Calendar Sync", size=14.5, bold=True)
    add_bullets(
        s,
        Inches(0.90),
        Inches(4.30),
        Inches(5.45),
        Inches(2.30),
        [
            ("One-Click Connect in Settings:", "OAuth connect/callback with CSRF state nonces (google_oauth_states) and clean disconnect."),
            ("Encrypted at Rest:", "Access & refresh tokens encrypted via cryptography.fernet in google_calendar_accounts; auto-refreshes before expiry."),
            ("Stored Event Link & Catch-Up Sync:", "Saves google_event_id & google_html_link on events; POST /api/integrations/google/sync pushes unsynced upcoming meetings."),
            ("Non-Blocking Reliability:", "If Google is disconnected or rate-limited, CRM meeting write succeeds and logs google_sync_error."),
        ],
        size=9.5,
        dot_color=BLUE,
        gap=5.5,
    )

    # Bottom-right card: .ics fallback & rep value
    add_card(s, Inches(6.82), Inches(3.38), Inches(5.86), Inches(3.34), fill=WHITE, line=LINE, accent_bar=ACCENT)
    add_pill(s, Inches(7.07), Inches(3.58), "ZERO-ACCOUNT FALLBACK  ·  RFC 5545", fill=ACCENT_SOFT, fg=ACCENT, size=8.5, h_in=0.24)
    add_text(s, Inches(7.07), Inches(3.92), Inches(5.36), Inches(0.32), ".ics Download Fallback & Daily Rep Flow", size=14.5, bold=True)
    add_bullets(
        s,
        Inches(7.07),
        Inches(4.30),
        Inches(5.36),
        Inches(1.50),
        [
            ("Universal .ics Export:", "GET /api/events/{id}/ics emits RFC 5545 iCalendar files (UTC timestamps, CRLF folding) — works on Apple Calendar & Outlook with zero OAuth setup."),
            ("Single-Loop Field Productivity:", "30s voice debrief → structured deal, note, task, ML score & synced calendar event without switching apps."),
        ],
        size=9.6,
        dot_color=ACCENT,
        gap=6,
    )

    # Example strip inside right card
    add_rect(s, Inches(7.07), Inches(5.74), Inches(5.36), Inches(0.78), fill=DARK, line=DARK_LINE, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.10)
    add_text(
        s,
        Inches(7.24),
        Inches(5.82),
        Inches(5.02),
        Inches(0.64),
        [
            ("NEXT INTEGRATIONS ON ROADMAP", {"size": 8.4, "color": ACCENT_BRIGHT, "bold": True}),
            ("Bulk CSV lead import/export · Outbound signed webhooks · Two-way Zoho CRM & HubSpot sync.", {"size": 9.3, "color": WHITE}),
        ],
        spacing=1.18,
        space_after=2,
    )

    add_footer(s, 6)


def slide_07_architecture(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "06",
        "Technical Architecture",
        "Layered multi-tenant stack: SPA to Auth, Voice AI, GCal & ML",
        "FastAPI AuthMiddleware enforces HttpOnly sessions & workspace isolation across every module — with graceful offline fallbacks.",
    )

    # Layer 1: Client
    add_card(s, Inches(0.65), Inches(2.00), Inches(12.03), Inches(1.05), fill=WHITE, line=LINE)
    add_pill(s, Inches(0.85), Inches(2.14), "CLIENT LAYER", fill=ACCENT_SOFT, fg=ACCENT, size=8.5, h_in=0.24)
    add_text(s, Inches(0.85), Inches(2.44), Inches(2.4), Inches(0.52), "Vanilla HTML/CSS/JS SPA\n/login · /signup · /invite", size=10.2, bold=True)
    client_boxes = [
        ("4-Tab UI + Onboarding", "Home · AI Agent · Pipeline · CRM"),
        ("Settings & Profile UI", "4 templates · Team · GCal OAuth"),
        ("AudioWorklet Mic", "16 kHz mono Int16 PCM (~160 ms)"),
        ("Visualizer & Fallback", "28-bar + 132px Orb · Web Speech"),
    ]
    for i, (t, sub) in enumerate(client_boxes):
        add_flow_box(s, Inches(3.40 + i * 2.30), Inches(2.12), Inches(2.16), Inches(0.80), t, sub, fill=SOFT, line=LINE, title_size=10.8, sub_size=8.9)

    # Layer 2: Auth Middleware & FastAPI
    add_card(s, Inches(0.65), Inches(3.22), Inches(12.03), Inches(1.22), fill=WHITE, line=LINE)
    add_pill(s, Inches(0.85), Inches(3.36), "AUTH & FASTAPI API", fill=BLUE_SOFT, fg=BLUE, size=8.5, h_in=0.24)
    add_text(s, Inches(0.85), Inches(3.66), Inches(2.4), Inches(0.68), "AuthMiddleware (gv_session)\nRBAC + workspace_id\napp/main.py (REST + WS)", size=10.0, bold=True)
    api_boxes = [
        ("auth.py & profile.py", "scrypt, invites, roles\n4 templates & profile API"),
        ("coach.py & planner.py", "11-slot profile-aware AI\nFuzzy match + auto-sync"),
        ("live_stt.py & tts.py", "Auth WS /ws/stt NoiseGate\nSentence-streamed MP3"),
        ("crm.py, prep & gcal.py", "Scoped ACID CRUD\nOAuth push + .ics export"),
    ]
    for i, (t, sub) in enumerate(api_boxes):
        add_flow_box(s, Inches(3.40 + i * 2.30), Inches(3.36), Inches(2.16), Inches(0.94), t, sub, fill=BLUE_SOFT, line=LINE, title_color=BLUE, title_size=10.6, sub_size=8.9)

    # Layer 3: AI & ML Engines
    add_card(s, Inches(0.65), Inches(4.60), Inches(12.03), Inches(1.12), fill=WHITE, line=LINE)
    add_pill(s, Inches(0.85), Inches(4.74), "AI / ML ENGINES", fill=AMBER_SOFT, fg=AMBER, size=8.5, h_in=0.24)
    add_text(s, Inches(0.85), Inches(5.04), Inches(2.4), Inches(0.58), "Provider-Agnostic AI\nWith Deterministic\nOffline Fallbacks", size=10.2, bold=True)
    ai_boxes = [
        ("Sarvam AI Voice", "Saaras v4 STT (en-IN/hi-IN)\nBulbul v4 Flash TTS"),
        ("OpenAI-Compat LLM", "DeepSeek / OpenAI / Groq\n→ Local Rules Fallback"),
        ("scikit-learn GBDT", "app/model.joblib (300 deals)\n0.81 AUC + Top-3 Drivers"),
        ("Apollo & Google API", "30d Cache → mock-apollo\nGCal OAuth + .ics"),
    ]
    for i, (t, sub) in enumerate(ai_boxes):
        add_flow_box(s, Inches(3.40 + i * 2.30), Inches(4.72), Inches(2.16), Inches(0.88), t, sub, fill=AMBER_SOFT, line=LINE, title_color=AMBER, title_size=10.8, sub_size=8.9)

    # Layer 4: Persistence & Infra
    add_card(s, Inches(0.65), Inches(5.88), Inches(12.03), Inches(0.84), fill=DARK, line=DARK_LINE)
    add_pill(s, Inches(0.85), Inches(6.16), "DATA & CLOUD", fill=DARK_CARD, fg=ACCENT_BRIGHT, size=8.5, h_in=0.26)
    add_text(
        s,
        Inches(2.55),
        Inches(6.02),
        Inches(9.9),
        Inches(0.60),
        [
            ("SQLite WAL (19 Tables, workspace_id indexed) + Fernet Encryption  ·  Cloud Run & Oracle VPS", {"size": 10.8, "color": WHITE, "bold": True}),
            ("Transactional ACID writes · Idempotent synced_state receipts · Auto-migrated schema · Postgres 16 ready next", {"size": 9.3, "color": DARK_MUTED}),
        ],
        spacing=1.22,
        space_after=3,
    )

    add_footer(s, 7)


def slide_08_voice_pipeline(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "07",
        "Real-Time Voice AI Pipeline",
        "Noise-robust Indian-English voice with 250 ms smart turn flush",
        "Engineered in app/live_stt.py, app/coach.py, app/llm.py & static/app.js so room noise, fillers, and echo never stall calls.",
    )

    # Top horizontal pipeline diagram
    stages = [
        ("1. Auth Mic Stream", "Cookie-gated WS /ws/stt\n16 kHz PCM16 (160 ms)", SOFT, INK, 10.8),
        ("2. NoiseGate + VAD", "Adaptive dBFS PCM gate\nSaaras v4 (endpointing=vad)", BLUE_SOFT, BLUE, 10.6),
        ("3. Smart Turn Flush", "250 ms fast / 900 ms merge\n2.2 s max hold · new-words defer", AMBER_SOFT, AMBER, 10.2),
        ("4. Echo & Clean Turn", "≥85% TTS echo guard\nclean_transcript + 11 slots", ACCENT_SOFT, ACCENT, 10.3),
        ("5. Streaming Reply/TTS", "SSE reply/stream + MP3\nBulbul v4 Flash preload", ACCENT_SOFT, ACCENT, 10.2),
    ]
    for i, (st, ssub, sf, sc, tsz) in enumerate(stages):
        sx = Inches(0.65 + i * 2.46)
        add_flow_box(s, sx, Inches(2.02), Inches(2.18), Inches(1.08), st, ssub, fill=sf, line=LINE, title_color=sc, title_size=tsz, sub_size=9.0)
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
                "Complete sentences (. ? ! । or ≥6 words, no trailing conjunction) flush in 250 ms (TURN_FAST_FLUSH_MS); continuing clauses use 900 ms (TURN_MERGE_MS), hard-capped at 2.2 s (TURN_MAX_HOLD_MS). Partials defer only on new words.",
            ),
            (
                "Noise-Robust VAD (LIVE_STT_*):",
                "Sarvam Saaras v4 (endpointing=vad) tuned to threshold=0.55, min_speech_duration_ms=350, prefix_padding_ms=300, silence_duration_ms=450 (all env-tunable).",
            ),
            (
                "Server NoiseGate (app/live_stt.py):",
                "Per-160 ms PCM RMS in dBFS; adaptive floor (-50 dBFS, 5% EMA, ≥ -70 dBFS) + 8 dB margin + 500 ms hangover; sub-threshold frames become silence so VAD never starves.",
            ),
            (
                "Measured Noise Benchmark:",
                "18.9 s speech sample + 7 s pink noise → final emitted 6 s before noise ended (~1 s after speech stopped).",
            ),
        ],
        size=9.2,
        gap=4.5,
    )

    add_card(s, Inches(6.83), Inches(3.26), Inches(5.85), Inches(3.46), fill=WHITE, line=LINE, accent_bar=BLUE)
    add_text(s, Inches(7.06), Inches(3.44), Inches(5.40), Inches(0.28), "Echo Guard, Streaming Reply & Fallback Chain", size=13.5, bold=True)
    add_bullets(
        s,
        Inches(7.06),
        Inches(3.78),
        Inches(5.40),
        Inches(1.26),
        [
            (
                "Echo Guard & Filler Strip:",
                "Ignores rep turns echoing coach TTS (≥85% token overlap); clean_transcript() strips fillers (uh/um/hmm), stutters & duplicate sentences before CRM sync.",
            ),
            (
                "Streaming Reply & Barge-In:",
                "POST /api/coach/{id}/reply/stream streams coach text directly into sentence-split Bulbul v4 Flash TTS; barge-in requires ≥2 new words in 700 ms.",
            ),
        ],
        size=9.2,
        dot_color=BLUE,
        gap=4.5,
    )
    fb_rows = [
        ["Capability", "Primary Engine", "Automatic Fallback"],
        ["Live Call STT", "Sarvam Realtime WS (saaras:v4)", "saaras:v3-realtime → upload mode"],
        ["Upload STT", "Sarvam Saaras v4 (+25s ffmpeg)", "Groq / OpenAI Whisper → Web Speech"],
        ["Coach TTS", "Sarvam Bulbul v4 Flash (MP3)", "Live text captions & chat bubbles"],
    ]
    add_table(s, Inches(7.06), Inches(5.10), Inches(5.40), Inches(1.48), fb_rows, col_widths=[1.3, 1.95, 2.15], header_fill=BLUE, size=9.0, header_size=9.0)

    add_footer(s, 8)


def slide_09_extraction_and_safety(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "08",
        "AI Extraction & Safe CRM Commits",
        "Profile-aware 11-slot intelligence & idempotent workspace sync",
        "Combines workspace-scoped account resolution, product-profile prompts, question dedupe, human tone guardrails & ACID SQLite commits.",
    )

    # Left card: Account resolution, 11 slots, dedupe & profile-aware tone
    add_card(s, Inches(0.65), Inches(2.05), Inches(5.92), Inches(4.65), fill=WHITE, line=LINE, accent_bar=ACCENT)
    add_pill(s, Inches(0.90), Inches(2.25), "APP/COACH.PY · APP/LLM.PY · APP/PROFILE.PY", fill=ACCENT_SOFT, fg=ACCENT, size=8.5, h_in=0.24)
    add_text(s, Inches(0.90), Inches(2.58), Inches(5.42), Inches(0.32), "Scoped Resolution, 11 Slots & Profile Prompts", size=14.5, bold=True)
    add_bullets(
        s,
        Inches(0.90),
        Inches(2.96),
        Inches(5.42),
        Inches(3.60),
        [
            (
                "Scoped Multi-Turn Resolution:",
                "Fuzzy-matches accounts inside the active workspace ('metalab solutions' ≈ 'meta labs solutions'), strips honorifics & fillers, and auto-creates prospect + deal when new.",
            ),
            (
                "11-Slot Schema & Rate Rule:",
                "Tracks decision_maker, budget, timeline, competitor, pain, next_step, industry, amount, stage, role & employees — unit rates stay in budget until a total value is stated.",
            ),
            (
                "Dynamic Product-Profile Context:",
                "Injects workspace product_name, pricing_model, value_props, competitors & discovery questions into LLM + local rule fallbacks.",
            ),
            (
                "Question Dedupe & Human Tone:",
                "asked_slots skips any unanswered slot after 2 asks; bans robotic 'Noted/Got it' openers and never repeats its previous reply.",
            ),
        ],
        size=9.5,
        gap=6,
    )

    # Right card: AI Agent auto-sync commit path
    add_card(s, Inches(6.80), Inches(2.05), Inches(5.88), Inches(4.65), fill=WHITE, line=LINE, accent_bar=AMBER)
    add_pill(s, Inches(7.05), Inches(2.25), "SYNC_TO_CRM & APP/COACH.PY — ACID WRITES", fill=AMBER_SOFT, fg=AMBER, size=8.5, h_in=0.24)
    add_text(s, Inches(7.05), Inches(2.58), Inches(5.38), Inches(0.32), "Workspace Auto-Sync & Safe CRM Commits", size=14.5, bold=True)

    tx_steps = [
        (
            "1 · Echo Guard, Clean Transcript & Dedupe",
            "Drops rep turns echoing coach TTS (≥85% overlap); clean_transcript() strips fillers & stutters; asked_slots skips unanswered slots after 2 asks.",
        ),
        (
            "2 · Workspace-Scoped Account & Prospect Link",
            "Matches accounts strictly within workspace_id or creates a new prospect & profile-titled deal (even when no company is named yet).",
        ),
        (
            "3 · Full Structured Auto CRM Sync + Calendar",
            "sync_to_crm() writes structured note, deal, follow-up task & GBDT score; booked meetings automatically push to Google Calendar.",
        ),
        (
            "4 · Idempotent synced_state Upserts",
            "Persists synced_state (note_id, activity_id, deal_id, slots) in ACID SQLite transactions so re-syncs update records in place with zero duplicates.",
        ),
    ]
    for i, (tt, tb) in enumerate(tx_steps):
        ty = Inches(2.98 + i * 0.90)
        add_rect(s, Inches(7.05), ty, Inches(5.38), Inches(0.81), fill=SOFT, shape=MSO_SHAPE.ROUNDED_RECTANGLE, radius=0.10)
        add_text(s, Inches(7.20), ty + Inches(0.06), Inches(5.08), Inches(0.22), tt, size=10.4, color=INK, bold=True)
        add_text(s, Inches(7.20), ty + Inches(0.28), Inches(5.08), Inches(0.49), tb, size=9.0, color=MUTED, spacing=1.10)

    add_footer(s, 9)


def slide_10_ml_and_coach(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "09",
        "ML Conversion Scoring & Coach Intelligence",
        "Explainable GBDT win prediction + profile-aware sales playbooks",
        "Combines scikit-learn supervised learning (app/predict.py) with workspace-scoped peer proof & 11-slot coaching (app/coach.py).",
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
            ("10-Feature Vector:", "employees, industry (8 sectors), seniority (5 levels), amount (INR), stage_at_capture, competitor, touches, reply_latency_hours, decision_maker, source."),
            ("Explainable Top-3 Drivers:", "Perturbation-based feature impact highlights exact factors lifting or dragging deal odds."),
            ("Workspace-Scoped Similar Wins:", "Tier A Hot (≥65%), Tier B Warm (35–64%), Tier C Cold (<35%) + tenant-isolated won peers (zero cross-tenant leakage)."),
            ("Resilient Fallback:", "Loaded from app/model.joblib with mtime caching; falls back cleanly to calibrated heuristics if absent."),
        ],
        size=10.1,
        gap=6.5,
    )

    # Right: Deterministic Sales Coach Rules
    add_card(s, Inches(6.95), Inches(2.05), Inches(5.73), Inches(4.65), fill=WHITE, line=LINE, accent_bar=BLUE)
    add_pill(s, Inches(7.20), Inches(2.26), "DETERMINISTIC SALES COACH", fill=BLUE_SOFT, fg=BLUE, size=8.5, h_in=0.24)
    add_text(s, Inches(7.20), Inches(2.60), Inches(5.25), Inches(0.34), "11-Slot Priority, Proof & IST Call Rules", size=14.5, bold=True)
    add_bullets(
        s,
        Inches(7.20),
        Inches(3.00),
        Inches(5.25),
        Inches(3.56),
        [
            ("11 Slots & Priority Order:", "Asks 1 missing gap at a time: customer → decision_maker → budget → amount → employees → timeline → competitor → pain → next_step (using workspace custom prompts)."),
            ("Ask-Count Skip Rule (asked_slots):", "Never re-asks filled slots; skips unanswered slots after 2 asks and blocks duplicate session questions."),
            ("Workspace + Profile Proof:", "Blends same-industry won CRM deals in the tenant (won > negotiation > proposal) with configured product_profiles.proof_points."),
            ("IST Best-Time Windows:", "touches ≥ 4 → Today/Tomorrow 10:30–12:00 IST; latency ≥ 20h → 09:30–11:00 IST; retail/trading → Tue–Fri 15:00–17:00 IST; owners → Tue–Thu 11:00–13:00 IST."),
            ("Live Score Delta & Auto-Sync:", "Re-scores GBDT odds (▲ / ▼) per turn, separates private notes, and syncs updates via synced_state."),
        ],
        size=9.5,
        dot_color=BLUE,
        gap=5.5,
    )

    add_footer(s, 10)


def slide_11_data_and_apis(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "10",
        "Database Schema & API Surface",
        "19 SQLite WAL tables (workspace-scoped) & REST + WebSocket API",
        "Idempotent schema migrations in app/db.py index workspace_id on all domain tables; AuthMiddleware guards every private endpoint.",
    )

    # Left: Database Schema Table
    add_text(s, Inches(0.65), Inches(1.98), Inches(5.88), Inches(0.30), "SQLite Data Model (19 Tables · WAL · workspace_id)", size=12.4, bold=True)
    db_rows = [
        ["Domain", "Tables", "Key Stored Data"],
        ["Auth & Tenants", "workspaces, users, memberships, sessions, invites", "Plan/trial metadata, scrypt hashes, 3 roles, hashed sessions & invite tokens"],
        ["Product Config", "product_profiles", "Per-workspace template_slug, product_name, crm_label, pricing, competitors & proof"],
        ["Core CRM", "customers, deals, notes, activities, events", "Workspace-scoped accounts, INR pipeline, tasks & google_event_id / link"],
        ["Voice & Coach", "plans, coach_sessions, coach_messages", "Draft plans, 11-slot JSON, asked_slots & idempotent synced_state"],
        ["ML & GCal", "predictions, prep_briefs, enrichments, google_calendar_accounts, google_oauth_states", "GBDT drivers, briefs, 30d Apollo cache & Fernet-encrypted OAuth tokens"],
    ]
    add_table(s, Inches(0.65), Inches(2.32), Inches(5.88), Inches(4.36), db_rows, col_widths=[1.12, 1.88, 2.88], header_fill=INK, size=8.6, header_size=9.0)

    # Right: API Endpoints Table
    add_text(s, Inches(6.75), Inches(1.98), Inches(5.93), Inches(0.30), "FastAPI Endpoints (Auth-Guarded REST + WS)", size=12.4, bold=True)
    api_rows = [
        ["Method & Route", "Purpose"],
        ["POST /api/auth/* & GET /api/me", "Signup, login, logout, HttpOnly cookie & workspace context"],
        ["GET/PATCH/POST /api/workspace/*", "Members, roles, invites & /api/invites/{token}/accept"],
        ["GET/PUT /api/profile & /templates", "Workspace product profile editor & 4 vertical presets"],
        ["GET/POST /api/integrations/google/*", "GCal OAuth connect/callback/sync + /events/{id}/ics"],
        ["WS /ws/stt", "Cookie-auth PCM16 NoiseGate + TurnAggregator → Sarvam"],
        ["POST /api/coach/*", "start, reply, reply/stream, voice, schedule, save-note, sync-crm"],
        ["POST /api/note, /voice & /plans/*", "Capture → draft plan → atomic confirm/cancel/prep"],
        ["GET/POST /api/deals/* & /dashboard", "Scoped pipeline, GBDT re-score, call prep & CRM overview"],
        ["GET /api/tts/stream & /api/health", "Chunked Bulbul v4 Flash MP3 & active engine diagnostics"],
    ]
    add_table(s, Inches(6.75), Inches(2.32), Inches(5.93), Inches(4.36), api_rows, col_widths=[2.65, 3.28], header_fill=ACCENT, size=8.8, header_size=9.1)

    add_footer(s, 11)


def slide_12_metrics_qa(prs: Presentation):
    s = blank_slide(prs, BG)
    add_header(
        s,
        "11",
        "Deployment, Metrics & Verification",
        "Live HTTPS deployments verified by 138+ automated pytest tests",
        "Production Cloud Run & Oracle VPS deployments backed by latency benchmarks, cross-tenant isolation tests & zero-network CI suites.",
    )

    cards = [
        (
            "Dual Live Deployments",
            ACCENT,
            ACCENT_SOFT,
            "CLOUD RUN + ORACLE VPS",
            [
                ("Google Cloud Run (asia-southeast1):", f"{LIVE_URL} — Python 3.13 buildless runtime with pysqlite3-binary."),
                ("Oracle VPS (Docker + Caddy TLS):", f"{VPS_URL} — persistent SQLite WAL volume behind automatic HTTPS & WS proxy."),
                ("Zero-Config Container:", "Dockerfile pre-builds ML model, bundles ffmpeg for >30s audio & runs idempotent schema migrations."),
                ("Secret Hygiene:", ".env* excluded from git/cloud; Fernet encryption for OAuth tokens; keys never exposed by /api/health."),
            ],
        ),
        (
            "Measured Latency & ML",
            BLUE,
            BLUE_SOFT,
            "VOICE & MODEL METRICS",
            [
                ("250 ms Fast Turn Flush:", "Complete rep sentences flush in 250 ms; clause merge 900 ms; 2.2 s hard max hold."),
                ("~1 s Noise-Gated Endpoint:", "18.9 s speech + 7 s pink noise → final emitted 6 s before noise stopped."),
                ("0.809 ROC-AUC GBDT Model:", "75.3% accuracy across 300 training deals & 10 features with top-3 explainable drivers."),
                ("~85% Less Mobile Typing:", "30-second voice debrief replaces ~4 min of manual CRM entry with idempotent updates."),
            ],
        ),
        (
            "138+ Automated Tests",
            AMBER,
            AMBER_SOFT,
            "138+ PYTEST CASES · 18 SUITES",
            [
                ("Multi-Tenant & Auth Suites:", "test_auth.py (signup, login, scrypt, roles, invites, WS auth) & test_isolation.py (cross-tenant 404 on every table)."),
                ("Product & Calendar Suites:", "test_product_profile.py (4 templates + zero 'Mera' regression) & test_gcal.py (OAuth, Fernet, sync & .ics)."),
                ("Voice, Coach & ML Suites:", "NoiseGate, turn flush, natural turn, transcript clean, crisp replies, live STT, smart coach & GBDT."),
                ("Zero-Network Deterministic:", "Fake clocks, mocked transports & tmp_path DBs + scripts/live_check.py live audio probe."),
            ],
        ),
    ]

    cw = Inches(3.84)
    gap = Inches(0.255)
    for i, (title, col, soft, badge, pts) in enumerate(cards):
        cx = Inches(0.65) + i * (cw + gap)
        add_card(s, cx, Inches(2.05), cw, Inches(4.65), fill=WHITE, line=LINE, accent_bar=col)
        add_pill(s, cx + Inches(0.20), Inches(2.26), badge, fill=soft, fg=col, size=8.4, h_in=0.24)
        add_text(s, cx + Inches(0.20), Inches(2.60), cw - Inches(0.40), Inches(0.36), title, size=13.8, bold=True)
        add_bullets(s, cx + Inches(0.20), Inches(3.02), cw - Inches(0.40), Inches(3.54), pts, size=9.4, dot_color=col, gap=6.5)

    add_footer(s, 12)


def slide_13_pricing_economics_roadmap(prs: Presentation):
    s = blank_slide(prs, DARK)
    add_rect(s, Inches(0.0), Inches(0.0), Inches(0.18), H, fill=ACCENT)
    add_header(
        s,
        "12",
        "Pricing, Unit Economics & Roadmap",
        "SaaS pricing for Indian B2B sales teams — 75–88% gross margin",
        "14-day free trial (3 seats, no card required) · Annual billing 20% off · GST extra · Razorpay online billing planned next.",
        on_dark=True,
    )

    # Top row: 3 Pricing Tier Cards
    tiers = [
        (
            "STARTER",
            "₹999",
            "/ seat / mo  (₹799 annual)",
            "1–5 seats · Solo & small teams",
            "100 captures · 120m live STT · 1 profile · Built-in CRM · Google Calendar & .ics",
            DARK_LINE,
            DARK_MUTED,
        ),
        (
            "GROWTH  ·  RECOMMENDED",
            "₹1,999",
            "/ seat / mo  (₹1,599 annual)",
            "3–25 seats · Scaling field teams",
            "300 captures · 360m live STT · Live Apollo · Custom templates · Manager rollups",
            ACCENT,
            ACCENT_BRIGHT,
        ),
        (
            "SCALE",
            "₹3,499",
            "/ seat / mo  (₹2,799 annual)",
            "5+ seats · Multi-region sales orgs",
            "750 captures · 750m live STT · Priority support · External CRM sync & custom ML (planned)",
            DARK_LINE,
            DARK_MUTED,
        ),
    ]
    tw = Inches(3.84)
    tgap = Inches(0.255)
    for i, (badge, price, sub_p, seats, feats, border_col, badge_fg) in enumerate(tiers):
        tx = Inches(0.65) + i * (tw + tgap)
        ty = Inches(1.98)
        th = Inches(1.92)
        add_card(s, tx, ty, tw, th, fill=DARK_CARD, line=border_col)
        if i == 1:
            add_rect(s, tx + Inches(0.18), ty + Inches(0.02), tw - Inches(0.36), Inches(0.05), fill=ACCENT)
        add_pill(s, tx + Inches(0.20), ty + Inches(0.18), badge, fill=DARK, fg=badge_fg, size=8.2, h_in=0.23)
        add_text(s, tx + Inches(0.20), ty + Inches(0.48), Inches(1.55), Inches(0.42), price, size=22.5, color=WHITE, bold=True)
        sub_offset = Inches(1.16) if i == 0 else Inches(1.54)
        add_text(s, tx + sub_offset, ty + Inches(0.60), tw - sub_offset - Inches(0.16), Inches(0.28), sub_p, size=8.8, color=ACCENT_BRIGHT if i == 1 else DARK_MUTED)
        add_text(s, tx + Inches(0.20), ty + Inches(0.95), tw - Inches(0.40), Inches(0.24), seats, size=9.6, color=WHITE, bold=True)
        add_text(s, tx + Inches(0.20), ty + Inches(1.22), tw - Inches(0.40), Inches(0.62), feats, size=8.8, color=DARK_MUTED, spacing=1.18)

    # Bottom-left: Unit Economics card
    add_card(s, Inches(0.65), Inches(4.08), Inches(5.78), Inches(2.60), fill=DARK_CARD, line=DARK_LINE)
    add_pill(s, Inches(0.88), Inches(4.26), "UNIT ECONOMICS  ·  SUB-₹2 / CALL", fill=DARK, fg=ACCENT_BRIGHT, size=8.5, h_in=0.24)
    add_text(s, Inches(0.88), Inches(4.58), Inches(5.32), Inches(0.28), "Blended AI COGS vs SaaS Gross Margin", size=13.5, color=WHITE, bold=True)
    econ_items = [
        ("Sarvam Saaras v4 STT:", "₹0.49/min (~₹0.25 per 30s debrief)"),
        ("Sarvam Bulbul v4 Flash TTS:", "₹2.00/1k chars (~₹0.40 per coached call)"),
        ("DeepSeek LLM:", "< ₹0.15/turn → ~₹1–₹2 blended cost per meeting"),
        ("SaaS Gross Margin:", "75.6%–88.3% typical (49%–77% worst-case at 100% quota)"),
    ]
    add_bullets(s, Inches(0.88), Inches(4.92), Inches(5.32), Inches(1.66), econ_items, size=9.4, color=WHITE, dot_color=ACCENT_BRIGHT, gap=5)

    # Bottom-right: Roadmap card
    add_card(s, Inches(6.62), Inches(4.08), Inches(6.06), Inches(2.60), fill=DARK_CARD, line=DARK_LINE)
    add_pill(s, Inches(6.85), Inches(4.26), "PRODUCT ROADMAP (NEXT MILESTONES)", fill=DARK, fg=ACCENT_BRIGHT, size=8.5, h_in=0.24)
    add_text(s, Inches(6.85), Inches(4.58), Inches(5.60), Inches(0.28), "What Ships Next After Core Multi-Tenant Launch", size=13.5, color=WHITE, bold=True)
    road_items = [
        ("CSV Import & Export:", "Bulk lead upload with column mapping & scoped CSV exports."),
        ("Usage Caps per Plan:", "Pooled workspace metering (80% soft warning / 100% hard cap)."),
        ("Razorpay Billing (Planned):", "Subscriptions, UPI AutoPay, GST invoices & trial dunning."),
        ("External CRM Sync & Postgres:", "Two-way Zoho / HubSpot connectors + PostgreSQL 16 migration."),
    ]
    add_bullets(s, Inches(6.85), Inches(4.92), Inches(5.60), Inches(1.66), road_items, size=9.4, color=WHITE, dot_color=ACCENT_BRIGHT, gap=5)

    add_footer(s, 13, on_dark=True)


def build():
    prs = Presentation()
    prs.slide_width = W
    prs.slide_height = H

    slide_01_cover(prs)
    slide_02_problem(prs)
    slide_03_product_overview(prs)
    slide_04_product_profile(prs)
    slide_05_team_access_isolation(prs)
    slide_06_integrations(prs)
    slide_07_architecture(prs)
    slide_08_voice_pipeline(prs)
    slide_09_extraction_and_safety(prs)
    slide_10_ml_and_coach(prs)
    slide_11_data_and_apis(prs)
    slide_12_metrics_qa(prs)
    slide_13_pricing_economics_roadmap(prs)

    prs.save(str(OUT_PPTX))
    print(f"Saved {OUT_PPTX} ({len(prs.slides)} slides, {OUT_PPTX.stat().st_size:,} bytes)")


if __name__ == "__main__":
    build()
