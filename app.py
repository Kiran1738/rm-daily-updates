"""
CognoSpace Daily Update Portal (V6 — High-Speed Pooled/Cached Engine, JS Orbital Loader & Resignation Delete Flow)
Key V6 Upgrades:
  1. Fast Loading Architecture:
     - Uses single-round-trip batched DB reads (`get_login_directory`, `get_team_dashboard_bundle`) over
       persistent pooled connections.
     - `@st.cache_data` caches cropped logo encoding and PNG/Excel snapshot rendering so tab switches and
       form edits avoid redundant image/workbook CPU work.
     - `@st.fragment` isolates interactive sign-in dropdown switches so the hero canvas doesn't reload on every click.
  2. Interactive JavaScript Orbital Loading Animation:
     - Injects a theme-adaptive top laser progress bar + translucent CognoSpace dual-ring orbital loader into the
       app viewport during initial boot and whenever network/database/snapshot tasks run.
  3. Safe Resignation / Deletion Modals (`@st.dialog`):
     - RMs can permanently delete resigned Educators (with confirmation + optional history retention).
     - Associate Manager can permanently delete resigned RMs and seamlessly reassign their Educators (with PINs
       and history) to another active RM in one click.
"""

from __future__ import annotations

import base64
import importlib
import io
import json
import os
from datetime import date, datetime
from zoneinfo import ZoneInfo

import streamlit as st
import streamlit.components.v1 as components
from PIL import Image

import database as db_module
from database import RM_TEAM_ID, SCHEMA_VERSION, DatabaseManager, make_edu_team_id
from exporter import (
    LOGO_CANDIDATES,
    build_matrix_html,
    dispatch_notifications,
    generate_excel_bytes,
    generate_snapshot_png,
)

IST = ZoneInfo("Asia/Kolkata")

st.set_page_config(
    page_title="CognoSpace • Daily Update Portal",
    page_icon="🚀",
    layout="wide",
    initial_sidebar_state="collapsed",
)

# Graceful decorator fallbacks in case an older local Streamlit (<1.37) is used
_fragment_decorator = getattr(st, "fragment", lambda fn: fn)
_has_dialog = hasattr(st, "dialog")


def get_secret(key: str, default: str = "") -> str:
    try:
        val = st.secrets.get(key, default)
        return str(val) if val is not None else default
    except Exception:
        return default


@st.cache_data(ttl=120, show_spinner=False)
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


@st.cache_resource(show_spinner=False)
def _create_cached_db(db_url: str, schema_ver: str) -> DatabaseManager:
    return DatabaseManager(db_url)


def get_db() -> DatabaseManager:
    """
    Self-healing DB loader: clears stale `@st.cache_resource` objects automatically
    if Streamlit Cloud hot-reloads `app.py` after a GitHub commit.
    """
    db_url = get_secret("DATABASE_URL", "rm_updates.db")
    instance = _create_cached_db(db_url, SCHEMA_VERSION)
    required_methods = (
        "get_login_directory",
        "get_team_dashboard_bundle",
        "delete_team_member",
        "delete_rm_member",
    )
    if not all(hasattr(instance, m) for m in required_methods):
        st.cache_resource.clear()
        importlib.reload(db_module)
        return db_module.DatabaseManager(db_url)
    return instance


db = get_db()

# Keep everyone on the single clean main link
if st.query_params:
    st.query_params.clear()


@st.cache_data(ttl=3600, show_spinner=False)
def resolve_logo_src() -> str:
    """
    Cached logo loader: trims transparent margins and base64-encodes `cognospace_logo.png` / `logo.png`
    once per hour in RAM instead of hitting disk + Pillow on every rerun.
    """
    secret_logo = get_secret("LOGO_URL", "").strip()
    if secret_logo.startswith(("http://", "https://", "data:image/")):
        return secret_logo

    candidates = list(LOGO_CANDIDATES) + [
        "cognospace_logo.svg",
        "logo.svg",
        "assets/cognospace_logo.svg",
    ]
    for path in candidates:
        if os.path.isfile(path):
            try:
                ext = os.path.splitext(path)[1].lower()
                if ext == ".svg":
                    with open(path, "rb") as f:
                        b64 = base64.b64encode(f.read()).decode("ascii")
                    return f"data:image/svg+xml;base64,{b64}"

                img = Image.open(path).convert("RGBA")
                bbox = img.getchannel("A").getbbox()
                if bbox:
                    img = img.crop(bbox)
                buf = io.BytesIO()
                img.save(buf, format="PNG", optimize=True)
                b64 = base64.b64encode(buf.getvalue()).decode("ascii")
                return f"data:image/png;base64,{b64}"
            except Exception:
                continue
    return ""


@st.cache_data(max_entries=24, show_spinner=False)
def build_cached_board_exports(
    report_date_iso: str,
    roster_tuple: tuple[str, ...],
    updates_json: str,
    team_meta_json: str,
    revision_number: int,
    triggered_by: str,
) -> tuple[bytes, bytes, str]:
    """
    Caches PNG snapshot bytes, Excel workbook bytes, and HTML matrix table by content signature
    so viewing tabs avoids re-running Pillow/openpyxl unless an update actually changed.
    """
    r_date = date.fromisoformat(report_date_iso)
    roster_list = list(roster_tuple)
    updates_dict = json.loads(updates_json)
    team_meta = json.loads(team_meta_json)

    png_bytes = generate_snapshot_png(
        report_date=r_date,
        team_names=roster_list,
        updates_by_member=updates_dict,
        team_meta=team_meta,
        revision_number=revision_number,
        triggered_by=triggered_by,
    )
    xlsx_bytes = generate_excel_bytes(r_date, roster_list, updates_dict)
    matrix_html = build_matrix_html(roster_list, updates_dict, for_email=False)
    return png_bytes, xlsx_bytes, matrix_html


# ---------------------------------------------------------------------------
# JAVASCRIPT ORBITAL LOADING OVERLAY & TOP PROGRESS BAR
# ---------------------------------------------------------------------------
def inject_js_loading_animation() -> None:
    """
    Mounts a lightweight JavaScript observer into the parent Streamlit window:
    - Shows an instant glowing top progress bar whenever Streamlit starts a rerun or button action.
    - Smoothly fades in a theme-adaptive CognoSpace dual-orbit spinner card on initial boot and on
      any network operation lasting >165ms (e.g. GChat PNG upload or DB wake-up), with fail-safe auto-hide.
    """
    loader_script = """
    <!DOCTYPE html>
    <html><head><meta charset="utf-8"></head><body>
    <script>
      (function() {
        try {
          const pWin = window.parent;
          const pDoc = pWin && pWin.document;
          if (!pDoc || pDoc.getElementById("cs-orbital-loader-root")) return;

          const style = pDoc.createElement("style");
          style.id = "cs-orbital-loader-style";
          style.textContent = `
            #cs-top-bar {
              position: fixed;
              top: 0;
              left: 0;
              height: 3px;
              width: 0%;
              z-index: 999999;
              background: linear-gradient(90deg, #f58220, #38bdf8, #2563eb, #f58220);
              background-size: 200% 100%;
              animation: csBarShimmer 1.2s linear infinite;
              opacity: 0;
              pointer-events: none;
              transition: width 0.25s ease, opacity 0.2s ease;
              box-shadow: 0 0 10px rgba(56, 189, 248, 0.65);
            }
            #cs-top-bar.active {
              opacity: 1;
              width: 82%;
            }
            @keyframes csBarShimmer {
              0% { background-position: 0% 50%; }
              100% { background-position: 200% 50%; }
            }
            #cs-orbital-loader-root {
              position: fixed;
              inset: 0;
              z-index: 999998;
              display: flex;
              align-items: center;
              justify-content: center;
              background: rgba(15, 23, 42, 0.28);
              backdrop-filter: blur(4px);
              -webkit-backdrop-filter: blur(4px);
              opacity: 0;
              pointer-events: none;
              transition: opacity 0.22s ease;
              font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
            }
            #cs-orbital-loader-root.visible {
              opacity: 1;
            }
            .cs-loader-card {
              display: flex;
              align-items: center;
              gap: 15px;
              padding: 14px 22px;
              border-radius: 16px;
              background: rgba(15, 23, 42, 0.9);
              color: #f8fafc;
              border: 1px solid rgba(56, 189, 248, 0.35);
              box-shadow: 0 14px 34px rgba(2, 6, 23, 0.42);
            }
            .cs-loader-card.light {
              background: rgba(255, 255, 255, 0.94);
              color: #0f172a;
              border: 1px solid rgba(37, 99, 235, 0.25);
              box-shadow: 0 12px 30px rgba(15, 23, 42, 0.14);
            }
            .cs-orbit-box {
              position: relative;
              width: 38px;
              height: 38px;
              flex-shrink: 0;
            }
            .cs-ring-outer {
              position: absolute;
              inset: 0;
              border-radius: 50%;
              border: 2.5px solid transparent;
              border-top-color: #f58220;
              border-right-color: #f58220;
              animation: csSpinCw 0.85s cubic-bezier(0.5, 0.15, 0.5, 0.85) infinite;
            }
            .cs-ring-inner {
              position: absolute;
              inset: 6px;
              border-radius: 50%;
              border: 2.5px solid transparent;
              border-bottom-color: #38bdf8;
              border-left-color: #2563eb;
              animation: csSpinCcw 0.7s linear infinite;
            }
            .cs-core-dot {
              position: absolute;
              inset: 14px;
              border-radius: 50%;
              background: linear-gradient(135deg, #f58220, #38bdf8);
              animation: csCorePulse 1.1s ease-in-out infinite alternate;
            }
            @keyframes csSpinCw { to { transform: rotate(360deg); } }
            @keyframes csSpinCcw { to { transform: rotate(-360deg); } }
            @keyframes csCorePulse {
              from { transform: scale(0.82); opacity: 0.75; }
              to { transform: scale(1.12); opacity: 1; }
            }
            .cs-loader-title {
              font-size: 0.9rem;
              font-weight: 700;
              letter-spacing: 0.01em;
              margin: 0;
            }
            .cs-loader-sub {
              font-size: 0.75rem;
              opacity: 0.75;
              margin: 2px 0 0 0;
            }
          `;
          pDoc.head.appendChild(style);

          const topBar = pDoc.createElement("div");
          topBar.id = "cs-top-bar";
          pDoc.body.appendChild(topBar);

          const overlay = pDoc.createElement("div");
          overlay.id = "cs-orbital-loader-root";
          overlay.innerHTML = `
            <div class="cs-loader-card" id="cs-loader-card">
              <div class="cs-orbit-box">
                <div class="cs-ring-outer"></div>
                <div class="cs-ring-inner"></div>
                <div class="cs-core-dot"></div>
              </div>
              <div>
                <p class="cs-loader-title" id="cs-loader-msg">Syncing CognoSpace Portal...</p>
                <p class="cs-loader-sub">Real-time workspace update</p>
              </div>
            </div>
          `;
          pDoc.body.appendChild(overlay);

          function syncCardTheme() {
            try {
              const appEl = pDoc.querySelector('[data-testid="stAppViewContainer"]') || pDoc.body;
              const bg = pWin.getComputedStyle(appEl).backgroundColor || "";
              const m = bg.match(/\\d+/g);
              if (m && m.length >= 3) {
                const lum = 0.299 * (+m[0]) + 0.587 * (+m[1]) + 0.114 * (+m[2]);
                const card = pDoc.getElementById("cs-loader-card");
                if (card) card.className = "cs-loader-card" + (lum > 145 ? " light" : "");
              }
            } catch (e) {}
          }

          let showTimer = null;
          let safetyTimer = null;
          let isBusy = false;

          function startLoading(labelText) {
            syncCardTheme();
            const msgEl = pDoc.getElementById("cs-loader-msg");
            if (msgEl && labelText) msgEl.textContent = labelText;
            topBar.classList.add("active");
            if (isBusy) return;
            isBusy = true;

            clearTimeout(showTimer);
            showTimer = setTimeout(() => {
              if (isBusy) overlay.classList.add("visible");
            }, 165);

            clearTimeout(safetyTimer);
            safetyTimer = setTimeout(stopLoading, 10000);
          }

          function stopLoading() {
            isBusy = false;
            clearTimeout(showTimer);
            clearTimeout(safetyTimer);
            overlay.classList.remove("visible");
            topBar.style.width = "100%";
            setTimeout(() => {
              if (!isBusy) {
                topBar.classList.remove("active");
                topBar.style.width = "";
              }
            }, 220);
          }

          // Smooth initial boot splash (360ms)
          syncCardTheme();
          topBar.classList.add("active");
          overlay.classList.add("visible");
          setTimeout(stopLoading, 360);

          // Trigger immediately when primary / submit buttons are clicked
          pDoc.addEventListener("click", (ev) => {
            const btn = ev.target && ev.target.closest && ev.target.closest("button");
            if (!btn) return;
            const txt = (btn.innerText || "").trim();
            if (txt.includes("Save") || txt.includes("Send") || txt.includes("Sign In") || txt.includes("Set PIN") || txt.includes("Confirm")) {
              startLoading(txt.includes("Save") || txt.includes("Send") ? "Saving & syncing snapshot..." : "Opening workspace...");
            }
          }, true);

          // Watch Streamlit's internal running status indicator
          const observer = new MutationObserver(() => {
            const statusEl = pDoc.querySelector('[data-testid="stStatusWidget"]');
            if (statusEl) {
              if (!isBusy) startLoading("Syncing CognoSpace Portal...");
            } else if (isBusy) {
              stopLoading();
            }
          });
          observer.observe(pDoc.body, { childList: true, subtree: true });
        } catch (err) {}
      })();
    </script>
    </body></html>
    """
    components.html(loader_script, height=0, scrolling=False)


# ---------------------------------------------------------------------------
# GLOBAL THEME-ADAPTIVE & DEVICE-RESPONSIVE CSS
# ---------------------------------------------------------------------------
st.markdown(
    """
    <style>
      .block-container {
        padding-top: 2.9rem !important;
        padding-bottom: 2.6rem !important;
        padding-left: 1.25rem !important;
        padding-right: 1.25rem !important;
        max-width: 1220px !important;
      }

      div[data-testid="stForm"] {
        background: var(--secondary-background-color);
        border: 1px solid rgba(148, 163, 184, 0.26);
        border-radius: 16px;
        padding: 1.2rem 1.25rem !important;
        box-shadow: 0 6px 20px rgba(15, 23, 42, 0.06);
      }

      div[data-testid="stButton"] > button,
      div[data-testid="stFormSubmitButton"] > button,
      div[data-testid="stDownloadButton"] > button {
        min-height: 2.65rem;
        border-radius: 11px;
        font-weight: 600;
        transition: transform 0.14s ease, box-shadow 0.14s ease;
      }
      div[data-testid="stButton"] > button:hover,
      div[data-testid="stFormSubmitButton"] > button:hover,
      div[data-testid="stDownloadButton"] > button:hover {
        transform: translateY(-1px);
      }

      div[data-testid="stTextArea"] textarea {
        border-radius: 11px !important;
        font-size: 0.93rem !important;
        line-height: 1.45 !important;
      }

      div[role="radiogroup"] {
        gap: 0.55rem !important;
        flex-wrap: wrap !important;
      }

      div[data-baseweb="tab-list"] {
        gap: 0.35rem;
        overflow-x: auto;
        -webkit-overflow-scrolling: touch;
        scrollbar-width: none;
      }
      div[data-baseweb="tab-list"]::-webkit-scrollbar {
        display: none;
      }

      .cs-workspace-bar {
        display: flex;
        align-items: center;
        justify-content: space-between;
        flex-wrap: wrap;
        gap: 12px;
        padding: 0.95rem 1.3rem;
        border-radius: 16px;
        background: var(--secondary-background-color);
        border: 1px solid rgba(148, 163, 184, 0.28);
        border-left: 5px solid #3b82f6;
        box-shadow: 0 4px 16px rgba(15, 23, 42, 0.06);
        margin-bottom: 0.75rem;
      }
      .cs-workspace-edu {
        border-left-color: #06b6d4;
      }
      .cs-ws-left {
        display: flex;
        align-items: center;
        gap: 12px;
        min-width: 0;
      }
      .cs-ws-badge {
        width: 40px;
        height: 40px;
        border-radius: 11px;
        display: inline-flex;
        align-items: center;
        justify-content: center;
        background: linear-gradient(135deg, #2563eb, #06b6d4);
        color: #ffffff;
        font-size: 1.2rem;
        flex-shrink: 0;
        box-shadow: 0 4px 12px rgba(37, 99, 235, 0.28);
      }
      .cs-ws-logo-pill {
        background: #ffffff;
        padding: 5px 12px;
        border-radius: 10px;
        border: 1px solid #e2e8f0;
        display: inline-flex;
        align-items: center;
        justify-content: center;
        box-shadow: 0 2px 6px rgba(15, 23, 42, 0.08);
        flex-shrink: 0;
      }
      .cs-ws-logo-pill img {
        max-height: 30px;
        max-width: 145px;
        object-fit: contain;
        display: block;
      }
      .cs-ws-title {
        font-size: 1.2rem;
        font-weight: 700;
        margin: 0;
        color: var(--text-color);
        line-height: 1.25;
      }
      .cs-ws-sub {
        font-size: 0.85rem;
        margin: 2px 0 0 0;
        color: var(--text-color);
        opacity: 0.76;
      }

      .cs-today-lock {
        display: flex;
        align-items: center;
        justify-content: center;
        gap: 6px;
        min-height: 2.65rem;
        padding: 0.45rem 0.9rem;
        border-radius: 11px;
        background: var(--secondary-background-color);
        border: 1px solid rgba(148, 163, 184, 0.3);
        color: var(--text-color);
        font-size: 0.86rem;
        font-weight: 600;
        text-align: center;
      }

      .pill-wrap {
        display: flex;
        flex-wrap: wrap;
        gap: 8px;
        margin: 0.55rem 0 0.55rem 0;
      }
      .rm-pill {
        display: inline-flex;
        align-items: center;
        gap: 6px;
        padding: 5px 13px;
        border-radius: 999px;
        font-size: 0.83rem;
        font-weight: 600;
        color: var(--text-color);
      }
      .pill-done {
        background: rgba(16, 185, 129, 0.16);
        border: 1px solid rgba(16, 185, 129, 0.45);
      }
      .pill-leave {
        background: rgba(245, 158, 11, 0.17);
        border: 1px solid rgba(245, 158, 11, 0.48);
      }
      .pill-pending {
        background: rgba(148, 163, 184, 0.15);
        border: 1px solid rgba(148, 163, 184, 0.36);
        opacity: 0.88;
      }

      .status-banner {
        padding: 0.75rem 1rem;
        border-radius: 12px;
        font-size: 0.88rem;
        font-weight: 500;
        line-height: 1.45;
        margin-bottom: 0.95rem;
        color: var(--text-color);
      }
      .banner-sent {
        background: rgba(16, 185, 129, 0.14);
        border: 1px solid rgba(16, 185, 129, 0.42);
      }
      .banner-wait {
        background: rgba(59, 130, 246, 0.13);
        border: 1px solid rgba(59, 130, 246, 0.38);
      }
      .banner-warn {
        background: rgba(245, 158, 11, 0.15);
        border: 1px solid rgba(245, 158, 11, 0.45);
      }

      @media (max-width: 768px) {
        .block-container {
          padding-top: 2.4rem !important;
          padding-left: 0.8rem !important;
          padding-right: 0.8rem !important;
        }
        div[data-testid="stForm"] {
          padding: 0.95rem 0.9rem !important;
          border-radius: 14px;
        }
        .cs-workspace-bar {
          padding: 0.85rem 1rem;
        }
        .cs-ws-title {
          font-size: 1.05rem;
        }
        .cs-ws-sub {
          font-size: 0.8rem;
        }
        .rm-pill {
          font-size: 0.78rem;
          padding: 4px 10px;
        }
      }
    </style>
    """,
    unsafe_allow_html=True,
)

# Mount the global JavaScript orbital loader observer
inject_js_loading_animation()


# ---------------------------------------------------------------------------
# RESIGNATION / PERMANENT DELETE CONFIRMATION MODALS (`@st.dialog`)
# ---------------------------------------------------------------------------
def _render_delete_educator_body(edu_team_id: str, owner_rm: str, edu_name: str) -> None:
    st.warning(
        f"Remove **{edu_name}** from **{owner_rm}'s Educators**?\n\n"
        f"• They will be removed immediately from the sign-in list and daily pending tracker.\n"
        f"• Past daily snapshots remain intact unless you check the purge option below."
    )
    purge_hist = st.checkbox(
        f"Also delete {edu_name}'s past historical update rows",
        value=False,
        key=f"dlg_purge_edu_{edu_team_id}_{edu_name}",
    )
    c1, c2 = st.columns(2)
    if c1.button("🗑️ Confirm Delete", type="primary", use_container_width=True, key=f"dlg_ok_edu_{edu_name}"):
        db.delete_team_member(edu_team_id, edu_name, purge_history=purge_hist)
        st.session_state.pop("pending_delete_edu", None)
        st.toast(f"🗑️ Removed {edu_name} from {owner_rm}'s Educators.")
        st.rerun()
    if c2.button("Cancel", use_container_width=True, key=f"dlg_cancel_edu_{edu_name}"):
        st.session_state.pop("pending_delete_edu", None)
        st.rerun()


def _render_delete_rm_body(rm_name: str) -> None:
    edu_tid = make_edu_team_id(rm_name)
    assigned_edus = db.get_team_roster(edu_tid, active_only=False)
    other_rms = [
        m["member_name"]
        for m in db.get_team_roster(RM_TEAM_ID, active_only=True)
        if m["member_name"] != rm_name
    ]

    st.warning(
        f"Permanently remove RM **{rm_name}** from the portal?\n\n"
        f"• **{rm_name}** will be removed from the RM roster and daily pending tracker."
    )

    transfer_choice = None
    if assigned_edus:
        edu_list_preview = ", ".join(m["member_name"] for m in assigned_edus)
        st.info(
            f"🎓 **{rm_name}** currently has **{len(assigned_edus)}** Educator(s): *{edu_list_preview}*."
        )
        options = [f"Transfer all to RM {r}" for r in other_rms] + [
            "Do not transfer (delete their Educator roster too)"
        ]
        picked = st.selectbox(
            "What should happen to their Educators?",
            options=options,
            index=0,
            key=f"dlg_xfer_rm_{rm_name}",
        )
        if picked.startswith("Transfer all to RM "):
            transfer_choice = picked.replace("Transfer all to RM ", "", 1)

    purge_hist = st.checkbox(
        f"Also delete {rm_name}'s past historical RM update rows",
        value=False,
        key=f"dlg_purge_rm_{rm_name}",
    )

    c1, c2 = st.columns(2)
    if c1.button("🗑️ Confirm Delete RM", type="primary", use_container_width=True, key=f"dlg_ok_rm_{rm_name}"):
        db.delete_rm_member(
            rm_name=rm_name,
            transfer_to_rm=transfer_choice,
            purge_history=purge_hist,
        )
        st.session_state.pop("pending_delete_rm", None)
        if transfer_choice:
            st.toast(f"🗑️ Removed RM {rm_name} & transferred Educators to {transfer_choice}.")
        else:
            st.toast(f"🗑️ Removed RM {rm_name}.")
        st.rerun()
    if c2.button("Cancel", use_container_width=True, key=f"dlg_cancel_rm_{rm_name}"):
        st.session_state.pop("pending_delete_rm", None)
        st.rerun()


if _has_dialog:
    @st.dialog("🗑️ Remove Resigned Educator")
    def open_delete_educator_dialog(edu_team_id: str, owner_rm: str, edu_name: str) -> None:
        _render_delete_educator_body(edu_team_id, owner_rm, edu_name)

    @st.dialog("🗑️ Remove Resigned RM")
    def open_delete_rm_dialog(rm_name: str) -> None:
        _render_delete_rm_body(rm_name)
else:
    def open_delete_educator_dialog(edu_team_id: str, owner_rm: str, edu_name: str) -> None:
        _render_delete_educator_body(edu_team_id, owner_rm, edu_name)

    def open_delete_rm_dialog(rm_name: str) -> None:
        _render_delete_rm_body(rm_name)


# ---------------------------------------------------------------------------
# INTERACTIVE JAVASCRIPT HERO BANNER + HIGH-CONTRAST COGNOSPACE BRAND PLAQUE
# ---------------------------------------------------------------------------
def render_interactive_cognospace_hero(active_rm_count: int, today_label: str, logo_src: str) -> None:
    logo_src_json = json.dumps(logo_src)
    today_json = json.dumps(today_label)

    hero_html = f"""
    <!DOCTYPE html>
    <html>
    <head>
      <meta name="viewport" content="width=device-width, initial-scale=1.0" />
      <style>
        * {{ box-sizing: border-box; margin: 0; padding: 0; }}
        html, body {{
          width: 100%;
          height: 100%;
          overflow: hidden;
          background: transparent;
          font-family: 'Segoe UI', system-ui, -apple-system, sans-serif;
        }}
        .hero-root {{
          position: relative;
          width: 100%;
          height: 204px;
          border-radius: 18px;
          overflow: hidden;
          transition: background 0.3s ease, border-color 0.3s ease, box-shadow 0.3s ease;
          user-select: none;
        }}
        .hero-root.dark {{
          background: radial-gradient(circle at 18% 20%, rgba(37, 99, 235, 0.28), transparent 55%),
                      radial-gradient(circle at 85% 80%, rgba(6, 182, 212, 0.22), transparent 55%),
                      linear-gradient(135deg, #0b1120 0%, #111827 55%, #0f172a 100%);
          border: 1px solid rgba(56, 189, 248, 0.28);
          box-shadow: 0 10px 28px rgba(2, 6, 23, 0.45);
          color: #f8fafc;
        }}
        .hero-root.light {{
          background: radial-gradient(circle at 18% 20%, rgba(37, 99, 235, 0.13), transparent 55%),
                      radial-gradient(circle at 85% 80%, rgba(6, 182, 212, 0.14), transparent 55%),
                      linear-gradient(135deg, #f8fafc 0%, #eff6ff 55%, #ecfeff 100%);
          border: 1px solid rgba(37, 99, 235, 0.22);
          box-shadow: 0 8px 24px rgba(15, 23, 42, 0.07);
          color: #0f172a;
        }}
        canvas {{
          position: absolute;
          inset: 0;
          width: 100%;
          height: 100%;
          z-index: 1;
        }}
        .hero-content {{
          position: relative;
          z-index: 2;
          height: 100%;
          padding: 18px 26px;
          display: flex;
          flex-direction: column;
          justify-content: space-between;
          pointer-events: none;
        }}
        .top-row {{
          display: flex;
          align-items: center;
          justify-content: space-between;
          gap: 12px;
          flex-wrap: wrap;
        }}
        .brand-wrap {{
          display: inline-flex;
          align-items: center;
          gap: 12px;
        }}
        .logo-plaque {{
          display: inline-flex;
          align-items: center;
          justify-content: center;
          background: #ffffff;
          padding: 7px 15px;
          border-radius: 12px;
          border: 1px solid rgba(226, 232, 240, 0.95);
          box-shadow: 0 4px 14px rgba(15, 23, 42, 0.16);
        }}
        .custom-logo {{
          max-height: 38px;
          max-width: 185px;
          width: auto;
          height: auto;
          object-fit: contain;
          display: block;
        }}
        .fallback-wordmark {{
          display: inline-flex;
          align-items: center;
          gap: 9px;
          background: #ffffff;
          padding: 6px 14px;
          border-radius: 12px;
          border: 1px solid rgba(226, 232, 240, 0.95);
          box-shadow: 0 4px 14px rgba(15, 23, 42, 0.16);
        }}
        .orbit-svg {{
          width: 32px;
          height: 32px;
          flex-shrink: 0;
        }}
        .orbit-ring {{
          transform-origin: 22px 22px;
          animation: spinOrbit 11s linear infinite;
        }}
        @keyframes spinOrbit {{
          from {{ transform: rotate(0deg); }}
          to {{ transform: rotate(360deg); }}
        }}
        .wm-cogno {{
          font-size: 1.08rem;
          font-weight: 800;
          color: #f58220;
          letter-spacing: 0.01em;
        }}
        .wm-space {{
          font-size: 1.08rem;
          font-weight: 800;
          color: #374151;
          letter-spacing: 0.01em;
        }}
        .wm-sub {{
          display: block;
          font-size: 0.63rem;
          font-weight: 600;
          color: #4b5563;
          letter-spacing: 0.04em;
          margin-top: -1px;
        }}
        .live-pill {{
          display: inline-flex;
          align-items: center;
          gap: 7px;
          padding: 6px 13px;
          border-radius: 999px;
          font-size: 0.78rem;
          font-weight: 600;
          backdrop-filter: blur(8px);
        }}
        .dark .live-pill {{
          background: rgba(15, 23, 42, 0.68);
          border: 1px solid rgba(56, 189, 248, 0.32);
          color: #e2e8f0;
        }}
        .light .live-pill {{
          background: rgba(255, 255, 255, 0.85);
          border: 1px solid rgba(37, 99, 235, 0.24);
          color: #1e293b;
        }}
        .pulse-dot {{
          width: 8px;
          height: 8px;
          border-radius: 50%;
          background: #10b981;
          box-shadow: 0 0 0 0 rgba(16, 185, 129, 0.7);
          animation: pulse 2s infinite;
        }}
        @keyframes pulse {{
          0% {{ box-shadow: 0 0 0 0 rgba(16, 185, 129, 0.7); }}
          70% {{ box-shadow: 0 0 0 8px rgba(16, 185, 129, 0); }}
          100% {{ box-shadow: 0 0 0 0 rgba(16, 185, 129, 0); }}
        }}
        .headline-wrap h1 {{
          font-size: 1.45rem;
          font-weight: 800;
          letter-spacing: -0.015em;
          line-height: 1.22;
        }}
        .headline-wrap p {{
          font-size: 0.88rem;
          opacity: 0.82;
          margin-top: 4px;
          line-height: 1.38;
        }}
        .meta-strip {{
          display: flex;
          align-items: center;
          gap: 10px;
          flex-wrap: wrap;
          font-size: 0.78rem;
          opacity: 0.82;
          font-weight: 500;
        }}
        @media (max-width: 600px) {{
          .hero-root {{ height: 214px; border-radius: 14px; }}
          .hero-content {{ padding: 14px 16px; }}
          .logo-plaque {{ padding: 5px 11px; border-radius: 10px; }}
          .custom-logo {{ max-height: 31px; max-width: 145px; }}
          .headline-wrap h1 {{ font-size: 1.16rem; }}
          .headline-wrap p {{ font-size: 0.79rem; }}
          .live-pill {{ font-size: 0.72rem; padding: 4px 10px; }}
        }}
      </style>
    </head>
    <body>
      <div id="heroRoot" class="hero-root dark">
        <canvas id="constellationCanvas"></canvas>
        <div class="hero-content">
          <div class="top-row">
            <div class="brand-wrap" id="brandContainer"></div>
            <div class="live-pill">
              <span class="pulse-dot"></span>
              <span id="clockTxt">IST</span>
            </div>
          </div>

          <div class="headline-wrap">
            <h1 id="greetingTitle">Daily Update Portal</h1>
            <p>Unified STEM Educator, RM &amp; Associate Manager sync — instant Google Chat snapshots.</p>
          </div>

          <div class="meta-strip">
            <span>📅 <strong id="dateLabel"></strong> &nbsp;•&nbsp; 👥 <strong>{active_rm_count} Active RM Teams</strong></span>
          </div>
        </div>
      </div>

      <script>
        (function() {{
          const LOGO_SRC = {logo_src_json};
          const TODAY_STR = {today_json};
          document.getElementById("dateLabel").textContent = TODAY_STR;

          const brandEl = document.getElementById("brandContainer");
          if (LOGO_SRC) {{
            const plaque = document.createElement("div");
            plaque.className = "logo-plaque";
            const img = document.createElement("img");
            img.src = LOGO_SRC;
            img.alt = "CognoSpace";
            img.className = "custom-logo";
            plaque.appendChild(img);
            brandEl.appendChild(plaque);
          }} else {{
            brandEl.innerHTML = `
              <div class="fallback-wordmark">
                <svg class="orbit-svg" viewBox="0 0 44 44" fill="none" xmlns="http://www.w3.org/2000/svg">
                  <circle cx="22" cy="22" r="18" stroke="#f58220" stroke-width="3" stroke-dasharray="85 28"/>
                  <g class="orbit-ring">
                    <ellipse cx="22" cy="22" rx="14" ry="6.5" transform="rotate(-24 22 22)" stroke="#2563eb" stroke-width="2"/>
                    <circle cx="34" cy="17" r="2.8" fill="#f58220"/>
                  </g>
                  <circle cx="22" cy="22" r="7" fill="#374151"/>
                  <circle cx="22" cy="22" r="2.8" fill="#ffffff"/>
                </svg>
                <div>
                  <div><span class="wm-cogno">Cogno</span><span class="wm-space">Space</span></div>
                  <span class="wm-sub">Experiential Learning</span>
                </div>
              </div>
            `;
          }}

          function updateClock() {{
            try {{
              const now = new Date();
              const istTime = new Intl.DateTimeFormat("en-IN", {{
                timeZone: "Asia/Kolkata",
                hour: "2-digit",
                minute: "2-digit",
                second: "2-digit",
                hour12: true
              }}).format(now);
              const hour24 = parseInt(new Intl.DateTimeFormat("en-IN", {{
                timeZone: "Asia/Kolkata",
                hour: "2-digit",
                hour12: false
              }}).format(now), 10);

              let greet = "Good Evening";
              if (hour24 >= 5 && hour24 < 12) greet = "Good Morning";
              else if (hour24 >= 12 && hour24 < 17) greet = "Good Afternoon";

              document.getElementById("clockTxt").textContent = istTime.toUpperCase() + " IST";
              document.getElementById("greetingTitle").textContent = greet + " • Daily Update Portal";
            }} catch (e) {{}}
          }}
          updateClock();
          setInterval(updateClock, 1000);

          const heroRoot = document.getElementById("heroRoot");
          let isDark = true;

          function parseLuminance(rgbStr) {{
            if (!rgbStr) return null;
            const m = rgbStr.match(/\\d+/g);
            if (!m || m.length < 3) return null;
            const r = parseInt(m[0], 10), g = parseInt(m[1], 10), b = parseInt(m[2], 10);
            if (m.length >= 4 && parseFloat(m[3]) === 0) return null;
            return (0.299 * r + 0.587 * g + 0.114 * b);
          }}

          function syncTheme() {{
            let detectedDark = null;
            try {{
              const pDoc = window.parent && window.parent.document;
              if (pDoc) {{
                const appEl = pDoc.querySelector('[data-testid="stAppViewContainer"]') || pDoc.body;
                const bg = window.parent.getComputedStyle(appEl).backgroundColor;
                const lum = parseLuminance(bg);
                if (lum !== null) detectedDark = lum < 140;
              }}
            }} catch (err) {{}}

            if (detectedDark === null && window.matchMedia) {{
              detectedDark = window.matchMedia("(prefers-color-scheme: dark)").matches;
            }}
            isDark = detectedDark !== null ? detectedDark : true;
            heroRoot.className = "hero-root " + (isDark ? "dark" : "light");
          }}
          syncTheme();
          setInterval(syncTheme, 1200);

          const canvas = document.getElementById("constellationCanvas");
          const ctx = canvas.getContext("2d");
          let width = 0, height = 0, dpr = Math.min(window.devicePixelRatio || 1, 2);
          let nodes = [];
          let ripples = [];
          const pointer = {{ x: -9999, y: -9999, active: false }};

          function resizeCanvas() {{
            const rect = heroRoot.getBoundingClientRect();
            width = rect.width;
            height = rect.height;
            canvas.width = width * dpr;
            canvas.height = height * dpr;
            ctx.setTransform(dpr, 0, 0, dpr, 0, 0);

            const targetCount = width < 560 ? 20 : 34;
            if (nodes.length === 0) {{
              for (let i = 0; i < targetCount; i++) {{
                nodes.push({{
                  x: Math.random() * width,
                  y: Math.random() * height,
                  vx: (Math.random() - 0.5) * 0.65,
                  vy: (Math.random() - 0.5) * 0.65,
                  r: 1.8 + Math.random() * 2.2,
                  accent: i % 6 === 0
                }});
              }}
            }}
          }}
          resizeCanvas();
          window.addEventListener("resize", resizeCanvas);

          function setPointer(clientX, clientY) {{
            const rect = heroRoot.getBoundingClientRect();
            pointer.x = clientX - rect.left;
            pointer.y = clientY - rect.top;
            pointer.active = true;
          }}

          heroRoot.addEventListener("mousemove", (e) => setPointer(e.clientX, e.clientY));
          heroRoot.addEventListener("mouseleave", () => {{ pointer.active = false; }});
          heroRoot.addEventListener("click", (e) => {{
            setPointer(e.clientX, e.clientY);
            ripples.push({{ x: pointer.x, y: pointer.y, r: 4, alpha: 0.75 }});
          }});
          heroRoot.addEventListener("touchstart", (e) => {{
            if (e.touches.length > 0) {{
              setPointer(e.touches[0].clientX, e.touches[0].clientY);
              ripples.push({{ x: pointer.x, y: pointer.y, r: 4, alpha: 0.75 }});
            }}
          }}, {{ passive: true }});
          heroRoot.addEventListener("touchmove", (e) => {{
            if (e.touches.length > 0) setPointer(e.touches[0].clientX, e.touches[0].clientY);
          }}, {{ passive: true }});
          heroRoot.addEventListener("touchend", () => {{ pointer.active = false; }});

          function animate() {{
            ctx.clearRect(0, 0, width, height);
            const nodeColor = isDark ? "56, 189, 248" : "37, 99, 235";
            const accentColor = isDark ? "245, 130, 32" : "234, 88, 12";

            for (let i = 0; i < nodes.length; i++) {{
              const n = nodes[i];
              n.x += n.vx;
              n.y += n.vy;
              if (n.x < 0 || n.x > width) n.vx *= -1;
              if (n.y < 0 || n.y > height) n.vy *= -1;

              if (pointer.active) {{
                const dx = pointer.x - n.x;
                const dy = pointer.y - n.y;
                const dist = Math.hypot(dx, dy);
                if (dist < 135 && dist > 1) {{
                  n.x += (dx / dist) * 0.55;
                  n.y += (dy / dist) * 0.55;
                  ctx.beginPath();
                  ctx.moveTo(n.x, n.y);
                  ctx.lineTo(pointer.x, pointer.y);
                  ctx.strokeStyle = `rgba(${{accentColor}}, ${{(1 - dist / 135) * 0.5}})`;
                  ctx.lineWidth = 1.15;
                  ctx.stroke();
                }}
              }}

              for (let j = i + 1; j < nodes.length; j++) {{
                const m = nodes[j];
                const dist = Math.hypot(n.x - m.x, n.y - m.y);
                if (dist < 105) {{
                  ctx.beginPath();
                  ctx.moveTo(n.x, n.y);
                  ctx.lineTo(m.x, m.y);
                  ctx.strokeStyle = `rgba(${{nodeColor}}, ${{(1 - dist / 105) * (isDark ? 0.26 : 0.18)}})`;
                  ctx.lineWidth = 1;
                  ctx.stroke();
                }}
              }}

              ctx.beginPath();
              ctx.arc(n.x, n.y, n.r, 0, Math.PI * 2);
              ctx.fillStyle = n.accent ? `rgba(${{accentColor}}, 0.9)` : `rgba(${{nodeColor}}, 0.78)`;
              ctx.fill();
            }}

            for (let k = ripples.length - 1; k >= 0; k--) {{
              const rp = ripples[k];
              rp.r += 2.4;
              rp.alpha -= 0.018;
              if (rp.alpha <= 0) {{
                ripples.splice(k, 1);
                continue;
              }}
              ctx.beginPath();
              ctx.arc(rp.x, rp.y, rp.r, 0, Math.PI * 2);
              ctx.strokeStyle = `rgba(${{accentColor}}, ${{rp.alpha}})`;
              ctx.lineWidth = 1.8;
              ctx.stroke();
            }}

            requestAnimationFrame(animate);
          }}
          animate();
        }})();
      </script>
    </body>
    </html>
    """
    components.html(hero_html, height=218, scrolling=False)


# ---------------------------------------------------------------------------
# TAILORED `e.g.` PLACEHOLDERS FOR THE 4 NORMAL TEXT BOXES
# ---------------------------------------------------------------------------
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
# REUSABLE COMPONENT: 4-CATEGORY DAILY UPDATE FORM (USES PREFETCHED BUNDLE)
# ---------------------------------------------------------------------------
def render_update_form(
    team_id: str,
    bundle: dict,
    member_name: str,
    role_type: str,
    selected_date: date,
    recipient_label: str,
) -> None:
    updates_for_day = bundle["updates"]
    team_meta = bundle["team_meta"]
    existing_entry = updates_for_day.get(member_name)

    state_key = f"form_{team_id}_{selected_date.isoformat()}_{member_name}"
    if st.session_state.get("_active_form_key") != state_key:
        st.session_state["_active_form_key"] = state_key
        st.session_state["f_leave"] = bool(existing_entry["is_leave"]) if existing_entry else False
        st.session_state["f_priorities"] = existing_entry["priorities"] if existing_entry else ""
        st.session_state["f_sessions"] = existing_entry["sessions"] if existing_entry else ""
        st.session_state["f_contributions"] = existing_entry["contributions"] if existing_entry else ""
        st.session_state["f_next_plan"] = existing_entry["next_plan"] if existing_entry else ""

    # Only query previous day's plan when today's entry hasn't been submitted yet
    prev_date_str, prev_plan_text = (
        (None, "")
        if existing_entry
        else db.get_previous_plan(team_id, member_name, selected_date)
    )

    info_c1, info_c2 = st.columns([2.2, 1.8])
    with info_c1:
        if existing_entry:
            st.success(
                f"✅ Saved at **{existing_entry['updated_at']}** — forgot something today? Edit any box below and click Save again to send an updated snapshot."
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
            fresh_bundle = db.get_team_dashboard_bundle(team_id, selected_date)
            spin_msg = (
                f"Sending updated snapshot (#{rev_num}) to {recipient_label}..."
                if rev_num > 1
                else f"All team updates completed! Sending snapshot to {recipient_label}..."
            )
            with st.spinner(spin_msg):
                ok, detail_msg = dispatch_notifications(
                    config=get_notification_config(),
                    team_meta=fresh_bundle["team_meta"] or team_meta,
                    report_date=selected_date,
                    team_names=fresh_bundle["active_roster"],
                    updates_by_member=fresh_bundle["updates"],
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
# REUSABLE COMPONENTS: STATUS STRIP & CACHED SNAPSHOT BOARD
# ---------------------------------------------------------------------------
def render_status_strip_from_bundle(
    bundle: dict,
    role_singular: str,
    role_plural: str,
    recipient_label: str,
) -> list[str]:
    active_roster = bundle["active_roster"]
    updates_today = bundle["updates"]
    dispatch_info = bundle["dispatch_info"]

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
    return pending_members


def render_board_view_from_bundle(
    bundle: dict,
    selected_date: date,
    recipient_label: str,
) -> None:
    team_meta = bundle["team_meta"]
    active_roster = bundle["active_roster"]
    updates_today = bundle["updates"]
    dispatch_info = bundle["dispatch_info"]

    rev_num = int(dispatch_info.get("revision_count") or 1) if dispatch_info else 1
    trig_by = dispatch_info.get("triggered_by", "") if dispatch_info else ""

    png_bytes, xlsx_bytes, matrix_html = build_cached_board_exports(
        report_date_iso=selected_date.isoformat(),
        roster_tuple=tuple(active_roster),
        updates_json=json.dumps(updates_today, sort_keys=True),
        team_meta_json=json.dumps(team_meta, sort_keys=True),
        revision_number=rev_num,
        triggered_by=trig_by,
    )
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
            f"🔒 Automatic snapshots for this board deliver only to **{recipient_label}** — "
            f"and re-send automatically if anyone updates an entry later on the same day."
        )

    st.markdown(matrix_html, unsafe_allow_html=True)
    if active_roster:
        with st.expander("🖼️ Preview Generated PNG Snapshot Image", expanded=False):
            st.image(png_bytes, use_container_width=True)


# ---------------------------------------------------------------------------
# FAST FRAGMENT SIGN-IN PANEL (ZERO HERO RELOAD WHEN SWITCHING DROPDOWNS)
# ---------------------------------------------------------------------------
LOGO_DATA_SRC = resolve_logo_src()


@_fragment_decorator
def render_fast_login_controls(directory: dict) -> None:
    active_rms: list[str] = directory["active_rms"]
    rm_pins: dict[str, str] = directory["rm_pins"]
    educators_by_rm: dict[str, list[dict]] = directory["educators_by_rm"]

    role_choice = st.radio(
        "Sign in as",
        options=["🎓 Educator", "👔 RM", "🛡️ Associate Manager"],
        horizontal=True,
    )

    # 1. EDUCATOR SIGN-IN
    if role_choice == "🎓 Educator":
        if not active_rms:
            st.warning("No active RMs found. Please ask the Associate Manager to configure the RM roster.")
            return

        sc1, sc2 = st.columns(2)
        with sc1:
            chosen_rm = st.selectbox("Select Your RM", options=active_rms, key="login_edu_rm")
        edu_team_id = make_edu_team_id(chosen_rm)
        edu_roster = educators_by_rm.get(chosen_rm, [])

        if not edu_roster:
            st.info(
                f"No Educators have been added under **{chosen_rm}** yet. "
                f"Please ask **{chosen_rm}** to sign in as RM and add your name under *Manage My Educators*."
            )
            return

        edu_pin_map = {m["member_name"]: m["member_pin"] for m in edu_roster}
        edu_names = list(edu_pin_map.keys())
        with sc2:
            chosen_edu = st.selectbox("Select Your Name", options=edu_names, key="login_edu_name")

        saved_pin = edu_pin_map.get(chosen_edu, "")

        if not saved_pin:
            st.info(f"👋 First time here, **{chosen_edu}**! Create a 4-digit PIN to keep your updates private.")
            with st.form("edu_first_pin_form"):
                pc1, pc2 = st.columns(2)
                new_p1 = pc1.text_input("Create 4-Digit PIN", type="password", placeholder="e.g. 1234")
                new_p2 = pc2.text_input("Confirm 4-Digit PIN", type="password", placeholder="Re-enter PIN")
                ok_btn = st.form_submit_button(
                    "🔐 Set PIN & Open My Update Form",
                    type="primary",
                    use_container_width=True,
                )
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
                login_btn = st.form_submit_button(
                    "✍️ Open My Daily Update",
                    type="primary",
                    use_container_width=True,
                )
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
        saved_rm_pin = rm_pins.get(chosen_rm, "")

        if not saved_rm_pin:
            st.info(f"👋 Welcome **{chosen_rm}**! Create your 4-digit RM PIN to unlock your RM & Educator workspace.")
            with st.form("rm_first_pin_form"):
                rc1, rc2 = st.columns(2)
                rp1 = rc1.text_input("Create 4-Digit RM PIN", type="password", placeholder="e.g. 4512")
                rp2 = rc2.text_input("Confirm 4-Digit RM PIN", type="password", placeholder="Re-enter PIN")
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
                rm_login_btn = st.form_submit_button(
                    "🚀 Sign In to RM Workspace",
                    type="primary",
                    use_container_width=True,
                )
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
            mgr_btn = st.form_submit_button(
                "🛡️ Sign In as Associate Manager",
                type="primary",
                use_container_width=True,
            )
        if mgr_btn:
            if mgr_pin_in.strip() == get_secret("MANAGER_PIN", "1234"):
                st.session_state["auth"] = {"role": "MANAGER", "member_name": "Associate Manager"}
                st.rerun()
            else:
                st.error("Incorrect Associate Manager PIN.")


def render_login_screen() -> None:
    directory = db.get_login_directory()
    today_label = datetime.now(IST).strftime("%a, %d %b %Y")

    _, center_col, _ = st.columns([0.55, 2.6, 0.55])
    with center_col:
        render_interactive_cognospace_hero(
            active_rm_count=len(directory["active_rms"]),
            today_label=today_label,
            logo_src=LOGO_DATA_SRC,
        )
        render_fast_login_controls(directory)


# ===========================================================================
# MAIN ROUTER: STRICT ROLE-ISOLATED VIEWS & DATE RULES
# ===========================================================================
auth = st.session_state.get("auth")

if not auth:
    render_login_screen()
    st.stop()

today_ist = datetime.now(IST).date()
allow_edu_past = get_secret("ALLOW_EDUCATOR_PAST_EDITS", "false").strip().lower() in ("true", "1", "yes")

top_hdr_col, top_date_col, top_out_col = st.columns([3.2, 1.15, 0.8])

with top_date_col:
    if auth["role"] == "EDUCATOR" and not allow_edu_past:
        selected_date: date = today_ist
        st.markdown(
            f"<div class='cs-today-lock'>📅 Today • {today_ist.strftime('%d %b %Y')}</div>",
            unsafe_allow_html=True,
        )
    else:
        selected_date = st.date_input(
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

ws_brand_html = (
    f"<div class='cs-ws-logo-pill'><img src='{LOGO_DATA_SRC}' alt='CognoSpace'/></div>"
    if LOGO_DATA_SRC
    else ""
)

# ---------------------------------------------------------------------------
# VIEW 1: EDUCATOR VIEW (SINGLE FORM ONLY — TODAY-LOCKED & ISOLATED)
# ---------------------------------------------------------------------------
if auth["role"] == "EDUCATOR":
    edu_name = auth["member_name"]
    owner_rm = auth["owner_rm"]
    edu_team_id = auth["team_id"]
    edu_bundle = db.get_team_dashboard_bundle(edu_team_id, selected_date)

    # Sign out cleanly if this Educator was removed while signed in
    if not any(m["member_name"] == edu_name for m in edu_bundle["all_roster"]):
        st.session_state.pop("auth", None)
        st.rerun()

    with top_hdr_col:
        st.markdown(
            f"""
            <div class="cs-workspace-bar cs-workspace-edu">
              <div class="cs-ws-left">
                {ws_brand_html or "<div class='cs-ws-badge'>🎓</div>"}
                <div>
                  <p class="cs-ws-title">Daily Update — {edu_name}</p>
                  <p class="cs-ws-sub">{selected_date.strftime('%A, %d %B %Y')} &nbsp;•&nbsp; Reporting to <strong>RM {owner_rm}</strong></p>
                </div>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    render_update_form(
        team_id=edu_team_id,
        bundle=edu_bundle,
        member_name=edu_name,
        role_type="EDUCATOR",
        selected_date=selected_date,
        recipient_label=f"RM {owner_rm}",
    )

# ---------------------------------------------------------------------------
# VIEW 2: RM VIEW (OWN RM UPDATE + RM BOARD + EDUCATOR MANAGEMENT & DELETE)
# ---------------------------------------------------------------------------
elif auth["role"] == "RM":
    rm_name = auth["member_name"]
    edu_team_id = auth["edu_team_id"]

    rm_bundle = db.get_team_dashboard_bundle(RM_TEAM_ID, selected_date)
    edu_bundle = db.get_team_dashboard_bundle(edu_team_id, selected_date)
    edu_team_meta = edu_bundle["team_meta"]

    if not any(m["member_name"] == rm_name for m in rm_bundle["all_roster"]):
        st.session_state.pop("auth", None)
        st.rerun()

    with top_hdr_col:
        st.markdown(
            f"""
            <div class="cs-workspace-bar">
              <div class="cs-ws-left">
                {ws_brand_html or "<div class='cs-ws-badge'>👔</div>"}
                <div>
                  <p class="cs-ws-title">RM Workspace — {rm_name}</p>
                  <p class="cs-ws-sub">{selected_date.strftime('%A, %d %B %Y')} &nbsp;•&nbsp; Your RM Update &amp; <strong>{rm_name}'s Educators</strong></p>
                </div>
              </div>
            </div>
            """,
            unsafe_allow_html=True,
        )

    t_my_rm, t_rm_board, t_my_edu_board, t_my_edu_cfg = st.tabs(
        [
            "✍️ My RM Daily Update",
            "📊 RM Team Board",
            f"🎓 My Educators ({rm_name})",
            "⚙️ Manage My Educators",
        ]
    )

    with t_my_rm:
        render_status_strip_from_bundle(rm_bundle, "RM", "RMs", "Associate Manager")
        render_update_form(
            team_id=RM_TEAM_ID,
            bundle=rm_bundle,
            member_name=rm_name,
            role_type="RM",
            selected_date=selected_date,
            recipient_label="Associate Manager",
        )

    with t_rm_board:
        render_status_strip_from_bundle(rm_bundle, "RM", "RMs", "Associate Manager")
        render_board_view_from_bundle(rm_bundle, selected_date, "Associate Manager")

    with t_my_edu_board:
        if not edu_team_meta["webhook_url"].strip() and not edu_team_meta["recipient_email"].strip():
            st.warning(
                "⚙️ Paste your **Google Chat Webhook URL** (or email) in the **⚙️ Manage My Educators** tab "
                "so your Educators' snapshot arrives automatically!"
            )
        render_status_strip_from_bundle(edu_bundle, "Educator", "Educators", f"RM {rm_name}")
        if not edu_bundle["active_roster"]:
            st.info("You haven't added any active Educators yet. Open **⚙️ Manage My Educators** to add your team.")
        else:
            render_board_view_from_bundle(edu_bundle, selected_date, f"RM {rm_name}")

    with t_my_edu_cfg:
        edu_active = edu_bundle["active_roster"]
        edu_updates = edu_bundle["updates"]
        edu_pending = [m for m in edu_active if m not in edu_updates]

        col_cfg1, col_cfg2 = st.columns([1.0, 1.15])
        with col_cfg1:
            st.markdown(f"#### 📨 {rm_name}'s Snapshot Delivery Settings")
            with st.form(f"rm_delivery_cfg_{edu_team_id}"):
                wh_in = st.text_input(
                    "Private Google Chat Space Webhook URL (Recommended)",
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
                disp_info = edu_bundle["dispatch_info"]
                next_rev = (int(disp_info["revision_count"]) + 1) if (disp_info and disp_info["status"] == "SENT") else 1
                with st.spinner("Sending Educators' snapshot..."):
                    ok, detail = dispatch_notifications(
                        config=get_notification_config(),
                        team_meta=db.get_team(edu_team_id),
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
                        fresh = db.get_team_dashboard_bundle(edu_team_id, selected_date)
                        ok, detail = dispatch_notifications(
                            get_notification_config(),
                            fresh["team_meta"],
                            selected_date,
                            fresh["active_roster"],
                            fresh["updates"],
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
            st.markdown(f"#### 👥 {rm_name}'s Educators Roster, PIN Reset & Delete")
            st.caption("Uncheck to pause temporarily, or click **🗑️** to permanently remove a resigned Educator.")

            with st.form(f"add_edu_form_{edu_team_id}", clear_on_submit=True):
                ac1, ac2 = st.columns([1.6, 1.2])
                new_edu_name = ac1.text_input("Educator Name", placeholder="e.g. Sri Latha Battu")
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

            for m in edu_bundle["all_roster"]:
                e_name = m["member_name"]
                e_act = m["is_active"]
                has_p = bool(m["member_pin"])
                rc1, rc2, rc3, rc4 = st.columns([1.55, 1.05, 0.85, 0.45])
                new_act = rc1.checkbox(
                    f"{e_name} {'🔐' if has_p else '(No PIN)'}",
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
                if rc3.button("PIN", key=f"edu_rst_btn_{edu_team_id}_{e_name}", use_container_width=True, help=f"Set new PIN for {e_name}"):
                    if len(rst_pin.strip()) >= 4:
                        db.set_member_pin(edu_team_id, e_name, rst_pin.strip())
                        st.toast(f"🔐 Updated PIN for {e_name}!")
                        st.rerun()
                    else:
                        st.warning("PIN must be ≥4 chars.")
                if rc4.button("🗑️", key=f"edu_del_btn_{edu_team_id}_{e_name}", use_container_width=True, help=f"Delete resigned Educator {e_name}"):
                    if _has_dialog:
                        open_delete_educator_dialog(edu_team_id, rm_name, e_name)
                    else:
                        st.session_state["pending_delete_edu"] = (edu_team_id, rm_name, e_name)
                        st.rerun()

            if not _has_dialog and st.session_state.get("pending_delete_edu"):
                tid_p, orm_p, ename_p = st.session_state["pending_delete_edu"]
                open_delete_educator_dialog(tid_p, orm_p, ename_p)

# ---------------------------------------------------------------------------
# VIEW 3: ASSOCIATE MANAGER VIEW (RM BOARD + ADMIN CONTROLS & RM DELETE)
# ---------------------------------------------------------------------------
elif auth["role"] == "MANAGER":
    rm_bundle = db.get_team_dashboard_bundle(RM_TEAM_ID, selected_date)
    rm_team_meta = rm_bundle["team_meta"]

    with top_hdr_col:
        st.markdown(
            f"""
            <div class="cs-workspace-bar">
              <div class="cs-ws-left">
                {ws_brand_html or "<div class='cs-ws-badge'>🛡️</div>"}
                <div>
                  <p class="cs-ws-title">Associate Manager Portal</p>
                  <p class="cs-ws-sub">{selected_date.strftime('%A, %d %B %Y')} &nbsp;•&nbsp; Consolidated RM Daily Updates &amp; CEO Snapshot</p>
                </div>
              </div>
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
        render_status_strip_from_bundle(rm_bundle, "RM", "RMs", "Associate Manager")
        render_board_view_from_bundle(rm_bundle, selected_date, "Associate Manager")

    with tab_mgr_ctrl:
        rm_active = rm_bundle["active_roster"]
        rm_updates = rm_bundle["updates"]
        rm_pending = [m for m in rm_active if m not in rm_updates]

        mc1, mc2 = st.columns([1.0, 1.15])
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
                disp_info = rm_bundle["dispatch_info"]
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
                        fresh = db.get_team_dashboard_bundle(RM_TEAM_ID, selected_date)
                        ok, detail = dispatch_notifications(
                            get_notification_config(),
                            rm_team_meta,
                            selected_date,
                            fresh["active_roster"],
                            fresh["updates"],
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
            st.markdown("#### 👥 Active RM Roster, PIN Reset & Delete")
            st.caption("Uncheck to pause temporarily, or click **🗑️** to remove a resigned RM (with Educator transfer).")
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

            for rm_m in rm_bundle["all_roster"]:
                r_name = rm_m["member_name"]
                r_act = rm_m["is_active"]
                has_p = bool(rm_m["member_pin"])
                c1, c2, c3, c4 = st.columns([1.55, 1.05, 0.85, 0.45])
                n_act = c1.checkbox(
                    f"{r_name} {'🔐' if has_p else '(No PIN)'}",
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
                if c3.button("PIN", key=f"mgr_rm_btn_{r_name}", use_container_width=True, help=f"Set new PIN for RM {r_name}"):
                    if len(r_pin_in.strip()) >= 4:
                        db.set_member_pin(RM_TEAM_ID, r_name, r_pin_in.strip())
                        st.toast(f"🔐 Updated PIN for {r_name}!")
                        st.rerun()
                    else:
                        st.warning("PIN must be ≥4 chars.")
                if c4.button("🗑️", key=f"mgr_rm_del_{r_name}", use_container_width=True, help=f"Delete resigned RM {r_name}"):
                    if _has_dialog:
                        open_delete_rm_dialog(r_name)
                    else:
                        st.session_state["pending_delete_rm"] = r_name
                        st.rerun()

            if not _has_dialog and st.session_state.get("pending_delete_rm"):
                open_delete_rm_dialog(st.session_state["pending_delete_rm"])
