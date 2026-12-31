"""
RM & Educator Daily Update Portal (V2 — Multi-Team Hierarchy)
- Core RM Portal: RMs submit updates -> automated snapshot sent to Associate Manager.
- Per-RM Educator Portals: Educators under each RM submit updates -> automated snapshot sent
  STRICTLY to their respective RM (never to Associate Manager or other RMs).
"""

from __future__ import annotations

from datetime import date, datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

import streamlit as st

from database import RM_TEAM_ID, DatabaseManager
from exporter import (
    build_matrix_html,
    dispatch_notifications,
    generate_excel_bytes,
    generate_snapshot_png,
)

IST = ZoneInfo("Asia/Kolkata")

st.set_page_config(
    page_title="Daily Update Portal",
    page_icon="📋",
    layout="wide",
    initial_sidebar_state="collapsed",
)


def get_secret(key: str, default: str = "") -> str:
    try:
        val = st.secrets.get(key, default)
        return str(val) if val is not None else default
    except Exception:
        return default


def get_notification_config() -> dict:
    keys = [
        "SMTP_HOST",
        "SMTP_PORT",
        "SMTP_USER",
        "SMTP_PASSWORD",
        "MANAGER_EMAIL",
        "CC_EMAILS",
        "GCHAT_WEBHOOK_URL",
        "GCHAT_ONLY",
        "IMGBB_API_KEY",
        "IMGBB_EXPIRATION_SECONDS",
        "APP_URL",
    ]
    return {k: get_secret(k) for k in keys}


@st.cache_resource
def get_db() -> DatabaseManager:
    return DatabaseManager(get_secret("DATABASE_URL", "rm_updates.db"))


db = get_db()

st.markdown(
    """
    <style>
      .block-container {
        padding-top: 1.4rem;
        padding-bottom: 2.5rem;
        max-width: 1280px;
      }
      .hero-card {
        color: #ffffff;
        padding: 1.3rem 1.6rem;
        border-radius: 14px;
        margin-bottom: 0.9rem;
        box-shadow: 0 4px 14px rgba(15, 23, 42, 0.12);
      }
      .hero-rm {
        background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%);
      }
      .hero-edu {
        background: linear-gradient(135deg, #1e3a8a 0%, #1d4ed8 100%);
      }
      .hero-title {
        font-size: 1.5rem;
        font-weight: 700;
        margin: 0;
        letter-spacing: -0.01em;
      }
      .hero-sub {
        color: #dbeafe;
        font-size: 0.92rem;
        margin-top: 0.25rem;
      }
      .pill-wrap {
        display: flex;
        flex-wrap: wrap;
        gap: 8px;
        margin: 0.7rem 0 0.5rem 0;
      }
      .rm-pill {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 5px 13px;
        border-radius: 999px;
        font-size: 0.84rem;
        font-weight: 600;
      }
      .pill-done {
        background: #dcfce7;
        color: #166534;
        border: 1px solid #86efac;
      }
      .pill-leave {
        background: #fef3c7;
        color: #92400e;
        border: 1px solid #fcd34d;
      }
      .pill-pending {
        background: #f1f5f9;
        color: #475569;
        border: 1px solid #cbd5e1;
      }
      .status-banner {
        padding: 0.7rem 1rem;
        border-radius: 10px;
        font-size: 0.9rem;
        font-weight: 500;
        margin-bottom: 1rem;
      }
      .banner-sent {
        background: #ecfdf5;
        color: #065f46;
        border: 1px solid #6ee7b7;
      }
      .banner-wait {
        background: #eff6ff;
        color: #1e40af;
        border: 1px solid #bfdbfe;
      }
      .banner-warn {
        background: #fffbeb;
        color: #92400e;
        border: 1px solid #fde68a;
      }
    </style>
    """,
    unsafe_allow_html=True,
)

# ---------------------------------------------------------------------------
# WORKSPACE / TEAM RESOLUTION & LOCKED EDUCATOR LINKS
# ---------------------------------------------------------------------------
all_teams = db.list_teams()
team_by_id = {t["team_id"]: t for t in all_teams}

qp_team = st.query_params.get("team", RM_TEAM_ID)
if qp_team not in team_by_id:
    qp_team = RM_TEAM_ID

is_locked_view = st.query_params.get("lock", "0") == "1"
today_ist = datetime.now(IST).date()

if is_locked_view and qp_team != RM_TEAM_ID:
    # Locked Educator URL (?team=edu_devi&lock=1): hides switcher so Educators only see their RM's team!
    current_team_id = qp_team
    hdr_col, date_col = st.columns([3.6, 1.1])
    with date_col:
        selected_date: date = st.date_input(
            "Report Date (IST)",
            value=today_ist,
            max_value=today_ist,
        )
else:
    sw_col, date_col = st.columns([3.2, 1.1])
    team_ids = [t["team_id"] for t in all_teams]

    def _format_team_option(tid: str) -> str:
        t = team_by_id[tid]
        if t["team_type"] == "RM":
            return "👔 RM Daily Update (Reports to Associate Manager)"
        return f"🎓 {t['owner_rm']}'s Educators (Reports only to {t['owner_rm']})"

    with sw_col:
        current_team_id = st.selectbox(
            "Select Update Workspace",
            options=team_ids,
            index=team_ids.index(qp_team),
            format_func=_format_team_option,
        )
        if st.query_params.get("team") != current_team_id:
            st.query_params["team"] = current_team_id
            if "member" in st.query_params:
                del st.query_params["member"]
            if "rm" in st.query_params and current_team_id != RM_TEAM_ID:
                del st.query_params["rm"]

    with date_col:
        selected_date = st.date_input(
            "Report Date (IST)",
            value=today_ist,
            max_value=today_ist,
        )
    hdr_col = st.container()

current_team = team_by_id[current_team_id]
is_rm_board = current_team["team_type"] == "RM"
role_singular = "RM" if is_rm_board else "Educator"
role_plural = "RMs" if is_rm_board else "Educators"
recipient_label = (
    "Associate Manager"
    if is_rm_board
    else f"RM {current_team['owner_rm']}"
)

active_roster = [m["member_name"] for m in db.get_team_roster(current_team_id, active_only=True)]
updates_today = db.get_updates_for_date(current_team_id, selected_date)
dispatch_info = db.get_dispatch_status(current_team_id, selected_date)

completed_members = [m for m in active_roster if m in updates_today]
pending_members = [m for m in active_roster if m not in updates_today]
completion_ratio = (len(completed_members) / len(active_roster)) if active_roster else 0.0

hero_cls = "hero-rm" if is_rm_board else "hero-edu"
board_heading = (
    "📋 RM Daily Update Portal"
    if is_rm_board
    else f"🎓 Educator Daily Update — {current_team['owner_rm']}'s Team"
)

with hdr_col:
    st.markdown(
        f"""
        <div class="hero-card {hero_cls}">
          <p class="hero-title">{board_heading}</p>
          <p class="hero-sub">
            {selected_date.strftime('%A, %d %B %Y')} &nbsp;•&nbsp;
            <strong>{len(completed_members)} of {len(active_roster)}</strong> active {role_plural} completed
            &nbsp;•&nbsp; Snapshot Recipient: <strong>{recipient_label} Only</strong>
          </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

# Alert if an RM hasn't configured their own email on their Educator workspace yet
if not is_rm_board and not current_team["recipient_email"].strip() and not current_team["webhook_url"].strip():
    st.warning(
        f"⚙️ **Setup Needed for {current_team['owner_rm']}:** Open the **⚙️ {current_team['owner_rm']}'s Team Controls** tab "
        f"to enter **{current_team['owner_rm']}'s email address** and add your Educators so snapshots deliver directly to you."
    )

if active_roster:
    pills_html = []
    for m in active_roster:
        entry = updates_today.get(m)
        if not entry:
            pills_html.append(f"<span class='rm-pill pill-pending'>⏳ {m}</span>")
        elif entry.get("is_leave"):
            pills_html.append(f"<span class='rm-pill pill-leave'>🏖️ {m} (Leave)</span>")
        else:
            pills_html.append(f"<span class='rm-pill pill-done'>✅ {m}</span>")

    st.markdown(f"<div class='pill-wrap'>{''.join(pills_html)}</div>", unsafe_allow_html=True)
    st.progress(completion_ratio)

    if dispatch_info and dispatch_info["status"] == "SENT":
        st.markdown(
            f"<div class='status-banner banner-sent'>🚀 <strong>Daily Snapshot Automatically Sent to {recipient_label}!</strong> "
            f"Triggered by <strong>{dispatch_info['triggered_by']}</strong> at {dispatch_info['sent_at']} "
            f"({dispatch_info['details']}).</div>",
            unsafe_allow_html=True,
        )
    elif dispatch_info and dispatch_info["status"] == "FAILED":
        st.markdown(
            f"<div class='status-banner banner-warn'>⚠️ <strong>All {role_plural} submitted</strong>, but automatic delivery reported: "
            f"<em>{dispatch_info['details']}</em>. Check Team Controls to verify the email and click Send Now.</div>",
            unsafe_allow_html=True,
        )
    elif pending_members:
        st.markdown(
            f"<div class='status-banner banner-wait'>⏳ Waiting on <strong>{len(pending_members)}</strong> more "
            f"{role_singular if len(pending_members) == 1 else role_plural} ({', '.join(pending_members)}). "
            f"The snapshot will automatically email <strong>{recipient_label}</strong> (and nobody else) once the final entry is saved.</div>",
            unsafe_allow_html=True,
        )

controls_tab_label = (
    "⚙️ Associate Manager Controls"
    if is_rm_board
    else f"⚙️ {current_team['owner_rm']}'s Team Controls"
)

tab_submit, tab_board, tab_admin = st.tabs(
    [
        "✍️ Submit My Update",
        f"📊 Team Board & Snapshot",
        controls_tab_label,
    ]
)

# ---------------------------------------------------------------------------
# TAB 1: SUBMIT DAILY UPDATE
# ---------------------------------------------------------------------------
with tab_submit:
    if not active_roster:
        st.info(
            f"No active {role_plural} are in this team yet. "
            f"Open **{controls_tab_label}** to add {role_plural} to this roster."
        )
    else:
        # Backward-compatible with both `?rm=Devi` and `?member=Abhiram`
        qp_member = st.query_params.get("member") or (
            st.query_params.get("rm", "") if is_rm_board else ""
        )
        default_idx = active_roster.index(qp_member) if qp_member in active_roster else 0

        top_c1, top_c2 = st.columns([1.4, 2.2])
        with top_c1:
            selected_member = st.selectbox(
                f"Select Your Name ({role_singular})",
                options=active_roster,
                index=default_idx,
                key=f"sel_member_{current_team_id}",
            )
            if is_rm_board:
                st.query_params["rm"] = selected_member
            else:
                st.query_params["member"] = selected_member

        existing_entry = updates_today.get(selected_member)
        state_prefix = f"{current_team_id}_{selected_date.isoformat()}_{selected_member}"

        if st.session_state.get("_loaded_key") != state_prefix:
            st.session_state["_loaded_key"] = state_prefix
            st.session_state["f_leave"] = bool(existing_entry["is_leave"]) if existing_entry else False
            st.session_state["f_priorities"] = existing_entry["priorities"] if existing_entry else ""
            st.session_state["f_sessions"] = existing_entry["sessions"] if existing_entry else ""
            st.session_state["f_contributions"] = existing_entry["contributions"] if existing_entry else ""
            st.session_state["f_next_plan"] = existing_entry["next_plan"] if existing_entry else ""

        prev_date_str, prev_plan_text = db.get_previous_plan(
            current_team_id, selected_member, selected_date
        )

        with top_c2:
            app_base = get_secret("APP_URL", "").rstrip("/")
            if is_rm_board:
                qs = f"?team={RM_TEAM_ID}&rm={quote(selected_member)}"
            else:
                qs = f"?team={current_team_id}&member={quote(selected_member)}&lock=1"
            shortcut_url = f"{app_base}/{qs}" if app_base else qs
            st.caption(f"🔖 **Personal Chrome Shortcut:** `{shortcut_url}`")

            if existing_entry:
                st.success(
                    f"Last saved at **{existing_entry['updated_at']}** — you can edit and re-save anytime."
                )
            elif prev_plan_text:
                if st.button(
                    f"✨ Auto-fill Today's Priorities from {prev_date_str}'s 'Plan for Next Day'",
                    use_container_width=True,
                ):
                    st.session_state["f_priorities"] = prev_plan_text
                    st.rerun()

        is_leave = st.toggle(
            f"🏖️ I am on Leave today (counts as completed so {recipient_label}'s automatic report isn't blocked)",
            key="f_leave",
        )

        with st.form("daily_update_form", clear_on_submit=False):
            if is_leave:
                st.info(
                    f"**{selected_member}** will be marked as **ON LEAVE** for {selected_date.strftime('%d %b %Y')}. "
                    "Click Save below to confirm."
                )
            col_left, col_right = st.columns(2)
            with col_left:
                priorities_val = st.text_area(
                    "1. Key Priorities Addressed for the Day *",
                    height=135,
                    disabled=is_leave,
                    placeholder="Enter one point per line...",
                    key="f_priorities",
                )
                sessions_val = st.text_area(
                    "2. Classroom Sessions Conducted (optional)",
                    height=95,
                    disabled=is_leave,
                    placeholder="e.g.:\n5 sessions conducted (Grades 6, 7, 8)",
                    key="f_sessions",
                )
            with col_right:
                contributions_val = st.text_area(
                    "3. Other Contributions of the Day",
                    height=135,
                    disabled=is_leave,
                    placeholder="Enter one point per line...",
                    key="f_contributions",
                )
                next_plan_val = st.text_area(
                    "4. Plan for the Next Day *",
                    height=95,
                    disabled=is_leave,
                    placeholder="Enter one point per line...",
                    key="f_next_plan",
                )

            submitted = st.form_submit_button(
                "💾 Save My Daily Update",
                type="primary",
                use_container_width=True,
            )

        if submitted:
            if not is_leave and not priorities_val.strip():
                st.error("Please enter at least one item in **Key Priorities Addressed for the Day** (or toggle On Leave).")
            elif not is_leave and not next_plan_val.strip():
                st.error("Please enter your **Plan for the Next Day** (or toggle On Leave).")
            else:
                should_dispatch, done_cnt, total_cnt = db.save_update_and_check_trigger(
                    team_id=current_team_id,
                    target_date=selected_date,
                    member_name=selected_member,
                    is_leave=is_leave,
                    priorities=priorities_val,
                    sessions=sessions_val,
                    contributions=contributions_val,
                    next_plan=next_plan_val,
                )

                if should_dispatch:
                    fresh_updates = db.get_updates_for_date(current_team_id, selected_date)
                    with st.spinner(f"All {role_plural} completed! Generating snapshot & sending strictly to {recipient_label}..."):
                        ok, detail_msg = dispatch_notifications(
                            config=get_notification_config(),
                            team_meta=current_team,
                            report_date=selected_date,
                            team_names=active_roster,
                            updates_by_member=fresh_updates,
                            triggered_by=selected_member,
                        )
                        db.finalize_dispatch_log(
                            team_id=current_team_id,
                            target_date=selected_date,
                            status="SENT" if ok else "FAILED",
                            triggered_by=selected_member,
                            details=detail_msg,
                        )
                    if ok:
                        st.balloons()
                        st.toast(f"🎉 Final update received! Snapshot sent to {recipient_label}.")
                else:
                    st.toast(f"✅ Saved update for {selected_member} ({done_cnt}/{total_cnt} completed).")
                st.rerun()

# ---------------------------------------------------------------------------
# TAB 2: TEAM BOARD & SNAPSHOT DOWNLOAD
# ---------------------------------------------------------------------------
with tab_board:
    st.subheader(f"📊 {current_team['team_name']} Matrix — {selected_date.strftime('%d %b %Y')}")

    png_bytes = generate_snapshot_png(selected_date, active_roster, updates_today, current_team)
    xlsx_bytes = generate_excel_bytes(selected_date, active_roster, updates_today)
    file_slug = current_team_id.upper()

    dl_col1, dl_col2, dl_col3 = st.columns([1.4, 1.4, 2.2])
    with dl_col1:
        st.download_button(
            "📸 Download Snapshot (.png)",
            data=png_bytes,
            file_name=f"{file_slug}_{selected_date.isoformat()}.png",
            mime="image/png",
            type="primary",
            use_container_width=True,
        )
    with dl_col2:
        st.download_button(
            "📥 Download Excel Sheet (.xlsx)",
            data=xlsx_bytes,
            file_name=f"{file_slug}_{selected_date.isoformat()}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )
    with dl_col3:
        st.caption(
            f"🔒 **Privacy & Routing:** Automatic snapshots for this board go **only to {recipient_label}** "
            f"{'(Associate Manager)' if is_rm_board else '(never to Associate Manager or other RMs)'}."
        )

    st.markdown(build_matrix_html(active_roster, updates_today), unsafe_allow_html=True)

    if active_roster:
        with st.expander("🖼️ Preview Generated PNG Snapshot Image", expanded=False):
            st.image(png_bytes, use_container_width=True)

# ---------------------------------------------------------------------------
# TAB 3: SCOPED CONTROLS (Associate Manager for RM Team | Each RM for Their Educators)
# ---------------------------------------------------------------------------
with tab_admin:
    master_pin = get_secret("MANAGER_PIN", "1234")
    team_pin = current_team["team_pin"].strip()

    # First-time onboarding for an RM's Educator workspace (before RM sets their own PIN)
    needs_first_setup = (not is_rm_board) and (not team_pin)

    if needs_first_setup:
        st.subheader(f"🚀 First-Time Setup for {current_team['owner_rm']}'s Educator Portal")
        st.info(
            f"Welcome **{current_team['owner_rm']}**! Paste your private **Google Chat Space Webhook URL** below "
            f"(leave Email blank so snapshots arrive in Google Chat ONLY without inbox clutter) and create your 4-digit RM PIN."
        )
        with st.form(f"first_setup_{current_team_id}"):
            init_webhook = st.text_input(
                f"{current_team['owner_rm']}'s Google Chat Webhook URL (Recommended — Direct GChat Snapshot)",
                placeholder="https://chat.googleapis.com/v1/spaces/.../messages?key=...&token=...",
            )
            init_email = st.text_input(
                "Optional: Email Address (Leave BLANK for Google Chat Snapshot Only)",
                placeholder="Leave blank to skip emails, or enter e.g. devi@cognospace.in",
            )
            init_pin = st.text_input(
                f"Create a 4-Digit PIN for {current_team['owner_rm']} *",
                type="password",
                placeholder="e.g., 4512",
            )
            save_init = st.form_submit_button("✅ Activate My Educator Workspace", type="primary")
        if save_init:
            if not init_webhook.strip() and not init_email.strip():
                st.error("Please enter either a Google Chat Webhook URL (recommended) or an Email Address.")
            elif init_email.strip() and "@" not in init_email:
                st.error("Please enter a valid email address (or leave Email blank to use Google Chat only).")
            elif len(init_pin.strip()) < 4:
                st.error("Please choose a PIN of at least 4 characters.")
            else:
                db.update_team_settings(current_team_id, init_email, init_webhook, init_pin)
                st.success("Educator workspace activated! Unlock below with your new PIN to add your Educators.")
                st.rerun()
    else:
        st.subheader(controls_tab_label)
        pin_prompt = (
            "Enter Associate Manager PIN"
            if is_rm_board
            else f"Enter {current_team['owner_rm']}'s PIN (or Associate Manager Master PIN)"
        )
        entered_pin = st.text_input(pin_prompt, type="password", key=f"pin_{current_team_id}")

        unlocked = (entered_pin == master_pin) if is_rm_board else (
            entered_pin in (team_pin, master_pin) and bool(entered_pin)
        )

        if not unlocked:
            st.info(f"Enter the PIN above to manage the {role_singular} roster, mark leave, or update delivery settings.")
        else:
            if not is_rm_board:
                app_base = get_secret("APP_URL", "").rstrip("/")
                locked_share_url = (
                    f"{app_base}/?team={current_team_id}&lock=1"
                    if app_base
                    else f"?team={current_team_id}&lock=1"
                )
                st.success(
                    f"🔗 **Educator Group Share Link (Locked to {current_team['owner_rm']}'s Team Only):**\n\n"
                    f"`{locked_share_url}`\n\n"
                    f"Share this link with your Educators—it locks the page to **{current_team['owner_rm']}'s Educators** "
                    f"so they cannot switch to the RM portal or other RMs' teams."
                )

            m_col1, m_col2 = st.columns(2)

            with m_col1:
                st.markdown(f"#### 📨 Delivery Settings & Manual Trigger")
                if not is_rm_board:
                    with st.expander(f"✏️ Edit {current_team['owner_rm']}'s Google Chat Webhook / Email / PIN", expanded=False):
                        new_wh = st.text_input(
                            "Google Chat Webhook URL (Recommended — Direct Snapshot in GChat)",
                            value=current_team["webhook_url"],
                            key=f"cfg_wh_{current_team_id}",
                        )
                        new_email = st.text_input(
                            "Optional Email (Leave blank for Google Chat Only)",
                            value=current_team["recipient_email"],
                            key=f"cfg_mail_{current_team_id}",
                        )
                        new_pin = st.text_input(
                            "Change RM PIN (leave blank to keep current PIN)",
                            type="password",
                            key=f"cfg_pin_{current_team_id}",
                        )
                        if st.button("💾 Update Delivery Settings", use_container_width=True):
                            db.update_team_settings(current_team_id, new_email, new_wh, new_pin or None)
                            st.success("Updated delivery settings!")
                            st.rerun()
                    gchat_status = "Connected ✅" if current_team["webhook_url"].strip() else "Not set"
                    mail_status = current_team["recipient_email"].strip() or "Off (GChat Only)"
                    st.caption(
                        f"**Google Chat:** `{gchat_status}` &nbsp;|&nbsp; **Email:** `{mail_status}` (Isolated strictly to {current_team['owner_rm']})"
                    )
                else:
                    gchat_ok = "Connected ✅" if (current_team["webhook_url"] or get_secret("GCHAT_WEBHOOK_URL")).strip() else "Not set"
                    gchat_only = get_secret("GCHAT_ONLY", "").lower() in ("true", "1", "yes")
                    mgr_mail = "Off (GChat-Only Mode)" if gchat_only else (current_team["recipient_email"] or get_secret("MANAGER_EMAIL") or "Off (GChat-Only Mode)")
                    st.caption(f"**Associate Manager GChat:** `{gchat_ok}` &nbsp;|&nbsp; **Email:** `{mgr_mail}`")

                if st.button(
                    f"🚀 Send / Resend Snapshot to {recipient_label} Now",
                    type="primary",
                    use_container_width=True,
                ):
                    with st.spinner(f"Sending snapshot strictly to {recipient_label}..."):
                        ok, msg_detail = dispatch_notifications(
                            config=get_notification_config(),
                            team_meta=current_team,
                            report_date=selected_date,
                            team_names=active_roster,
                            updates_by_member=updates_today,
                            triggered_by=f"{recipient_label} (Manual Trigger)",
                        )
                        db.finalize_dispatch_log(
                            team_id=current_team_id,
                            target_date=selected_date,
                            status="SENT" if ok else "FAILED",
                            triggered_by="Manual Override",
                            details=msg_detail,
                        )
                    if ok:
                        st.success(f"Snapshot dispatched! ({msg_detail})")
                    else:
                        st.warning(msg_detail)

                st.divider()
                st.markdown(f"#### 🏖️ Quick-Mark Leave for a {role_singular}")
                if pending_members:
                    leave_target = st.selectbox(f"Pending {role_singular}", options=pending_members)
                    if st.button(
                        f"Mark {leave_target} as On Leave for {selected_date.strftime('%d %b')}",
                        use_container_width=True,
                    ):
                        should_send, _, _ = db.save_update_and_check_trigger(
                            team_id=current_team_id,
                            target_date=selected_date,
                            member_name=leave_target,
                            is_leave=True,
                            priorities="",
                            sessions="",
                            contributions="",
                            next_plan="",
                        )
                        if should_send:
                            fresh = db.get_updates_for_date(current_team_id, selected_date)
                            ok, detail = dispatch_notifications(
                                get_notification_config(),
                                current_team,
                                selected_date,
                                active_roster,
                                fresh,
                                f"{leave_target} (Leave marked by {recipient_label})",
                            )
                            db.finalize_dispatch_log(
                                current_team_id, selected_date, "SENT" if ok else "FAILED", leave_target, detail
                            )
                        st.rerun()
                else:
                    st.success(f"All active {role_plural} are accounted for on this date.")

            with m_col2:
                st.markdown(f"#### 👥 Active {role_singular} Roster ({current_team['team_name']})")
                st.caption(
                    f"Only **Active** {role_plural} in this list must submit before {recipient_label}'s automatic email triggers."
                )
                all_members = db.get_team_roster(current_team_id, active_only=False)
                for member in all_members:
                    m_name = member["member_name"]
                    curr_active = member["is_active"]
                    new_active = st.checkbox(
                        m_name,
                        value=curr_active,
                        key=f"chk_{current_team_id}_{m_name}",
                    )
                    if new_active != curr_active:
                        db.set_member_active(current_team_id, m_name, new_active)
                        st.rerun()

                st.divider()
                new_member_name = st.text_input(
                    f"Add New {role_singular} to {current_team['team_name']}",
                    placeholder="e.g., Abhiram" if not is_rm_board else "e.g., Aman",
                    key=f"add_input_{current_team_id}",
                )
                if st.button(f"➕ Add {role_singular}", use_container_width=True):
                    if db.add_team_member(current_team_id, new_member_name):
                        st.success(f"Added {new_member_name.strip()}!")
                        st.rerun()
                    else:
                        st.warning("Please enter a unique, non-empty name.")

            # Associate Manager Overview of all RMs' Educator Teams
            if is_rm_board:
                st.divider()
                with st.expander("🗂️ Admin Directory: Configure RM Google Chat Webhooks, Emails & PINs"):
                    st.caption(
                        "Paste each RM's private Google Chat Space Webhook URL (leave Email blank for GChat-Only mode)."
                    )
                    for t in db.list_teams(include_inactive_rm_teams=True):
                        if t["team_type"] != "EDUCATOR":
                            continue
                        c1, c2, c3, c4, c5 = st.columns([1.0, 2.2, 1.5, 1.0, 0.8])
                        c1.markdown(f"**{t['owner_rm']}**")
                        wh_val = c2.text_input(
                            "GChat Webhook",
                            value=t["webhook_url"],
                            key=f"adm_wh_{t['team_id']}",
                            label_visibility="collapsed",
                            placeholder="https://chat.googleapis.com/v1/spaces/...",
                        )
                        em_val = c3.text_input(
                            "Optional Email",
                            value=t["recipient_email"],
                            key=f"adm_em_{t['team_id']}",
                            label_visibility="collapsed",
                            placeholder="Email (blank = GChat only)",
                        )
                        pin_val = c4.text_input(
                            "PIN",
                            value="",
                            type="password",
                            key=f"adm_pin_{t['team_id']}",
                            label_visibility="collapsed",
                            placeholder="Reset PIN" if t["team_pin"] else "Set PIN",
                        )
                        if c5.button("Save", key=f"adm_btn_{t['team_id']}", use_container_width=True):
                            db.update_team_settings(
                                t["team_id"], em_val, wh_val, pin_val or None
                            )
                            st.success(f"Saved settings for {t['owner_rm']}!")
                            st.rerun()
