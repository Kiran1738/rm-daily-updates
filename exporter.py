"""
Snapshot Generator (PNG + Excel), Theme-Adaptive Matrix Renderer, and GChat / Email Dispatcher (V5.1).
- Permanent High-Contrast Logo Plaque: Auto-trims transparent whitespace on `cognospace_logo.png` / `logo.png`
  and mounts it inside a `#FFFFFF` rounded brand plaque so dark charcoal ("Space®" / "Experiential Learning")
  and orange ("Cogno") remain sharp against dark banners, with dynamic header sizing to prevent title overlap.
- Theme-Adaptive & Responsive UI Matrix: Adapts to Dark/Light themes and mobile/desktop screens.
- Strict Recipient Isolation: RM board -> Associate Manager; Educator boards -> Respective RM only.
"""

from __future__ import annotations

import base64
import html
import io
import json
import os
import re
import smtplib
import textwrap
import urllib.parse
import urllib.request
from datetime import date, datetime
from email.message import EmailMessage
from zoneinfo import ZoneInfo

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from PIL import Image, ImageDraw, ImageFont

IST = ZoneInfo("Asia/Kolkata")

SECTIONS = [
    ("priorities", "Key Priorities Addressed for the day", "#EEF2FF", "priorities"),
    ("sessions", "Classroom Sessions conducted", "#F0FDF4", "sessions"),
    ("contributions", "Other contributions of the day", "#FFFBEB", "contributions"),
    ("next_plan", "Plan for the next day", "#FDF2F8", "nextplan"),
]

LOGO_CANDIDATES = (
    "cognospace_logo.png",
    "logo.png",
    "assets/cognospace_logo.png",
    "assets/logo.png",
)


def _load_font(size: int, bold: bool = False):
    bold_paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    ]
    regular_paths = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
        "C:/Windows/Fonts/arial.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
    ]
    for path in (bold_paths if bold else regular_paths):
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:
        return ImageFont.load_default()


def split_bullets(raw_text: str) -> list[str]:
    if not raw_text:
        return []
    cleaned = []
    for line in raw_text.splitlines():
        item = line.strip().lstrip("•-*").strip()
        if item:
            cleaned.append(item)
    return cleaned


def _team_labels(team_meta: dict | None) -> tuple[str, str, str]:
    if not team_meta or team_meta.get("team_type") == "RM":
        return ("RM Daily Update", "RMs", "RM_Daily_Update")
    owner_rm = team_meta.get("owner_rm") or team_meta.get("team_name") or "RM"
    safe_slug = re.sub(r"[^A-Za-z0-9]+", "_", owner_rm).strip("_")
    return (
        f"Educator Daily Update (RM: {owner_rm})",
        "Educators",
        f"Educator_Update_{safe_slug}",
    )


def _prepare_logo_image(
    logo_path: str | None = None,
    max_w: int = 195,
    max_h: int = 44,
) -> Image.Image | None:
    """Loads, auto-crops transparent margins, and scales the company logo with Lanczos resampling."""
    search_paths = ([logo_path] if logo_path else []) + list(LOGO_CANDIDATES)
    chosen_logo = next((p for p in search_paths if p and os.path.isfile(p)), None)
    if not chosen_logo:
        return None
    try:
        logo_img = Image.open(chosen_logo).convert("RGBA")
        bbox = logo_img.getchannel("A").getbbox()
        if bbox:
            logo_img = logo_img.crop(bbox)
        ratio = min(max_w / max(1, logo_img.width), max_h / max(1, logo_img.height))
        new_size = (max(1, int(logo_img.width * ratio)), max(1, int(logo_img.height * ratio)))
        return logo_img.resize(new_size, Image.Resampling.LANCZOS)
    except Exception:
        return None


def _draw_cognospace_brand(
    img: Image.Image,
    draw: ImageDraw.Draw,
    right_x: int,
    top_y: int,
    banner_inner_h: int,
    prepared_logo: Image.Image | None,
) -> None:
    """
    Mounts the logo inside a pure-white (`#FFFFFF`) rounded brand plaque so both
    dark-charcoal ("Space®" / "Experiential Learning") and orange ("Cogno") stay high-contrast.
    """
    if prepared_logo is not None:
        pad_x, pad_y = 15, 7
        plaque_w = prepared_logo.width + pad_x * 2
        plaque_h = prepared_logo.height + pad_y * 2
        px0 = right_x - plaque_w - 16
        py0 = top_y + (banner_inner_h - plaque_h) // 2

        draw.rounded_rectangle(
            [px0, py0, px0 + plaque_w, py0 + plaque_h],
            radius=12,
            fill="#FFFFFF",
            outline="#E2E8F0",
            width=1,
        )
        img.paste(prepared_logo, (px0 + pad_x, py0 + pad_y), prepared_logo)
        return

    badge_w, badge_h = 196, 48
    bx0 = right_x - badge_w - 16
    by0 = top_y + (banner_inner_h - badge_h) // 2
    draw.rounded_rectangle(
        [bx0, by0, bx0 + badge_w, by0 + badge_h],
        radius=12,
        fill="#FFFFFF",
        outline="#E2E8F0",
        width=1,
    )
    cx, cy = bx0 + 24, by0 + 24
    draw.arc([cx - 13, cy - 13, cx + 13, cy + 13], start=35, end=325, fill="#F58220", width=3)
    draw.ellipse([cx - 7, cy - 7, cx + 7, cy + 7], fill="#374151")
    draw.ellipse([cx - 3, cy - 3, cx + 3, cy + 3], fill="#FFFFFF")

    font_brand = _load_font(15, bold=True)
    cogno_x = bx0 + 44
    draw.text((cogno_x, by0 + 14), "Cogno", fill="#F58220", font=font_brand)
    cogno_w = int(draw.textlength("Cogno", font=font_brand))
    draw.text((cogno_x + cogno_w, by0 + 14), "Space", fill="#374151", font=font_brand)


def generate_snapshot_png(
    report_date: date,
    team_names: list[str],
    updates_by_member: dict[str, dict],
    team_meta: dict | None = None,
    revision_number: int = 1,
    triggered_by: str = "",
    logo_path: str | None = None,
) -> bytes:
    """Renders a high-contrast PNG table snapshot with white-plaque CognoSpace branding."""
    title_prefix, role_noun, _ = _team_labels(team_meta)
    rev_tag = f"  [Updated #{revision_number}]" if revision_number > 1 else ""

    font_title = _load_font(22, bold=True)
    font_sub = _load_font(14, bold=False)
    font_hdr = _load_font(16, bold=True)
    font_cat = _load_font(14, bold=True)
    font_cell = _load_font(14, bold=False)

    title_str = f"{title_prefix} — {report_date.strftime('%d %b %Y (%A)')}{rev_tag}"
    done_cnt = sum(1 for m in team_names if m in updates_by_member)
    ts_str = datetime.now(IST).strftime("%I:%M %p IST")
    by_note = f"  |  Updated by: {triggered_by}" if (revision_number > 1 and triggered_by) else ""
    sub_str = f"Completion: {done_cnt}/{len(team_names)} {role_noun}  |  Generated: {ts_str}{by_note}"

    prepared_logo = _prepare_logo_image(logo_path=logo_path)
    reserved_brand_w = (prepared_logo.width + 64) if prepared_logo is not None else 232

    probe_draw = ImageDraw.Draw(Image.new("RGB", (10, 10)))
    max_text_w = int(
        max(
            probe_draw.textlength(title_str, font=font_title),
            probe_draw.textlength(sub_str, font=font_sub),
        )
    )
    min_header_table_w = max_text_w + reserved_brand_w + 48

    cat_col_w = 220
    col_w = 255
    pad = 14
    line_h = 20
    margin = 28
    banner_h = 92
    banner_inner_h = banner_h - 14
    header_row_h = 48

    cols = team_names if team_names else ["Team"]
    table_w = max(920, min_header_table_w, cat_col_w + col_w * len(cols))

    wrapped_grid: dict[tuple[str, str], list[str]] = {}
    row_heights: list[int] = []

    for key, label, _, _ in SECTIONS:
        cat_lines = textwrap.wrap(label, width=22)
        max_lines = len(cat_lines)
        for member in cols:
            entry = updates_by_member.get(member)
            if not entry:
                lines = ["(Pending)"]
            elif entry.get("is_leave"):
                lines = ["ON LEAVE"] if key == "priorities" else ["-"]
            else:
                bullets = split_bullets(entry.get(key, ""))
                if not bullets:
                    lines = ["-"]
                else:
                    lines = []
                    for b in bullets:
                        wrapped = textwrap.wrap(f"• {b}", width=29) or ["-"]
                        lines.extend([wrapped[0]] + [f"  {w}" for w in wrapped[1:]])
            wrapped_grid[(key, member)] = lines
            max_lines = max(max_lines, len(lines))
        row_heights.append(max(66, max_lines * line_h + pad * 2))

    total_w = table_w + margin * 2
    total_h = margin * 2 + banner_h + header_row_h + sum(row_heights) + 34

    img = Image.new("RGB", (total_w, total_h), "#F8FAFC")
    draw = ImageDraw.Draw(img)

    banner_color = "#0F172A" if (not team_meta or team_meta.get("team_type") == "RM") else "#1E3A8A"
    draw.rounded_rectangle(
        [margin, margin, margin + table_w, margin + banner_inner_h],
        radius=12,
        fill=banner_color,
    )
    draw.text((margin + 20, margin + 15), title_str, fill="#FFFFFF", font=font_title)
    draw.text((margin + 20, margin + 48), sub_str, fill="#CBD5E1", font=font_sub)

    _draw_cognospace_brand(
        img=img,
        draw=draw,
        right_x=margin + table_w,
        top_y=margin,
        banner_inner_h=banner_inner_h,
        prepared_logo=prepared_logo,
    )

    dyn_col_w = max(col_w, (table_w - cat_col_w) // max(1, len(cols)))

    y = margin + banner_h
    draw.rectangle(
        [margin, y, margin + cat_col_w, y + header_row_h],
        fill="#1E293B",
        outline="#CBD5E1",
    )
    draw.text((margin + pad, y + 14), "Update Category", fill="#FFFFFF", font=font_hdr)

    for idx, member in enumerate(cols):
        x0 = margin + cat_col_w + idx * dyn_col_w
        x1 = (margin + table_w) if idx == len(cols) - 1 else (x0 + dyn_col_w)
        entry = updates_by_member.get(member)
        is_leave = bool(entry and entry.get("is_leave"))
        bg = "#78350F" if is_leave else ("#1E293B" if entry else "#64748B")
        title = f"{member} (Leave)" if is_leave else member
        draw.rectangle([x0, y, x1, y + header_row_h], fill=bg, outline="#CBD5E1")
        draw.text((x0 + pad, y + 14), title, fill="#FFFFFF", font=font_hdr)

    y += header_row_h

    for r_idx, (key, label, cat_bg, _) in enumerate(SECTIONS):
        rh = row_heights[r_idx]
        draw.rectangle([margin, y, margin + cat_col_w, y + rh], fill=cat_bg, outline="#CBD5E1")
        for l_idx, line in enumerate(textwrap.wrap(label, width=22)):
            draw.text((margin + pad, y + pad + l_idx * line_h), line, fill="#1E293B", font=font_cat)

        for c_idx, member in enumerate(cols):
            x0 = margin + cat_col_w + c_idx * dyn_col_w
            x1 = (margin + table_w) if c_idx == len(cols) - 1 else (x0 + dyn_col_w)
            entry = updates_by_member.get(member)
            is_leave = bool(entry and entry.get("is_leave"))
            cell_bg = "#FFFBEB" if is_leave else "#FFFFFF"
            draw.rectangle([x0, y, x1, y + rh], fill=cell_bg, outline="#CBD5E1")
            for l_idx, line in enumerate(wrapped_grid[(key, member)]):
                if line == "ON LEAVE":
                    color, fnt = "#B45309", font_cat
                elif line in ("-", "(Pending)"):
                    color, fnt = "#94A3B8", font_cell
                else:
                    color, fnt = "#0F172A", font_cell
                draw.text((x0 + pad, y + pad + l_idx * line_h), line, fill=color, font=fnt)
        y += rh

    draw.text(
        (margin, y + 10),
        f"CognoSpace • Automated {title_prefix} Portal",
        fill="#64748B",
        font=font_sub,
    )

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def generate_excel_bytes(
    report_date: date,
    team_names: list[str],
    updates_by_member: dict[str, dict],
) -> bytes:
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = report_date.strftime("%b %Y")

    thin = Side(border_style="thin", color="CBD5E1")
    border = Border(left=thin, right=thin, top=thin, bottom=thin)
    hdr_fill = PatternFill("solid", fgColor="1E293B")
    cat_fill = PatternFill("solid", fgColor="F1F5F9")
    hdr_font = Font(bold=True, color="FFFFFF", size=11)
    bold_font = Font(bold=True, color="0F172A", size=10)
    reg_font = Font(color="0F172A", size=10)

    ws.cell(1, 1, "Date").fill = hdr_fill
    ws.cell(1, 1).font = hdr_font
    ws.cell(1, 2, "Category").fill = hdr_fill
    ws.cell(1, 2).font = hdr_font

    cols = team_names if team_names else ["Team"]
    for idx, member in enumerate(cols, start=3):
        c = ws.cell(1, idx, member)
        c.fill = hdr_fill
        c.font = hdr_font
        c.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = 32

    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 34

    row_slots = [("priorities", 4), ("sessions", 2), ("contributions", 4), ("next_plan", 4)]
    label_map = {k: lbl for k, lbl, _, _ in SECTIONS}

    curr_row = 2
    start_day_row = curr_row
    for key, min_slots in row_slots:
        max_items = min_slots
        per_member_items: dict[str, list[str]] = {}
        for member in cols:
            entry = updates_by_member.get(member)
            if not entry:
                items = []
            elif entry.get("is_leave"):
                items = ["ON LEAVE"] if key == "priorities" else []
            else:
                items = split_bullets(entry.get(key, ""))
            per_member_items[member] = items
            max_items = max(max_items, len(items))

        sec_start = curr_row
        ws.cell(sec_start, 2, label_map[key]).font = bold_font
        for offset in range(max_items):
            r = sec_start + offset
            ws.cell(r, 2).fill = cat_fill
            ws.cell(r, 2).border = border
            ws.cell(r, 1).border = border
            for c_idx, member in enumerate(cols, start=3):
                val = per_member_items[member][offset] if offset < len(per_member_items[member]) else ""
                cell = ws.cell(r, c_idx, val)
                cell.font = reg_font
                cell.border = border
                cell.alignment = Alignment(wrap_text=True, vertical="top")
        ws.merge_cells(
            start_row=sec_start,
            start_column=2,
            end_row=sec_start + max_items - 1,
            end_column=2,
        )
        ws.cell(sec_start, 2).alignment = Alignment(vertical="center", wrap_text=True)
        curr_row += max_items

    ws.cell(start_day_row, 1, report_date.strftime("%Y-%m-%d")).font = bold_font
    ws.merge_cells(
        start_row=start_day_row,
        start_column=1,
        end_row=curr_row - 1,
        end_column=1,
    )
    ws.cell(start_day_row, 1).alignment = Alignment(horizontal="center", vertical="center")

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def build_matrix_html(
    team_names: list[str],
    updates_by_member: dict[str, dict],
    for_email: bool = False,
) -> str:
    if not team_names:
        return "<p style='opacity:0.75;'>No active members added to this team yet.</p>"

    if for_email:
        th_cells = "".join(
            f"<th style='padding:11px 13px;background:#1e293b;color:#ffffff;border:1px solid #cbd5e1;text-align:left;min-width:170px;'>{html.escape(m)}</th>"
            for m in team_names
        )
        body_rows = []
        for key, label, bg, _ in SECTIONS:
            tds = [
                f"<td style='padding:11px 13px;background:{bg};font-weight:700;color:#1e293b;border:1px solid #cbd5e1;min-width:185px;'>{html.escape(label)}</td>"
            ]
            for m in team_names:
                entry = updates_by_member.get(m)
                if not entry:
                    content = "<span style='color:#94a3b8;font-style:italic;'>Pending</span>"
                elif entry.get("is_leave"):
                    content = (
                        "<span style='display:inline-block;padding:2px 8px;border-radius:99px;background:#fef3c7;color:#b45309;font-weight:700;font-size:12px;'>ON LEAVE</span>"
                        if key == "priorities"
                        else "<span style='color:#94a3b8;'>—</span>"
                    )
                else:
                    bullets = split_bullets(entry.get(key, ""))
                    if bullets:
                        items = "".join(
                            f"<li style='margin-bottom:4px;line-height:1.4;'>{html.escape(b)}</li>"
                            for b in bullets
                        )
                        content = f"<ul style='margin:0;padding-left:17px;'>{items}</ul>"
                    else:
                        content = "<span style='color:#94a3b8;'>—</span>"
                tds.append(
                    f"<td style='padding:11px 13px;background:#ffffff;border:1px solid #cbd5e1;vertical-align:top;font-size:13.5px;color:#0f172a;'>{content}</td>"
                )
            body_rows.append("<tr>" + "".join(tds) + "</tr>")

        return f"""
        <div style="overflow-x:auto;border-radius:10px;border:1px solid #cbd5e1;">
          <table style="border-collapse:collapse;width:100%;font-family:'Segoe UI',Arial,sans-serif;">
            <thead>
              <tr>
                <th style="padding:11px 13px;background:#0f172a;color:#ffffff;border:1px solid #cbd5e1;text-align:left;">Category</th>
                {th_cells}
              </tr>
            </thead>
            <tbody>{''.join(body_rows)}</tbody>
          </table>
        </div>
        """

    ui_style = """
    <style>
      .cs-matrix-wrap {
        overflow-x: auto;
        -webkit-overflow-scrolling: touch;
        border-radius: 12px;
        border: 1px solid rgba(148, 163, 184, 0.28);
        background: var(--background-color, transparent);
        box-shadow: 0 4px 16px rgba(15, 23, 42, 0.08);
        margin: 0.4rem 0 0.9rem 0;
      }
      .cs-matrix-table {
        border-collapse: collapse;
        width: 100%;
        min-width: 640px;
        font-family: inherit;
        color: var(--text-color, inherit);
      }
      .cs-matrix-table th {
        padding: 12px 14px;
        background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%);
        color: #f8fafc;
        border-bottom: 1px solid rgba(148, 163, 184, 0.3);
        border-right: 1px solid rgba(148, 163, 184, 0.2);
        text-align: left;
        font-size: 0.88rem;
        font-weight: 700;
        white-space: nowrap;
      }
      .cs-matrix-table th:first-child {
        position: sticky;
        left: 0;
        z-index: 2;
        background: #0f172a;
      }
      .cs-cat-cell {
        padding: 12px 14px;
        font-weight: 700;
        font-size: 0.86rem;
        min-width: 175px;
        max-width: 210px;
        background: var(--secondary-background-color, rgba(148, 163, 184, 0.12));
        color: var(--text-color, inherit);
        border-bottom: 1px solid rgba(148, 163, 184, 0.22);
        border-right: 1px solid rgba(148, 163, 184, 0.25);
        position: sticky;
        left: 0;
        z-index: 1;
      }
      .cs-cat-priorities { border-left: 4px solid #3b82f6; }
      .cs-cat-sessions { border-left: 4px solid #10b981; }
      .cs-cat-contributions { border-left: 4px solid #f59e0b; }
      .cs-cat-nextplan { border-left: 4px solid #ec4899; }
      .cs-val-cell {
        padding: 11px 14px;
        vertical-align: top;
        font-size: 0.86rem;
        line-height: 1.45;
        min-width: 185px;
        background: var(--background-color, transparent);
        color: var(--text-color, inherit);
        border-bottom: 1px solid rgba(148, 163, 184, 0.2);
        border-right: 1px solid rgba(148, 163, 184, 0.16);
      }
      .cs-val-cell ul {
        margin: 0;
        padding-left: 1.05rem;
      }
      .cs-val-cell li {
        margin-bottom: 4px;
      }
      .cs-muted {
        opacity: 0.48;
        font-style: italic;
      }
      .cs-leave-tag {
        display: inline-block;
        padding: 3px 10px;
        border-radius: 999px;
        background: rgba(245, 158, 11, 0.18);
        color: #f59e0b;
        border: 1px solid rgba(245, 158, 11, 0.42);
        font-weight: 700;
        font-size: 0.76rem;
        letter-spacing: 0.02em;
      }
      @media (max-width: 768px) {
        .cs-matrix-table th, .cs-cat-cell, .cs-val-cell {
          padding: 9px 10px;
          font-size: 0.81rem;
        }
        .cs-cat-cell {
          min-width: 132px;
        }
        .cs-val-cell {
          min-width: 160px;
        }
      }
    </style>
    """
    th_cells = "".join(f"<th>{html.escape(m)}</th>" for m in team_names)
    body_rows = []
    for key, label, _, accent_slug in SECTIONS:
        tds = [f"<td class='cs-cat-cell cs-cat-{accent_slug}'>{html.escape(label)}</td>"]
        for m in team_names:
            entry = updates_by_member.get(m)
            if not entry:
                content = "<span class='cs-muted'>Pending</span>"
            elif entry.get("is_leave"):
                content = (
                    "<span class='cs-leave-tag'>🏖️ ON LEAVE</span>"
                    if key == "priorities"
                    else "<span class='cs-muted'>—</span>"
                )
            else:
                bullets = split_bullets(entry.get(key, ""))
                if bullets:
                    items = "".join(f"<li>{html.escape(b)}</li>" for b in bullets)
                    content = f"<ul>{items}</ul>"
                else:
                    content = "<span class='cs-muted'>—</span>"
            tds.append(f"<td class='cs-val-cell'>{content}</td>")
        body_rows.append("<tr>" + "".join(tds) + "</tr>")

    return (
        f"{ui_style}"
        f"<div class='cs-matrix-wrap'>"
        f"<table class='cs-matrix-table'>"
        f"<thead><tr><th>Category</th>{th_cells}</tr></thead>"
        f"<tbody>{''.join(body_rows)}</tbody>"
        f"</table></div>"
    )


def upload_png_for_gchat(
    png_bytes: bytes,
    filename_stem: str,
    imgbb_api_key: str,
    expiration_seconds: int = 2592000,
) -> tuple[str | None, str | None]:
    key = (imgbb_api_key or "").strip()
    if not key:
        return None, None

    try:
        b64_img = base64.b64encode(png_bytes).decode("ascii")
        form_data: dict[str, str] = {
            "key": key,
            "image": b64_img,
            "name": filename_stem,
        }
        if expiration_seconds and expiration_seconds >= 60:
            form_data["expiration"] = str(expiration_seconds)

        encoded = urllib.parse.urlencode(form_data).encode("utf-8")
        req = urllib.request.Request(
            "https://api.imgbb.com/1/upload",
            data=encoded,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        img_url = body.get("data", {}).get("url") or body.get("data", {}).get("display_url")
        if img_url:
            return str(img_url), None
        return None, "ImgBB response did not include an image URL."
    except Exception as exc:
        return None, f"Image host upload error: {exc}"


def build_gchat_card_payload(
    title_prefix: str,
    role_noun: str,
    report_date: date,
    team_names: list[str],
    updates_by_member: dict[str, dict],
    triggered_by: str,
    snapshot_image_url: str | None,
    portal_link: str | None,
    revision_number: int = 1,
) -> dict:
    date_label = report_date.strftime("%d %b %Y (%A)")
    done_cnt = sum(1 for m in team_names if m in updates_by_member)
    is_update = revision_number > 1

    action_phrase = (
        f"Updated Snapshot #{revision_number} (edited by {triggered_by})"
        if is_update
        else f"Final entry by {triggered_by}"
    )
    subtitle = f"{done_cnt}/{len(team_names)} {role_noun} Completed • {action_phrase}"
    badge_icon = "🔄" if is_update else "✅"
    rev_suffix = f" [Updated #{revision_number}]" if is_update else ""

    widgets: list[dict] = []

    if snapshot_image_url:
        widgets.append(
            {
                "image": {
                    "imageUrl": snapshot_image_url,
                    "altText": f"{title_prefix} — {date_label}{rev_suffix}",
                    "onClick": {"openLink": {"url": snapshot_image_url}},
                }
            }
        )
    else:
        summary_lines = []
        for m in team_names:
            entry = updates_by_member.get(m)
            if not entry:
                summary_lines.append(f"⏳ <b>{html.escape(m)}</b>: <i>Pending</i>")
            elif entry.get("is_leave"):
                summary_lines.append(f"🏖️ <b>{html.escape(m)}</b>: <i>On Leave</i>")
            else:
                items = (
                    split_bullets(entry.get("priorities", ""))
                    or split_bullets(entry.get("sessions", ""))
                    or split_bullets(entry.get("contributions", ""))
                    or split_bullets(entry.get("next_plan", ""))
                )[:3]
                joined = "; ".join(html.escape(x) for x in items) if items else "Submitted"
                summary_lines.append(f"✅ <b>{html.escape(m)}</b>: {joined}")
        widgets.append(
            {
                "textParagraph": {
                    "text": "<br>".join(summary_lines)[:3500]
                }
            }
        )

    buttons: list[dict] = []
    if snapshot_image_url:
        buttons.append(
            {
                "text": "🔍 Open Full-Res Snapshot PNG",
                "onClick": {"openLink": {"url": snapshot_image_url}},
            }
        )
    if portal_link:
        buttons.append(
            {
                "text": "📋 Open Daily Update Portal",
                "onClick": {"openLink": {"url": portal_link}},
            }
        )
    if buttons:
        widgets.append({"buttonList": {"buttons": buttons}})

    section_hdr = (
        "📸 Daily Update Snapshot (Click image to zoom / forward)"
        if snapshot_image_url
        else "📋 Daily Update Summary (Add IMGBB_API_KEY in Secrets for inline PNG image)"
    )

    return {
        "text": f"{badge_icon} *{title_prefix} — {date_label}{rev_suffix}* ({action_phrase})",
        "cardsV2": [
            {
                "cardId": f"snapshot-{report_date.isoformat()}-rev{revision_number}",
                "card": {
                    "header": {
                        "title": f"{title_prefix} — {report_date.strftime('%d %b %Y')}{rev_suffix}",
                        "subtitle": subtitle,
                    },
                    "sections": [
                        {
                            "header": section_hdr,
                            "widgets": widgets,
                        }
                    ],
                },
            }
        ],
    }


def resolve_isolated_recipients(config: dict, team_meta: dict) -> tuple[str, str, str]:
    gchat_only_flag = str(config.get("GCHAT_ONLY") or "").strip().lower() in ("true", "1", "yes")
    is_rm_board = team_meta.get("team_type") == "RM"

    if is_rm_board:
        webhook_url = (team_meta.get("webhook_url") or config.get("GCHAT_WEBHOOK_URL") or "").strip()
        to_email = (team_meta.get("recipient_email") or config.get("MANAGER_EMAIL") or "").strip()
        cc_emails = (config.get("CC_EMAILS") or "").strip()
    else:
        webhook_url = (team_meta.get("webhook_url") or "").strip()
        to_email = (team_meta.get("recipient_email") or "").strip()
        cc_emails = ""

    if gchat_only_flag and webhook_url:
        to_email = ""
        cc_emails = ""

    return to_email, cc_emails, webhook_url


def dispatch_notifications(
    config: dict,
    team_meta: dict,
    report_date: date,
    team_names: list[str],
    updates_by_member: dict[str, dict],
    triggered_by: str,
    revision_number: int = 1,
) -> tuple[bool, str]:
    title_prefix, role_noun, file_prefix = _team_labels(team_meta)
    to_email, cc_emails, webhook_url = resolve_isolated_recipients(config, team_meta)

    if not webhook_url and not to_email:
        owner = "Associate Manager" if team_meta.get("team_type") == "RM" else f"RM {team_meta.get('owner_rm', '')}"
        return (
            False,
            f"No Google Chat Webhook (or email) configured for {owner} yet. Configure it in Controls.",
        )

    channels_sent = []
    errors = []

    png_bytes = generate_snapshot_png(
        report_date=report_date,
        team_names=team_names,
        updates_by_member=updates_by_member,
        team_meta=team_meta,
        revision_number=revision_number,
        triggered_by=triggered_by,
    )
    date_str = report_date.isoformat()
    date_label = report_date.strftime("%d %b %Y (%A)")
    portal_link = (config.get("APP_URL") or "").strip().rstrip("/") or None
    rev_suffix = f" [Updated #{revision_number}]" if revision_number > 1 else ""
    rev_file_tag = f"_rev{revision_number}" if revision_number > 1 else ""

    if webhook_url:
        imgbb_key = (config.get("IMGBB_API_KEY") or "").strip()
        try:
            exp_sec = int(config.get("IMGBB_EXPIRATION_SECONDS") or 2592000)
        except ValueError:
            exp_sec = 2592000

        snap_url, upload_err = upload_png_for_gchat(
            png_bytes=png_bytes,
            filename_stem=f"{file_prefix}_{date_str}{rev_file_tag}",
            imgbb_api_key=imgbb_key,
            expiration_seconds=exp_sec,
        )
        if upload_err:
            errors.append(upload_err)

        card_payload = build_gchat_card_payload(
            title_prefix=title_prefix,
            role_noun=role_noun,
            report_date=report_date,
            team_names=team_names,
            updates_by_member=updates_by_member,
            triggered_by=triggered_by,
            snapshot_image_url=snap_url,
            portal_link=portal_link,
            revision_number=revision_number,
        )

        try:
            payload_bytes = json.dumps(card_payload).encode("utf-8")
            req = urllib.request.Request(
                webhook_url,
                data=payload_bytes,
                headers={"Content-Type": "application/json; charset=UTF-8"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                if 200 <= resp.status < 300:
                    mode_tag = "Google Chat (Inline PNG Snapshot)" if snap_url else "Google Chat (Summary Card)"
                    channels_sent.append(mode_tag)
                else:
                    errors.append(f"Google Chat HTTP {resp.status}")
        except Exception as exc:
            errors.append(f"Google Chat webhook error: {exc}")

    smtp_user = (config.get("SMTP_USER") or "").strip()
    smtp_pass = (config.get("SMTP_PASSWORD") or "").strip()
    smtp_host = (config.get("SMTP_HOST") or "smtp.gmail.com").strip()
    smtp_port = int(config.get("SMTP_PORT") or 465)

    if to_email:
        if smtp_user and smtp_pass:
            try:
                xlsx_bytes = generate_excel_bytes(report_date, team_names, updates_by_member)
                msg = EmailMessage()
                msg["Subject"] = (
                    f"{title_prefix} — {report_date.strftime('%d %b %Y')}{rev_suffix} "
                    f"(All {len(team_names)} {role_noun} Completed)"
                )
                msg["From"] = smtp_user
                msg["To"] = to_email
                if cc_emails:
                    msg["Cc"] = cc_emails

                lead_line = (
                    f"Updated snapshot #{revision_number}: {triggered_by} updated their entry for {date_str}."
                    if revision_number > 1
                    else f"All active {role_noun} have completed their daily updates for {date_str} (final entry by {triggered_by})."
                )
                msg.set_content(f"{lead_line}\n\nThe PNG snapshot and Excel sheet are attached.")
                email_html = f"""
                <div style="font-family:'Segoe UI',Arial,sans-serif;color:#0f172a;max-width:1250px;">
                  <h2 style="margin-bottom:4px;color:#0f172a;">{html.escape(title_prefix)} — {date_label}{html.escape(rev_suffix)}</h2>
                  <p style="margin-top:0;color:#475569;font-size:14px;">{html.escape(lead_line)}</p>
                  {build_matrix_html(team_names, updates_by_member, for_email=True)}
                </div>
                """
                msg.add_alternative(email_html, subtype="html")
                msg.add_attachment(
                    png_bytes,
                    maintype="image",
                    subtype="png",
                    filename=f"{file_prefix}_{date_str}{rev_file_tag}.png",
                )
                msg.add_attachment(
                    xlsx_bytes,
                    maintype="application",
                    subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    filename=f"{file_prefix}_{date_str}{rev_file_tag}.xlsx",
                )

                if smtp_port == 465:
                    with smtplib.SMTP_SSL(smtp_host, smtp_port, timeout=20) as server:
                        server.login(smtp_user, smtp_pass)
                        server.send_message(msg)
                else:
                    with smtplib.SMTP(smtp_host, smtp_port, timeout=20) as server:
                        server.starttls()
                        server.login(smtp_user, smtp_pass)
                        server.send_message(msg)

                channels_sent.append(f"Email ({to_email})")
            except Exception as exc:
                errors.append(f"Email error: {exc}")
        else:
            errors.append("Email set, but SMTP_USER / SMTP_PASSWORD missing in Secrets.")

    if channels_sent and not errors:
        return True, f"Sent via {', '.join(channels_sent)}"
    if channels_sent and errors:
        return True, f"Sent via {', '.join(channels_sent)} (Note: {'; '.join(errors)})"
    return False, "; ".join(errors) or "Dispatch failed."
