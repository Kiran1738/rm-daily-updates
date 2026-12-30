"""
Snapshot Generator (PNG + Excel) and Automated Notification Sender (Email + Google Chat).
Replaces manual Excel screenshot cropping for the Associate Manager and CEO.
"""

from __future__ import annotations

import html
import io
import json
import smtplib
import textwrap
import urllib.request
from datetime import date, datetime
from email.message import EmailMessage
from zoneinfo import ZoneInfo

import openpyxl
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from PIL import Image, ImageDraw, ImageFont

IST = ZoneInfo("Asia/Kolkata")

SECTIONS = [
    ("priorities", "Key Priorities Addressed for the day", "#EEF2FF"),
    ("sessions", "Classroom Sessions conducted", "#F0FDF4"),
    ("contributions", "Other contributions of the day", "#FFFBEB"),
    ("next_plan", "Plan for the next day", "#FDF2F8"),
]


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


def generate_ceo_snapshot_png(
    report_date: date,
    team_names: list[str],
    updates_by_rm: dict[str, dict],
) -> bytes:
    """Renders an executive-ready PNG table image ready to forward directly to the CEO."""
    font_title = _load_font(25, bold=True)
    font_sub = _load_font(14, bold=False)
    font_hdr = _load_font(16, bold=True)
    font_cat = _load_font(14, bold=True)
    font_cell = _load_font(14, bold=False)

    cat_col_w = 220
    rm_col_w = 255
    pad = 14
    line_h = 20
    margin = 28
    banner_h = 84
    header_row_h = 48

    cols = team_names if team_names else ["Team"]
    table_w = cat_col_w + rm_col_w * len(cols)

    wrapped_grid: dict[tuple[str, str], list[str]] = {}
    row_heights: list[int] = []

    for key, label, _ in SECTIONS:
        cat_lines = textwrap.wrap(label, width=22)
        max_lines = len(cat_lines)
        for rm in cols:
            entry = updates_by_rm.get(rm)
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
            wrapped_grid[(key, rm)] = lines
            max_lines = max(max_lines, len(lines))
        row_heights.append(max(66, max_lines * line_h + pad * 2))

    total_w = table_w + margin * 2
    total_h = margin * 2 + banner_h + header_row_h + sum(row_heights) + 34

    img = Image.new("RGB", (total_w, total_h), "#F8FAFC")
    draw = ImageDraw.Draw(img)

    draw.rounded_rectangle(
        [margin, margin, margin + table_w, margin + banner_h - 12],
        radius=10,
        fill="#0F172A",
    )
    draw.text(
        (margin + 20, margin + 14),
        f"RM Daily Update — {report_date.strftime('%d %b %Y (%A)')}",
        fill="#FFFFFF",
        font=font_title,
    )
    done_cnt = sum(1 for rm in cols if rm in updates_by_rm)
    ts_str = datetime.now(IST).strftime("%I:%M %p IST")
    draw.text(
        (margin + 20, margin + 46),
        f"Completion: {done_cnt}/{len(cols)} RMs  |  Generated: {ts_str}",
        fill="#94A3B8",
        font=font_sub,
    )

    y = margin + banner_h
    draw.rectangle(
        [margin, y, margin + cat_col_w, y + header_row_h],
        fill="#1E293B",
        outline="#CBD5E1",
    )
    draw.text((margin + pad, y + 14), "Update Category", fill="#FFFFFF", font=font_hdr)

    for idx, rm in enumerate(cols):
        x0 = margin + cat_col_w + idx * rm_col_w
        entry = updates_by_rm.get(rm)
        is_leave = bool(entry and entry.get("is_leave"))
        bg = "#78350F" if is_leave else ("#1E293B" if entry else "#64748B")
        title = f"{rm} (Leave)" if is_leave else rm
        draw.rectangle([x0, y, x0 + rm_col_w, y + header_row_h], fill=bg, outline="#CBD5E1")
        draw.text((x0 + pad, y + 14), title, fill="#FFFFFF", font=font_hdr)

    y += header_row_h

    for r_idx, (key, label, cat_bg) in enumerate(SECTIONS):
        rh = row_heights[r_idx]
        draw.rectangle([margin, y, margin + cat_col_w, y + rh], fill=cat_bg, outline="#CBD5E1")
        for l_idx, line in enumerate(textwrap.wrap(label, width=22)):
            draw.text((margin + pad, y + pad + l_idx * line_h), line, fill="#1E293B", font=font_cat)

        for c_idx, rm in enumerate(cols):
            x0 = margin + cat_col_w + c_idx * rm_col_w
            entry = updates_by_rm.get(rm)
            is_leave = bool(entry and entry.get("is_leave"))
            cell_bg = "#FFFBEB" if is_leave else "#FFFFFF"
            draw.rectangle([x0, y, x0 + rm_col_w, y + rh], fill=cell_bg, outline="#CBD5E1")
            for l_idx, line in enumerate(wrapped_grid[(key, rm)]):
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
        "Automated RM Daily Update Portal • Ready for Executive Review",
        fill="#64748B",
        font=font_sub,
    )

    buf = io.BytesIO()
    img.save(buf, format="PNG", optimize=True)
    return buf.getvalue()


def generate_excel_bytes(
    report_date: date,
    team_names: list[str],
    updates_by_rm: dict[str, dict],
) -> bytes:
    """Exports the day's updates in the exact classic RM Daily Update.xlsx layout."""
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

    for idx, rm in enumerate(team_names, start=3):
        c = ws.cell(1, idx, rm)
        c.fill = hdr_fill
        c.font = hdr_font
        c.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[openpyxl.utils.get_column_letter(idx)].width = 32

    ws.column_dimensions["A"].width = 14
    ws.column_dimensions["B"].width = 34

    row_slots = [("priorities", 4), ("sessions", 2), ("contributions", 4), ("next_plan", 4)]
    label_map = {k: lbl for k, lbl, _ in SECTIONS}

    curr_row = 2
    start_day_row = curr_row
    for key, min_slots in row_slots:
        max_items = min_slots
        per_rm_items: dict[str, list[str]] = {}
        for rm in team_names:
            entry = updates_by_rm.get(rm)
            if not entry:
                items = []
            elif entry.get("is_leave"):
                items = ["ON LEAVE"] if key == "priorities" else []
            else:
                items = split_bullets(entry.get(key, ""))
            per_rm_items[rm] = items
            max_items = max(max_items, len(items))

        sec_start = curr_row
        ws.cell(sec_start, 2, label_map[key]).font = bold_font
        for offset in range(max_items):
            r = sec_start + offset
            ws.cell(r, 2).fill = cat_fill
            ws.cell(r, 2).border = border
            ws.cell(r, 1).border = border
            for c_idx, rm in enumerate(team_names, start=3):
                val = per_rm_items[rm][offset] if offset < len(per_rm_items[rm]) else ""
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
    updates_by_rm: dict[str, dict],
) -> str:
    """Renders a clean, responsive matrix table for both the Streamlit UI and HTML email."""
    th_cells = "".join(
        f"<th style='padding:11px 13px;background:#1e293b;color:#ffffff;border:1px solid #cbd5e1;text-align:left;min-width:170px;'>{html.escape(rm)}</th>"
        for rm in team_names
    )
    body_rows = []
    for key, label, bg in SECTIONS:
        tds = [
            f"<td style='padding:11px 13px;background:{bg};font-weight:700;color:#1e293b;border:1px solid #cbd5e1;min-width:185px;'>{html.escape(label)}</td>"
        ]
        for rm in team_names:
            entry = updates_by_rm.get(rm)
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
    <div style="overflow-x:auto;border-radius:10px;border:1px solid #cbd5e1;box-shadow:0 1px 3px rgba(15,23,42,0.06);">
      <table style="border-collapse:collapse;width:100%;font-family:'Segoe UI',system-ui,sans-serif;">
        <thead>
          <tr>
            <th style="padding:11px 13px;background:#0f172a;color:#ffffff;border:1px solid #cbd5e1;text-align:left;">Category</th>
            {th_cells}
          </tr>
        </thead>
        <tbody>
          {''.join(body_rows)}
        </tbody>
      </table>
    </div>
    """


def dispatch_notifications(
    config: dict,
    report_date: date,
    team_names: list[str],
    updates_by_rm: dict[str, dict],
    triggered_by: str,
) -> tuple[bool, str]:
    """
    Sends the automated report via Gmail/SMTP (with CEO Snapshot PNG & Excel attached)
    and/or Google Chat Space Webhook based on configured secrets.
    """
    channels_sent = []
    errors = []

    png_bytes = generate_ceo_snapshot_png(report_date, team_names, updates_by_rm)
    xlsx_bytes = generate_excel_bytes(report_date, team_names, updates_by_rm)
    date_str = report_date.isoformat()
    date_label = report_date.strftime("%d %b %Y (%A)")

    smtp_user = (config.get("SMTP_USER") or "").strip()
    smtp_pass = (config.get("SMTP_PASSWORD") or "").strip()
    manager_email = (config.get("MANAGER_EMAIL") or "").strip()
    cc_emails = (config.get("CC_EMAILS") or "").strip()
    smtp_host = (config.get("SMTP_HOST") or "smtp.gmail.com").strip()
    smtp_port = int(config.get("SMTP_PORT") or 465)

    if smtp_user and smtp_pass and manager_email:
        try:
            msg = EmailMessage()
            msg["Subject"] = (
                f"RM Daily Update — {report_date.strftime('%d %b %Y')} "
                f"(All {len(team_names)} RMs Completed)"
            )
            msg["From"] = smtp_user
            msg["To"] = manager_email
            if cc_emails:
                msg["Cc"] = cc_emails

            msg.set_content(
                f"All active RMs ({', '.join(team_names)}) have completed their daily updates for {date_str}.\n"
                f"Final update submitted by: {triggered_by}.\n\n"
                f"The high-resolution CEO Snapshot PNG and Excel sheet are attached."
            )
            email_html = f"""
            <div style="font-family:'Segoe UI',Arial,sans-serif;color:#0f172a;max-width:1250px;">
              <h2 style="margin-bottom:4px;color:#0f172a;">RM Daily Update — {date_label}</h2>
              <p style="margin-top:0;color:#475569;font-size:14px;">
                All <strong>{len(team_names)}</strong> active RMs have submitted their daily updates
                (final entry by <strong>{html.escape(triggered_by)}</strong>).
                The <strong>CEO-ready PNG snapshot</strong> is attached so you can forward it directly in one tap.
              </p>
              {build_matrix_html(team_names, updates_by_rm)}
            </div>
            """
            msg.add_alternative(email_html, subtype="html")
            msg.add_attachment(
                png_bytes,
                maintype="image",
                subtype="png",
                filename=f"RM_Daily_Update_{date_str}.png",
            )
            msg.add_attachment(
                xlsx_bytes,
                maintype="application",
                subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                filename=f"RM_Daily_Update_{date_str}.xlsx",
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

            channels_sent.append(f"Email ({manager_email})")
        except Exception as exc:
            errors.append(f"Email error: {exc}")

    webhook_url = (config.get("GCHAT_WEBHOOK_URL") or "").strip()
    app_url = (config.get("APP_URL") or "").strip()
    if webhook_url:
        try:
            lines = [
                f"*✅ RM Daily Update Completed — {date_label}*",
                f"Final update submitted by *{triggered_by}* ({len(team_names)}/{len(team_names)} RMs done).",
                "",
            ]
            for rm in team_names:
                entry = updates_by_rm.get(rm, {})
                if entry.get("is_leave"):
                    lines.append(f"• *{rm}*: _On Leave_")
                else:
                    top_items = split_bullets(entry.get("priorities", ""))[:3]
                    summary = "; ".join(top_items) if top_items else "Submitted"
                    lines.append(f"• *{rm}*: {summary}")
            if app_url:
                lines.append(f"\n🔗 <{app_url}|Open Portal & Download CEO Snapshot PNG>")

            payload = json.dumps({"text": "\n".join(lines)}).encode("utf-8")
            req = urllib.request.Request(
                webhook_url,
                data=payload,
                headers={"Content-Type": "application/json; charset=UTF-8"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=15) as resp:
                if 200 <= resp.status < 300:
                    channels_sent.append("Google Chat")
                else:
                    errors.append(f"Webhook HTTP {resp.status}")
        except Exception as exc:
            errors.append(f"Webhook error: {exc}")

    if channels_sent and not errors:
        return True, f"Sent via {', '.join(channels_sent)}"
    if channels_sent and errors:
        return True, f"Sent via {', '.join(channels_sent)} (Warnings: {'; '.join(errors)})"
    if not smtp_user and not webhook_url:
        return False, "Configure SMTP_USER/MANAGER_EMAIL or GCHAT_WEBHOOK_URL in Streamlit Secrets to enable live delivery."
    return False, "; ".join(errors) or "Dispatch failed."
