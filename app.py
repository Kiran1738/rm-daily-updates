"""
RM Daily Update Portal — Streamlit Web Application
Automates team daily updates and triggers Associate Manager / CEO snapshot delivery
the moment the final active team member submits for the day.
"""

from __future__ import annotations

from datetime import date, datetime
from urllib.parse import quote
from zoneinfo import ZoneInfo

import streamlit as st

from database import DatabaseManager
from exporter import (
    build_matrix_html,
    dispatch_notifications,
    generate_ceo_snapshot_png,
    generate_excel_bytes,
)

IST = ZoneInfo("Asia/Kolkata")

st.set_page_config(
    page_title="RM Daily Update Portal",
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
        "APP_URL",
    ]
    return {k: get_secret(k) for k in keys}


@st.cache_resource
def get_db() -> DatabaseManager:
    return DatabaseManager(get_secret("DATABASE_URL", "rm_updates.db"))


db = get_db()

# Custom modern CSS styling
st.markdown(
    """
    <style>
      .block-container {
        padding-top: 1.6rem;
        padding-bottom: 2.5rem;
        max-width: 1280px;
      }
      .hero-card {
        background: linear-gradient(135deg, #0f172a 0%, #1e293b 100%);
        color: #ffffff;
        padding: 1.35rem 1.6rem;
        border-radius: 14px;
        margin-bottom: 1rem;
        box-shadow: 0 4px 14px rgba(15, 23, 42, 0.12);
      }
      .hero-title {
        font-size: 1.55rem;
        font-weight: 700;
        margin: 0;
        letter-spacing: -0.01em;
      }
      .hero-sub {
        color: #cbd5e1;
        font-size: 0.92rem;
        margin-top: 0.25rem;
      }
      .pill-wrap {
        display: flex;
        flex-wrap: wrap;
        gap: 8px;
        margin: 0.75rem 0 0.5rem 0;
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

today_ist = datetime.now(IST).date()

# Top header + date selector
hdr_col, date_col = st.columns([3.6, 1.1])
with date_col:
    selected_date: date = st.date_input(
        "Report Date (IST)",
        value=today_ist,
        max_value=today_ist,
        help="Defaults to today in IST. Select an earlier date to view or update past logs.",
    )

active_roster = [m["rm_name"] for m in db.get_team_roster(active_only=True)]
updates_today = db.get_updates_for_date(selected_date)
dispatch_info = db.get_dispatch_status(selected_date)

completed_rms = [rm for rm in active_roster if rm in updates_today]
pending_rms = [rm for rm in active_roster if rm not in updates_today]
completion_ratio = (len(completed_rms) / len(active_roster)) if active_roster else 0.0

with hdr_col:
    st.markdown(
        f"""
        <div class="hero-card">
          <p class="hero-title">📋 RM Daily Update Portal</p>
          <p class="hero-sub">
            {selected_date.strftime('%A, %d %B %Y')} &nbsp;•&nbsp;
            <strong>{len(completed_rms)} of {len(active_roster)}</strong> active RMs completed
          </p>
        </div>
        """,
        unsafe_allow_html=True,
    )

# Live status pills & progress bar
pills_html = []
for rm in active_roster:
    entry = updates_today.get(rm)
    if not entry:
        pills_html.append(f"<span class='rm-pill pill-pending'>⏳ {rm}</span>")
    elif entry.get("is_leave"):
        pills_html.append(f"<span class='rm-pill pill-leave'>🏖️ {rm} (Leave)</span>")
    else:
        pills_html.append(f"<span class='rm-pill pill-done'>✅ {rm}</span>")

st.markdown(f"<div class='pill-wrap'>{''.join(pills_html)}</div>", unsafe_allow_html=True)
st.progress(completion_ratio)

if dispatch_info and dispatch_info["status"] == "SENT":
    st.markdown(
        f"<div class='status-banner banner-sent'>🚀 <strong>Daily Summary Automatically Sent!</strong> "
        f"Triggered by <strong>{dispatch_info['triggered_by']}</strong> at {dispatch_info['sent_at']} "
        f"({dispatch_info['details']}).</div>",
        unsafe_allow_html=True,
    )
elif dispatch_info and dispatch_info["status"] == "FAILED":
    st.markdown(
        f"<div class='status-banner banner-warn'>⚠️ <strong>All RMs submitted</strong>, but automatic notification returned: "
        f"<em>{dispatch_info['details']}</em>. You can download the CEO Snapshot PNG in Tab 2 or retry from Tab 3.</div>",
        unsafe_allow_html=True,
    )
elif pending_rms:
    st.markdown(
        f"<div class='status-banner banner-wait'>⏳ Waiting on <strong>{len(pending_rms)}</strong> more "
        f"{'person' if len(pending_rms) == 1 else 'people'} ({', '.join(pending_rms)}). "
        f"The report & CEO snapshot PNG will dispatch to the Associate Manager automatically once the last update is saved.</div>",
        unsafe_allow_html=True,
    )

tab_submit, tab_board, tab_admin = st.tabs(
    [
        "✍️ Submit My Update",
        "📊 Team Board & CEO Snapshot",
        "⚙️ Manager Controls",
    ]
)

# ---------------------------------------------------------------------------
# TAB 1: SUBMIT DAILY UPDATE
# ---------------------------------------------------------------------------
with tab_submit:
    if not active_roster:
        st.warning("No active RMs in the roster. Enable team members in the Manager Controls tab.")
    else:
        qp_rm = st.query_params.get("rm", "")
        default_idx = active_roster.index(qp_rm) if qp_rm in active_roster else 0

        top_c1, top_c2 = st.columns([1.4, 2.2])
        with top_c1:
            selected_rm = st.selectbox(
                "Select Your Name",
                options=active_roster,
                index=default_idx,
                key="selected_rm_box",
            )
            if st.query_params.get("rm") != selected_rm:
                st.query_params["rm"] = selected_rm

        existing_entry = updates_today.get(selected_rm)
        state_prefix = f"{selected_date.isoformat()}_{selected_rm}"

        # Initialize editable session keys when switching RM or date
        if st.session_state.get("_loaded_key") != state_prefix:
            st.session_state["_loaded_key"] = state_prefix
            st.session_state["f_leave"] = bool(existing_entry["is_leave"]) if existing_entry else False
            st.session_state["f_priorities"] = existing_entry["priorities"] if existing_entry else ""
            st.session_state["f_sessions"] = existing_entry["sessions"] if existing_entry else ""
            st.session_state["f_contributions"] = existing_entry["contributions"] if existing_entry else ""
            st.session_state["f_next_plan"] = existing_entry["next_plan"] if existing_entry else ""

        prev_date_str, prev_plan_text = db.get_previous_plan(selected_rm, selected_date)

        with top_c2:
            app_base = get_secret("APP_URL", "").rstrip("/")
            shortcut_hint = (
                f"{app_base}/?rm={quote(selected_rm)}"
                if app_base
                else f"?rm={quote(selected_rm)} (bookmark this page in Chrome!)"
            )
            st.caption(f"🔖 **Personal Chrome Shortcut:** `{shortcut_hint}`")
            if existing_entry:
                st.success(f"Last saved at **{existing_entry['updated_at']}** — you can edit and re-save anytime.")
            elif prev_plan_text:
                if st.button(
                    f"✨ Auto-fill Today's Priorities from {prev_date_str}'s 'Plan for Next Day'",
                    use_container_width=True,
                ):
                    st.session_state["f_priorities"] = prev_plan_text
                    st.rerun()

        is_leave = st.toggle(
            "🏖️ I am on Leave today (counts as completed so automatic team dispatch isn't blocked)",
            key="f_leave",
        )

        with st.form("daily_update_form", clear_on_submit=False):
            if is_leave:
                st.info(
                    f"**{selected_rm}** will be marked as **ON LEAVE** for {selected_date.strftime('%d %b %Y')}. "
                    "Click Save below to confirm."
                )
            col_left, col_right = st.columns(2)
            with col_left:
                priorities_val = st.text_area(
                    "1. Key Priorities Addressed for the Day *",
                    height=135,
                    disabled=is_leave,
                    placeholder="Enter one point per line, e.g.:\nVisited Nirmala CBSE School\nWeekly collections call\nCognoQuest Educator Training",
                    key="f_priorities",
                )
                sessions_val = st.text_area(
                    "2. Classroom Sessions Conducted (optional)",
                    height=95,
                    disabled=is_leave,
                    placeholder="e.g.:\n4 classes as per schedule\nGrade 6 & 7 robotics session",
                    key="f_sessions",
                )
            with col_right:
                contributions_val = st.text_area(
                    "3. Other Contributions of the Day",
                    height=135,
                    disabled=is_leave,
                    placeholder="Enter one point per line, e.g.:\nInvoice follow up\nCRM Tracker update\nMid-week video approval",
                    key="f_contributions",
                )
                next_plan_val = st.text_area(
                    "4. Plan for the Next Day *",
                    height=95,
                    disabled=is_leave,
                    placeholder="Enter one point per line, e.g.:\nVisit Accord Chigurawada\nCognoQuest follow up",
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
                    target_date=selected_date,
                    rm_name=selected_rm,
                    is_leave=is_leave,
                    priorities=priorities_val,
                    sessions=sessions_val,
                    contributions=contributions_val,
                    next_plan=next_plan_val,
                )

                if should_dispatch:
                    fresh_updates = db.get_updates_for_date(selected_date)
                    with st.spinner("All RMs completed! Generating CEO snapshot & sending to Associate Manager..."):
                        ok, detail_msg = dispatch_notifications(
                            config=get_notification_config(),
                            report_date=selected_date,
                            team_names=active_roster,
                            updates_by_rm=fresh_updates,
                            triggered_by=selected_rm,
                        )
                        db.finalize_dispatch_log(
                            target_date=selected_date,
                            status="SENT" if ok else "FAILED",
                            triggered_by=selected_rm,
                            details=detail_msg,
                        )
                    if ok:
                        st.balloons()
                        st.toast("🎉 Final update received! Report sent to Associate Manager.")
                else:
                    st.toast(f"✅ Saved update for {selected_rm} ({done_cnt}/{total_cnt} completed).")
                st.rerun()

# ---------------------------------------------------------------------------
# TAB 2: TEAM BOARD & CEO SNAPSHOT
# ---------------------------------------------------------------------------
with tab_board:
    st.subheader(f"📊 Consolidated Team Matrix — {selected_date.strftime('%d %b %Y')}")

    png_bytes = generate_ceo_snapshot_png(selected_date, active_roster, updates_today)
    xlsx_bytes = generate_excel_bytes(selected_date, active_roster, updates_today)

    dl_col1, dl_col2, dl_col3 = st.columns([1.4, 1.4, 2.2])
    with dl_col1:
        st.download_button(
            "📸 Download CEO Snapshot (.png)",
            data=png_bytes,
            file_name=f"RM_Daily_Update_{selected_date.isoformat()}.png",
            mime="image/png",
            type="primary",
            use_container_width=True,
        )
    with dl_col2:
        st.download_button(
            "📥 Download Excel Sheet (.xlsx)",
            data=xlsx_bytes,
            file_name=f"RM_Daily_Update_{selected_date.isoformat()}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
        )
    with dl_col3:
        st.caption(
            "💡 This PNG snapshot is automatically attached to the Associate Manager's email "
            "as soon as the last active RM submits."
        )

    st.markdown(build_matrix_html(active_roster, updates_today), unsafe_allow_html=True)

    with st.expander("🖼️ Preview Generated CEO Snapshot Image (WhatsApp / Email Ready)", expanded=False):
        st.image(png_bytes, use_container_width=True)

# ---------------------------------------------------------------------------
# TAB 3: MANAGER CONTROLS & ROSTER
# ---------------------------------------------------------------------------
with tab_admin:
    st.subheader("⚙️ Associate Manager Controls")
    expected_pin = get_secret("MANAGER_PIN", "1234")
    entered_pin = st.text_input(
        "Enter Manager PIN to unlock controls",
        type="password",
        placeholder="Default local PIN: 1234 (set MANAGER_PIN in Streamlit Secrets)",
    )

    if entered_pin != expected_pin:
        st.info("Enter the Manager PIN above to manage the active RM roster, mark leave for absent members, or manually resend reports.")
    else:
        m_col1, m_col2 = st.columns(2)

        with m_col1:
            st.markdown("#### 🚀 Manual Report Dispatch")
            st.write(
                "Need to send or resend today's snapshot immediately without waiting for remaining entries?"
            )
            if st.button("📨 Send / Resend Snapshot to Associate Manager Now", type="primary", use_container_width=True):
                with st.spinner("Sending report & PNG snapshot..."):
                    ok, msg_detail = dispatch_notifications(
                        config=get_notification_config(),
                        report_date=selected_date,
                        team_names=active_roster,
                        updates_by_rm=updates_today,
                        triggered_by="Associate Manager (Manual Trigger)",
                    )
                    db.finalize_dispatch_log(
                        target_date=selected_date,
                        status="SENT" if ok else "FAILED",
                        triggered_by="Manager Override",
                        details=msg_detail,
                    )
                if ok:
                    st.success(f"Report dispatched! ({msg_detail})")
                else:
                    st.warning(msg_detail)

            st.divider()
            st.markdown("#### 🏖️ Quick-Mark Leave on Behalf of an RM")
            if pending_rms:
                leave_target = st.selectbox("Pending RM", options=pending_rms)
                if st.button(f"Mark {leave_target} as On Leave for {selected_date.strftime('%d %b')}", use_container_width=True):
                    should_send, _, _ = db.save_update_and_check_trigger(
                        target_date=selected_date,
                        rm_name=leave_target,
                        is_leave=True,
                        priorities="",
                        sessions="",
                        contributions="",
                        next_plan="",
                    )
                    if should_send:
                        fresh = db.get_updates_for_date(selected_date)
                        ok, detail = dispatch_notifications(
                            get_notification_config(), selected_date, active_roster, fresh, f"{leave_target} (Leave marked by Manager)"
                        )
                        db.finalize_dispatch_log(selected_date, "SENT" if ok else "FAILED", leave_target, detail)
                    st.rerun()
            else:
                st.success("All active RMs are already accounted for on this date.")

        with m_col2:
            st.markdown("#### 👥 Active Team Roster")
            st.caption("Only **Active** RMs are required before automatic end-of-day dispatch triggers.")
            all_members = db.get_team_roster(active_only=False)
            for member in all_members:
                rm_n = member["rm_name"]
                curr_active = member["is_active"]
                new_active = st.checkbox(
                    f"{rm_n}",
                    value=curr_active,
                    key=f"roster_chk_{rm_n}",
                )
                if new_active != curr_active:
                    db.set_member_active(rm_n, new_active)
                    st.rerun()

            st.divider()
            new_rm_name = st.text_input("Add New Team Member", placeholder="e.g., Aman")
            if st.button("➕ Add to Roster", use_container_width=True):
                if db.add_team_member(new_rm_name):
                    st.success(f"Added {new_rm_name.strip()} to active roster!")
                    st.rerun()
                else:
                    st.warning("Please enter a unique, non-empty name.")
