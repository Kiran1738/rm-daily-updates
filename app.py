"""
Daily Update Portal (V4 — Single Main Link & Role-Isolated Access)
1. ONE single link for everyone (Associate Manager, RMs, and Educators) — no separate URLs needed.
2. Educators see ONLY their own daily update form (zero access to other tabs, RM updates, or other RMs' educators).
3. All 4 update boxes are normal text boxes (nothing marked mandatory or optional) with tailored `e.g.` examples.
4. Same-day edits after team completion automatically re-trigger an updated snapshot (`[Updated #2]`, `#3`...).
"""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

import streamlit as st

from database import RM_TEAM_ID, DatabaseManager, make_edu_team_id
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

# Clear any legacy query parameters so everyone stays on the single clean main link
if st.query_params:
    st.query_params.clear()

st.markdown(
    """
    <style>
      .block-container {
        padding-top: 1.4rem;
        padding-bottom: 2.5rem;
        max-width: 1240px;
      }
      .login-shell {
        background: linear-gradient(135deg, #0f172a 0%, #1e3a8a 100%);
        color: #ffffff;
        padding: 1.6rem 1.8rem;
        border-radius: 16px;
        margin-bottom: 1.2rem;
        box-shadow: 0 8px 24px rgba(15, 23, 42, 0.14);
      }
      .hero-card {
        color: #ffffff;
        padding: 1.25rem 1.55rem;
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
        font-size: 1.45rem;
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
        margin: 0.65rem 0 0.5rem 0;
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

# Tailored `e.g.` guides for the 4 normal text boxes (nothing marked mandatory or optional)
EXAMPLES_BY_ROLE = {
    "RM": {
        "priorities": (
            "e.g.\n"
            "Visited Nirmala CBSE School & met Principal\n"
            "Conducted CognoQuest Educator Training\n"
            "Attended weekly collections call"
        ),
        "sessions": (
            "e.g.\n"
            "3 backup sessions conducted (Grades 6 & 7)\n"
            "2 demo classes at BM International School"
        ),
        "contributions": (
            "e.g.\n"
            "Invoice & kits shipment follow-up\n"
            "Updated CRM Tracker & RM Visit Planner\n"
            "Approved mid-week summary videos"
        ),
        "next_plan": (
            "e.g.\n"
            "Visit Accord Chigurawada School\n"
            "Share Non-Educator delivery plans\n"
            "Review monthly school reports"
        ),
    },
    "EDUCATOR": {
        "priorities": (
            "e.g.\n"
            "Prepared & tested Robotics / IoT lab kits for classes\n"
            "Guided students on Science Fair / CognoQuest models\n"
            "Completed Grade 8 practical assessment"
        ),
        "sessions": (
            "e.g.\n"
            "5 classroom sessions conducted (Grades 5, 6, 7, 8)\n"
            "2 hands-on Maker Lab activity sessions"
        ),
        "contributions": (
            "e.g.\n"
            "Uploaded session photos & student attendance tracker\n"
            "Checked 3D printer & component inventory\n"
            "Coordinated timetable with school coordinator"
        ),
        "next_plan": (
            "e.g.\n"
            "Conduct Grade 6 & 9 Robotics sessions\n"
            "Support students with Expo prototype testing\n"
            "Update weekly class delivery sheet"
        ),
    },
}


# ---------------------------------------------------------------------------
# REUSABLE COMPONENT: 4-CATEGORY DAILY UPDATE FORM
# ---------------------------------------------------------------------------
def render_update_form(
    team_id: str,
    team_meta: dict,
    member_name: str,
    role_type: str,
    selected_date: date,
    recipient_label: str,
) -> None:
    active_roster = [m["member_name"] for m in db.get_team_roster(team_id, active_only=True)]
    updates_for_day = db.get_updates_for_date(team_id, selected_date)
    existing_entry = updates_for_day.get(member_name)

    state_key = f"form_{team_id}_{selected_date.isoformat()}_{member_name}"
    if st.session_state.get("_active_form_key") != state_key:
        st.session_state["_active_form_key"] = state_key
        st.session_state["f_leave"] = bool(existing_entry["is_leave"]) if existing_entry else False
        st.session_state["f_priorities"] = existing_entry["priorities"] if existing_entry else ""
        st.session_state["f_sessions"] = existing_entry["sessions"] if existing_entry else ""
        st.session_state["f_contributions"] = existing_entry["contributions"] if existing_entry else ""
        st.session_state["f_next_plan"] = existing_entry["next_plan"] if existing_entry else ""

    prev_date_str, prev_plan_text = db.get_previous_plan(team_id, member_name, selected_date)

    info_c1, info_c2 = st.columns([2.2, 1.8])
    with info_c1:
        if existing_entry:
            st.success(
                f"✅ Saved at **{existing_entry['updated_at']}** — forgot something? Edit any box below and click Save again to update."
            )
        else:
            st.caption("💡 Enter one point per line in whichever boxes apply to your day.")
    with info_c2:
        if (not existing_entry) and prev_plan_text:
            if st.button(
                f"✨ Auto-fill Priorities from {prev_date_str}'s Next-Day Plan",
                use_container_width=True,
                key=f"autofill_{state_key}",
            ):
                st.session_state["f_priorities"] = prev_plan_text
                st.rerun()

    is_leave = st.toggle(
        f"🏖️ I am on Leave on {selected_date.strftime('%d %b %Y')}",
        key="f_leave",
    )

    placeholders = EXAMPLES_BY_ROLE["RM" if role_type == "RM" else "EDUCATOR"]

    with st.form(f"daily_update_form_{team_id}_{member_name}", clear_on_submit=False):
        if is_leave:
            st.info(
                f"**{member_name}** will be recorded as **ON LEAVE** for {selected_date.strftime('%d %b %Y')}. "
                "Click Save below to confirm."
            )

        col_left, col_right = st.columns(2)
        with col_left:
            priorities_val = st.text_area(
                "1. Key Priorities Addressed for the Day",
                height=145,
                disabled=is_leave,
                placeholder=placeholders["priorities"],
                key="f_priorities",
            )
            sessions_val = st.text_area(
                "2. Classroom Sessions Conducted",
                height=115,
                disabled=is_leave,
                placeholder=placeholders["sessions"],
                key="f_sessions",
            )
        with col_right:
            contributions_val = st.text_area(
                "3. Other Contributions of the Day",
                height=145,
                disabled=is_leave,
                placeholder=placeholders["contributions"],
                key="f_contributions",
            )
            next_plan_val = st.text_area(
                "4. Plan for the Next Day",
                height=115,
                disabled=is_leave,
                placeholder=placeholders["next_plan"],
                key="f_next_plan",
            )

        submitted = st.form_submit_button(
            "💾 Save My Daily Update",
            type="primary",
            use_container_width=True,
        )

    if submitted:
        has_any_text = any(
            [
                priorities_val.strip(),
                sessions_val.strip(),
                contributions_val.strip(),
                next_plan_val.strip(),
            ]
        )
        if not is_leave and not has_any_text:
            st.warning("All 4 boxes are currently empty — enter an update in any box (or switch on 'I am on Leave') to save.")
            return

        should_dispatch, done_cnt, total_cnt, rev_num, data_changed = db.save_update_and_check_trigger(
            team_id=team_id,
            target_date=selected_date,
            member_name=member_name,
            is_leave=is_leave,
            priorities=priorities_val,
            sessions=sessions_val,
            contributions=contributions_val,
            next_plan=next_plan_val,
        )

        if should_dispatch:
            fresh_updates = db.get_updates_for_date(team_id, selected_date)
            fresh_team_meta = db.get_team(team_id) or team_meta
            spin_msg = (
                f"Sending updated snapshot (#{rev_num}) to {recipient_label}..."
                if rev_num > 1
                else f"All team updates completed! Sending snapshot to {recipient_label}..."
            )
            with st.spinner(spin_msg):
                ok, detail_msg = dispatch_notifications(
                    config=get_notification_config(),
                    team_meta=fresh_team_meta,
                    report_date=selected_date,
                    team_names=active_roster,
                    updates_by_member=fresh_updates,
                    triggered_by=member_name,
                    revision_number=rev_num,
                )
                db.finalize_dispatch_log(
                    team_id=team_id,
                    target_date=selected_date,
                    status="SENT" if ok else "FAILED",
                    triggered_by=member_name,
                    details=detail_msg,
                    revision_number=rev_num,
                )
            if ok:
                st.balloons()
                toast_txt = (
                    f"🔄 Updated snapshot (#{rev_num}) sent to {recipient_label}!"
                    if rev_num > 1
                    else f"🎉 Final update received! Snapshot sent to {recipient_label}."
                )
                st.toast(toast_txt)
        else:
            if not data_changed and done_cnt == total_cnt:
                st.toast("ℹ️ No new changes detected. Modify any box and save to re-send an updated snapshot.")
            else:
                st.toast(f"✅ Daily update saved for {member_name}!")
        st.rerun()


# ---------------------------------------------------------------------------
# REUSABLE COMPONENT: TEAM STATUS STRIP & SNAPSHOT BOARD
# ---------------------------------------------------------------------------
def render_status_strip(
    team_id: str,
    role_singular: str,
    role_plural: str,
    recipient_label: str,
    selected_date: date,
) -> tuple[list[str], dict[str, dict], list[str]]:
    active_roster = [m["member_name"] for m in db.get_team_roster(team_id, active_only=True)]
    updates_today = db.get_updates_for_date(team_id, selected_date)
    dispatch_info = db.get_dispatch_status(team_id, selected_date)

    completed_members = [m for m in active_roster if m in updates_today]
    pending_members = [m for m in active_roster if m not in updates_today]
    ratio = (len(completed_members) / len(active_roster)) if active_roster else 0.0

    if active_roster:
        pills = []
        for m in active_roster:
            entry = updates_today.get(m)
            if not entry:
                pills.append(f"<span class='rm-pill pill-pending'>⏳ {m}</span>")
            elif entry.get("is_leave"):
                pills.append(f"<span class='rm-pill pill-leave'>🏖️ {m} (Leave)</span>")
            else:
                pills.append(f"<span class='rm-pill pill-done'>✅ {m}</span>")
        st.markdown(f"<div class='pill-wrap'>{''.join(pills)}</div>", unsafe_allow_html=True)
        st.progress(ratio)

        if dispatch_info and dispatch_info["status"] == "SENT":
            rev = int(dispatch_info.get("revision_count") or 1)
            rev_badge = f" (Updated #{rev})" if rev > 1 else ""
            st.markdown(
                f"<div class='status-banner banner-sent'>🚀 <strong>Snapshot Sent to {recipient_label}{rev_badge}!</strong> "
                f"Last triggered by <strong>{dispatch_info['triggered_by']}</strong> at {dispatch_info['sent_at']} "
                f"— <em>{dispatch_info['details']}</em>.</div>",
                unsafe_allow_html=True,
            )
        elif dispatch_info and dispatch_info["status"] == "FAILED":
            st.markdown(
                f"<div class='status-banner banner-warn'>⚠️ <strong>All {role_plural} submitted</strong>, "
                f"but delivery reported: <em>{dispatch_info['details']}</em>.</div>",
                unsafe_allow_html=True,
            )
        elif pending_members:
            st.markdown(
                f"<div class='status-banner banner-wait'>⏳ Waiting on <strong>{len(pending_members)}</strong> "
                f"{role_singular if len(pending_members) == 1 else role_plural} ({', '.join(pending_members)}). "
                f"Snapshot sends automatically to <strong>{recipient_label}</strong> once the final update is saved.</div>",
                unsafe_allow_html=True,
            )
    return active_roster, updates_today, pending_members


def render_board_view(
    team_meta: dict,
    active_roster: list[str],
    updates_today: dict[str, dict],
    selected_date: date,
    recipient_label: str,
) -> None:
    dispatch_info = db.get_dispatch_status(team_meta["team_id"], selected_date)
    rev_num = int(dispatch_info.get("revision_count") or 1) if dispatch_info else 1
    trig_by = dispatch_info.get("triggered_by", "") if dispatch_info else ""

    png_bytes = generate_snapshot_png(
        report_date=selected_date,
        team_names=active_roster,
        updates_by_member=updates_today,
        team_meta=team_meta,
        revision_number=rev_num,
        triggered_by=trig_by,
    )
    xlsx_bytes = generate_excel_bytes(selected_date, active_roster, updates_today)
    file_slug = team_meta["team_id"].upper()

    c1, c2, c3 = st.columns([1.4, 1.4, 2.2])
    with c1:
        st.download_button(
            "📸 Download Snapshot (.png)",
            data=png_bytes,
            file_name=f"{file_slug}_{selected_date.isoformat()}.png",
            mime="image/png",
            type="primary",
            use_container_width=True,
            key=f"dl_png_{team_meta['team_id']}",
        )
    with c2:
        st.download_button(
            "📥 Download Excel (.xlsx)",
            data=xlsx_bytes,
            file_name=f"{file_slug}_{selected_date.isoformat()}.xlsx",
            mime="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            use_container_width=True,
            key=f"dl_xlsx_{team_meta['team_id']}",
        )
    with c3:
        st.caption(
            f"🔒 Automatic snapshots for this board deliver strictly to **{recipient_label}** — "
            f"and re-send automatically if anyone updates an entry later on the same day."
        )

    st.markdown(build_matrix_html(active_roster, updates_today), unsafe_allow_html=True)
    if active_roster:
        with st.expander("🖼️ Preview Generated PNG Snapshot Image", expanded=False):
            st.image(png_bytes, use_container_width=True)


# ---------------------------------------------------------------------------
# SINGLE MAIN LINK SIGN-IN GATE
# ---------------------------------------------------------------------------
def render_login_screen() -> None:
    _, center_col, _ = st.columns([1.0, 2.1, 1.0])
    with center_col:
        st.markdown(
            """
            <div class="login-shell">
              <p class="hero-title">📋 Daily Update Portal</p>
              <p class="hero-sub">One unified portal for Educators, RMs, and Associate Manager. Select your role below to continue.</p>
            </div>
            """,
            unsafe_allow_html=True,
        )

        role_choice = st.radio(
            "Sign in as",
            options=["🎓 Educator", "👔 RM", "🛡️ Associate Manager"],
            horizontal=True,
        )

        active_rms = [m["member_name"] for m in db.get_team_roster(RM_TEAM_ID, active_only=True)]

        # 1. EDUCATOR SIGN-IN
        if role_choice == "🎓 Educator":
            if not active_rms:
                st.warning("No active RMs found. Please ask the Associate Manager to configure the RM roster.")
                return

            chosen_rm = st.selectbox("Select Your RM", options=active_rms, key="login_edu_rm")
            edu_team_id = make_edu_team_id(chosen_rm)
            edu_roster = db.get_team_roster(edu_team_id, active_only=True)

            if not edu_roster:
                st.info(
                    f"No Educators have been added under **{chosen_rm}** yet. "
                    f"Please ask **{chosen_rm}** to sign in as RM and add your name under *Manage My Educators*."
                )
                return

            edu_names = [m["member_name"] for m in edu_roster]
            chosen_edu = st.selectbox("Select Your Name", options=edu_names, key="login_edu_name")
            edu_rec = db.get_member_record(edu_team_id, chosen_edu)
            saved_pin = edu_rec["member_pin"] if edu_rec else ""

            if not saved_pin:
                st.info(f"👋 First time here, **{chosen_edu}**! Create a 4-digit PIN to keep your updates private.")
                with st.form("edu_first_pin_form"):
                    new_p1 = st.text_input("Create 4-Digit PIN", type="password", placeholder="e.g. 1234")
                    new_p2 = st.text_input("Confirm 4-Digit PIN", type="password", placeholder="Re-enter PIN")
                    ok_btn = st.form_submit_button("🔐 Set PIN & Open My Update Form", type="primary", use_container_width=True)
                if ok_btn:
                    if len(new_p1.strip()) < 4:
                        st.error("Please enter at least 4 digits/characters.")
                    elif new_p1.strip() != new_p2.strip():
                        st.error("PINs did not match. Please try again.")
                    else:
                        db.set_member_pin(edu_team_id, chosen_edu, new_p1.strip())
                        st.session_state["auth"] = {
                            "role": "EDUCATOR",
                            "member_name": chosen_edu,
                            "owner_rm": chosen_rm,
                            "team_id": edu_team_id,
                        }
                        st.rerun()
            else:
                with st.form("edu_login_form"):
                    pin_in = st.text_input("Enter Your 4-Digit PIN", type="password")
                    login_btn = st.form_submit_button("✍️ Open My Daily Update", type="primary", use_container_width=True)
                if login_btn:
                    if pin_in.strip() == saved_pin:
                        st.session_state["auth"] = {
                            "role": "EDUCATOR",
                            "member_name": chosen_edu,
                            "owner_rm": chosen_rm,
                            "team_id": edu_team_id,
                        }
                        st.rerun()
                    else:
                        st.error(f"Incorrect PIN. (If you forgot it, ask RM {chosen_rm} to reset your PIN.)")

        # 2. RM SIGN-IN
        elif role_choice == "👔 RM":
            if not active_rms:
                st.warning("No active RMs configured yet.")
                return

            chosen_rm = st.selectbox("Select Your Name (RM)", options=active_rms, key="login_rm_name")
            rm_rec = db.get_member_record(RM_TEAM_ID, chosen_rm)
            edu_team = db.get_team(make_edu_team_id(chosen_rm))
            saved_rm_pin = (
                (rm_rec["member_pin"] if rm_rec else "")
                or (edu_team["team_pin"].strip() if edu_team else "")
            )

            if not saved_rm_pin:
                st.info(f"👋 Welcome **{chosen_rm}**! Create your 4-digit RM PIN to unlock your RM & Educator workspace.")
                with st.form("rm_first_pin_form"):
                    rp1 = st.text_input("Create 4-Digit RM PIN", type="password", placeholder="e.g. 4512")
                    rp2 = st.text_input("Confirm 4-Digit RM PIN", type="password", placeholder="Re-enter PIN")
                    rm_set_btn = st.form_submit_button("🔐 Set RM PIN & Sign In", type="primary", use_container_width=True)
                if rm_set_btn:
                    if len(rp1.strip()) < 4:
                        st.error("Please enter at least 4 digits/characters.")
                    elif rp1.strip() != rp2.strip():
                        st.error("PINs did not match.")
                    else:
                        db.set_member_pin(RM_TEAM_ID, chosen_rm, rp1.strip())
                        st.session_state["auth"] = {
                            "role": "RM",
                            "member_name": chosen_rm,
                            "edu_team_id": make_edu_team_id(chosen_rm),
                        }
                        st.rerun()
            else:
                with st.form("rm_login_form"):
                    rm_pin_in = st.text_input("Enter Your RM PIN", type="password")
                    rm_login_btn = st.form_submit_button("🚀 Sign In to RM Workspace", type="primary", use_container_width=True)
                if rm_login_btn:
                    master_pin = get_secret("MANAGER_PIN", "1234")
                    if rm_pin_in.strip() in (saved_rm_pin, master_pin):
                        st.session_state["auth"] = {
                            "role": "RM",
                            "member_name": chosen_rm,
                            "edu_team_id": make_edu_team_id(chosen_rm),
                        }
                        st.rerun()
                    else:
                        st.error("Incorrect RM PIN. (Ask the Associate Manager if you need a PIN reset.)")

        # 3. ASSOCIATE MANAGER SIGN-IN
        else:
            with st.form("mgr_login_form"):
                mgr_pin_in = st.text_input("Enter Associate Manager PIN", type="password")
                mgr_btn = st.form_submit_button("🛡️ Sign In as Associate Manager", type="primary", use_container_width=True)
            if mgr_btn:
                if mgr_pin_in.strip() == get_secret("MANAGER_PIN", "1234"):
                    st.session_state["auth"] = {"role": "MANAGER", "member_name": "Associate Manager"}
                    st.rerun()
                else:
                    st.error("Incorrect Associate Manager PIN.")


# ===========================================================================
# MAIN ROUTER: ENFORCE STRICT ROLE-BASED VIEW
# ===========================================================================
auth = st.session_state.get("auth")

if not auth:
    render_login_screen()
    st.stop()

today_ist = datetime.now(IST).date()
top_hdr_col, top_date_col, top_out_col = st.columns([3.3, 1.1, 0.7])

with top_date_col:
    selected_date: date = st.date_input(
        "Report Date (IST)",
        value=today_ist,
        max_value=today_ist,
        label_visibility="collapsed",
    )
with top_out_col:
    if st.button("🚪 Sign Out", use_container_width=True):
        st.session_state.pop("auth", None)
        st.session_state.pop("_active_form_key", None)
        st.rerun()

# ---------------------------------------------------------------------------
# VIEW 1: EDUCATOR VIEW (SINGLE FORM ONLY — NO OTHER TABS OR OTHER TEAMS!)
# ---------------------------------------------------------------------------
if auth["role"] == "EDUCATOR":
    edu_name = auth["member_name"]
    owner_rm = auth["owner_rm"]
    edu_team_id = auth["team_id"]
    edu_team_meta = db.get_team(edu_team_id)

    with top_hdr_col:
        st.markdown(
            f"""
            <div class="hero-card hero-edu">
              <p class="hero-title">🎓 Daily Update — {edu_name}</p>
              <p class="hero-sub">
                {selected_date.strftime('%A, %d %B %Y')} &nbsp;•&nbsp;
                Reporting to: <strong>RM {owner_rm}</strong>
              </p>
            </div>
            """,
            unsafe_allow_html=True,
        )

    render_update_form(
        team_id=edu_team_id,
        team_meta=edu_team_meta,
        member_name=edu_name,
        role_type="EDUCATOR",
        selected_date=selected_date,
        recipient_label=f"RM {owner_rm}",
    )

# ---------------------------------------------------------------------------
# VIEW 2: RM VIEW (OWN RM UPDATE + RM BOARD + ONLY THIS RM'S EDUCATORS)
# ---------------------------------------------------------------------------
elif auth["role"] == "RM":
    rm_name = auth["member_name"]
    edu_team_id = auth["edu_team_id"]
    rm_team_meta = db.get_team(RM_TEAM_ID)
    edu_team_meta = db.get_team(edu_team_id)

    with top_hdr_col:
        st.markdown(
            f"""
            <div class="hero-card hero-rm">
              <p class="hero-title">👔 RM Workspace — {rm_name}</p>
              <p class="hero-sub">
                {selected_date.strftime('%A, %d %B %Y')} &nbsp;•&nbsp;
                Submit your RM update & manage <strong>{rm_name}'s Educators</strong>
              </p>
            </div>
            """,
            unsafe_allow_html=True,
        )

    t_my_rm, t_rm_board, t_my_edu_board, t_my_edu_cfg = st.tabs(
        [
            "✍️ My RM Daily Update",
            "📊 RM Team Board",
            f"🎓 My Educators' Updates ({rm_name})",
            "⚙️ Manage My Educators",
        ]
    )

    with t_my_rm:
        render_status_strip(RM_TEAM_ID, "RM", "RMs", "Associate Manager", selected_date)
        render_update_form(
            team_id=RM_TEAM_ID,
            team_meta=rm_team_meta,
            member_name=rm_name,
            role_type="RM",
            selected_date=selected_date,
            recipient_label="Associate Manager",
        )

    with t_rm_board:
        rm_active, rm_updates, _ = render_status_strip(
            RM_TEAM_ID, "RM", "RMs", "Associate Manager", selected_date
        )
        render_board_view(rm_team_meta, rm_active, rm_updates, selected_date, "Associate Manager")

    with t_my_edu_board:
        if not edu_team_meta["webhook_url"].strip() and not edu_team_meta["recipient_email"].strip():
            st.warning(
                f"⚙️ Paste your **Google Chat Webhook URL** (or email) in the **⚙️ Manage My Educators** tab "
                f"so your Educators' snapshot arrives automatically!"
            )
        edu_active, edu_updates, _ = render_status_strip(
            edu_team_id, "Educator", "Educators", f"RM {rm_name}", selected_date
        )
        if not edu_active:
            st.info("You haven't added any active Educators yet. Open **⚙️ Manage My Educators** to add your team.")
        else:
            render_board_view(edu_team_meta, edu_active, edu_updates, selected_date, f"RM {rm_name}")

    with t_my_edu_cfg:
        edu_active, edu_updates, edu_pending = (
            [m["member_name"] for m in db.get_team_roster(edu_team_id, active_only=True)],
            db.get_updates_for_date(edu_team_id, selected_date),
            [],
        )
        edu_pending = [m for m in edu_active if m not in edu_updates]

        col_cfg1, col_cfg2 = st.columns(2)
        with col_cfg1:
            st.markdown(f"#### 📨 {rm_name}'s Snapshot Delivery Settings")
            with st.form(f"rm_delivery_cfg_{edu_team_id}"):
                wh_in = st.text_input(
                    "Private Google Chat Space Webhook URL (Recommended — Zero Inbox Clutter)",
                    value=edu_team_meta["webhook_url"],
                    placeholder="https://chat.googleapis.com/v1/spaces/...",
                )
                em_in = st.text_input(
                    "Optional Email (Leave blank for Google Chat Only)",
                    value=edu_team_meta["recipient_email"],
                    placeholder="Leave blank to skip emails",
                )
                new_rm_pin = st.text_input(
                    "Change Your RM PIN (leave blank to keep current PIN)",
                    type="password",
                )
                if st.form_submit_button("💾 Save Delivery Settings", use_container_width=True):
                    db.update_team_settings(edu_team_id, em_in, wh_in, new_rm_pin or None)
                    st.success("Saved your delivery settings!")
                    st.rerun()

            if st.button(
                f"🚀 Send / Resend Educators' Snapshot to {rm_name} Now",
                type="primary",
                use_container_width=True,
            ):
                fresh_meta = db.get_team(edu_team_id)
                disp_info = db.get_dispatch_status(edu_team_id, selected_date)
                next_rev = (int(disp_info["revision_count"]) + 1) if (disp_info and disp_info["status"] == "SENT") else 1
                with st.spinner("Sending Educators' snapshot..."):
                    ok, detail = dispatch_notifications(
                        config=get_notification_config(),
                        team_meta=fresh_meta,
                        report_date=selected_date,
                        team_names=edu_active,
                        updates_by_member=edu_updates,
                        triggered_by=f"RM {rm_name} (Manual Trigger)",
                        revision_number=next_rev,
                    )
                    db.finalize_dispatch_log(
                        edu_team_id, selected_date, "SENT" if ok else "FAILED", f"RM {rm_name}", detail, next_rev
                    )
                if ok:
                    st.success(f"Snapshot sent! ({detail})")
                else:
                    st.warning(detail)

            st.divider()
            st.markdown("#### 🏖️ Quick-Mark Leave for an Educator")
            if edu_pending:
                lv_edu = st.selectbox("Pending Educator", options=edu_pending)
                if st.button(f"Mark {lv_edu} as On Leave ({selected_date.strftime('%d %b')})", use_container_width=True):
                    should_send, _, _, rev_n, _ = db.save_update_and_check_trigger(
                        edu_team_id, selected_date, lv_edu, True, "", "", "", ""
                    )
                    if should_send:
                        fresh = db.get_updates_for_date(edu_team_id, selected_date)
                        ok, detail = dispatch_notifications(
                            get_notification_config(),
                            db.get_team(edu_team_id),
                            selected_date,
                            edu_active,
                            fresh,
                            f"{lv_edu} (Leave marked by RM {rm_name})",
                            rev_n,
                        )
                        db.finalize_dispatch_log(
                            edu_team_id, selected_date, "SENT" if ok else "FAILED", lv_edu, detail, rev_n
                        )
                    st.rerun()
            elif edu_active:
                st.success("All active Educators in your team have submitted for this date.")

        with col_cfg2:
            st.markdown(f"#### 👥 {rm_name}'s Educators Roster & PIN Reset")
            st.caption("Educators added here sign in from the **same main portal link** and only see their own update form.")

            with st.form(f"add_edu_form_{edu_team_id}", clear_on_submit=True):
                ac1, ac2 = st.columns([1.6, 1.2])
                new_edu_name = ac1.text_input("Educator Name", placeholder="e.g. Abhiram")
                new_edu_pin = ac2.text_input(
                    "Initial 4-Digit PIN (optional)",
                    placeholder="Blank = set on 1st login",
                )
                if st.form_submit_button("➕ Add Educator", use_container_width=True):
                    if new_edu_pin.strip() and len(new_edu_pin.strip()) < 4:
                        st.warning("If setting an initial PIN, use at least 4 characters (or leave blank).")
                    elif db.add_team_member(edu_team_id, new_edu_name, new_edu_pin):
                        st.success(f"Added Educator {new_edu_name.strip()}!")
                        st.rerun()
                    else:
                        st.warning("Please enter a unique, non-empty Educator name.")

            all_edus = db.get_team_roster(edu_team_id, active_only=False)
            for m in all_edus:
                e_name = m["member_name"]
                e_act = m["is_active"]
                has_p = bool(m["member_pin"])
                rc1, rc2, rc3 = st.columns([1.6, 1.2, 1.0])
                new_act = rc1.checkbox(
                    f"{e_name} {'🔐' if has_p else '(No PIN yet)'}",
                    value=e_act,
                    key=f"edu_act_{edu_team_id}_{e_name}",
                )
                if new_act != e_act:
                    db.set_member_active(edu_team_id, e_name, new_act)
                    st.rerun()
                rst_pin = rc2.text_input(
                    "Reset PIN",
                    placeholder="New PIN",
                    type="password",
                    label_visibility="collapsed",
                    key=f"edu_rst_in_{edu_team_id}_{e_name}",
                )
                if rc3.button("Set PIN", key=f"edu_rst_btn_{edu_team_id}_{e_name}", use_container_width=True):
                    if len(rst_pin.strip()) >= 4:
                        db.set_member_pin(edu_team_id, e_name, rst_pin.strip())
                        st.success(f"Updated PIN for {e_name}!")
                        st.rerun()
                    else:
                        st.warning("PIN must be ≥4 chars.")

# ---------------------------------------------------------------------------
# VIEW 3: ASSOCIATE MANAGER VIEW (RM BOARD & CEO SNAPSHOT + ADMIN CONTROLS)
# ---------------------------------------------------------------------------
elif auth["role"] == "MANAGER":
    rm_team_meta = db.get_team(RM_TEAM_ID)

    with top_hdr_col:
        st.markdown(
            f"""
            <div class="hero-card hero-rm">
              <p class="hero-title">🛡️ Associate Manager Portal</p>
              <p class="hero-sub">
                {selected_date.strftime('%A, %d %B %Y')} &nbsp;•&nbsp;
                Consolidated RM Daily Updates & CEO Snapshot
              </p>
            </div>
            """,
            unsafe_allow_html=True,
        )

    tab_mgr_board, tab_mgr_ctrl = st.tabs(
        [
            "📊 RM Team Board & CEO Snapshot",
            "⚙️ Associate Manager Controls",
        ]
    )

    with tab_mgr_board:
        rm_active, rm_updates, rm_pending = render_status_strip(
            RM_TEAM_ID, "RM", "RMs", "Associate Manager", selected_date
        )
        render_board_view(rm_team_meta, rm_active, rm_updates, selected_date, "Associate Manager")

    with tab_mgr_ctrl:
        rm_active = [m["member_name"] for m in db.get_team_roster(RM_TEAM_ID, active_only=True)]
        rm_updates = db.get_updates_for_date(RM_TEAM_ID, selected_date)
        rm_pending = [m for m in rm_active if m not in rm_updates]

        mc1, mc2 = st.columns(2)
        with mc1:
            st.markdown("#### 🚀 Manual RM Report Dispatch")
            gchat_ok = "Connected ✅" if (rm_team_meta["webhook_url"] or get_secret("GCHAT_WEBHOOK_URL")).strip() else "Not set"
            gchat_only = get_secret("GCHAT_ONLY", "").lower() in ("true", "1", "yes")
            mgr_mail = "Off (GChat-Only Mode)" if gchat_only else (rm_team_meta["recipient_email"] or get_secret("MANAGER_EMAIL") or "Off")
            st.caption(f"**Google Chat:** `{gchat_ok}` &nbsp;|&nbsp; **Email:** `{mgr_mail}`")

            if st.button(
                "📨 Send / Resend RM Snapshot Now",
                type="primary",
                use_container_width=True,
            ):
                disp_info = db.get_dispatch_status(RM_TEAM_ID, selected_date)
                next_rev = (int(disp_info["revision_count"]) + 1) if (disp_info and disp_info["status"] == "SENT") else 1
                with st.spinner("Sending RM snapshot..."):
                    ok, msg_detail = dispatch_notifications(
                        config=get_notification_config(),
                        team_meta=rm_team_meta,
                        report_date=selected_date,
                        team_names=rm_active,
                        updates_by_member=rm_updates,
                        triggered_by="Associate Manager (Manual Trigger)",
                        revision_number=next_rev,
                    )
                    db.finalize_dispatch_log(
                        RM_TEAM_ID, selected_date, "SENT" if ok else "FAILED", "Associate Manager", msg_detail, next_rev
                    )
                if ok:
                    st.success(f"Dispatched! ({msg_detail})")
                else:
                    st.warning(msg_detail)

            st.divider()
            st.markdown("#### 🏖️ Quick-Mark Leave for an RM")
            if rm_pending:
                lv_rm = st.selectbox("Pending RM", options=rm_pending)
                if st.button(f"Mark {lv_rm} as On Leave ({selected_date.strftime('%d %b')})", use_container_width=True):
                    should_send, _, _, rev_n, _ = db.save_update_and_check_trigger(
                        RM_TEAM_ID, selected_date, lv_rm, True, "", "", "", ""
                    )
                    if should_send:
                        fresh = db.get_updates_for_date(RM_TEAM_ID, selected_date)
                        ok, detail = dispatch_notifications(
                            get_notification_config(),
                            rm_team_meta,
                            selected_date,
                            rm_active,
                            fresh,
                            f"{lv_rm} (Leave marked by Associate Manager)",
                            rev_n,
                        )
                        db.finalize_dispatch_log(
                            RM_TEAM_ID, selected_date, "SENT" if ok else "FAILED", lv_rm, detail, rev_n
                        )
                    st.rerun()
            else:
                st.success("All active RMs have submitted for this date.")

        with mc2:
            st.markdown("#### 👥 Active RM Roster & PIN Reset")
            with st.form("add_rm_form", clear_on_submit=True):
                rc1, rc2 = st.columns([1.6, 1.2])
                new_rm_n = rc1.text_input("New RM Name", placeholder="e.g. Aman")
                new_rm_p = rc2.text_input("Initial PIN (optional)", placeholder="Blank = set on 1st login")
                if st.form_submit_button("➕ Add RM", use_container_width=True):
                    if new_rm_p.strip() and len(new_rm_p.strip()) < 4:
                        st.warning("PIN must be at least 4 characters (or leave blank).")
                    elif db.add_team_member(RM_TEAM_ID, new_rm_n, new_rm_p):
                        st.success(f"Added RM {new_rm_n.strip()}!")
                        st.rerun()
                    else:
                        st.warning("Please enter a unique, non-empty RM name.")

            for rm_m in db.get_team_roster(RM_TEAM_ID, active_only=False):
                r_name = rm_m["member_name"]
                r_act = rm_m["is_active"]
                has_p = bool(rm_m["member_pin"])
                c1, c2, c3 = st.columns([1.6, 1.2, 1.0])
                n_act = c1.checkbox(
                    f"{r_name} {'🔐' if has_p else '(No PIN yet)'}",
                    value=r_act,
                    key=f"mgr_rm_act_{r_name}",
                )
                if n_act != r_act:
                    db.set_member_active(RM_TEAM_ID, r_name, n_act)
                    st.rerun()
                r_pin_in = c2.text_input(
                    "Reset RM PIN",
                    placeholder="New PIN",
                    type="password",
                    label_visibility="collapsed",
                    key=f"mgr_rm_pin_{r_name}",
                )
                if c3.button("Set PIN", key=f"mgr_rm_btn_{r_name}", use_container_width=True):
                    if len(r_pin_in.strip()) >= 4:
                        db.set_member_pin(RM_TEAM_ID, r_name, r_pin_in.strip())
                        st.success(f"Updated PIN for {r_name}!")
                        st.rerun()
                    else:
                        st.warning("PIN must be ≥4 chars.")
