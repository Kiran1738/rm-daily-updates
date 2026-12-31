"""
Multi-Team Role-Based Database & Re-Trigger Engine (V4).
Key V4 Capabilities:
  1. Single Main Link Auth: Role-isolated PIN management for Associate Manager, RMs, and Educators.
  2. Automatic Re-Trigger on Same-Day Edits: Once all active members of a team have submitted for
     the day, any subsequent edit/update by a member on that day automatically triggers a fresh
     updated snapshot (tracking revision_count: #1, #2, #3...).
  3. Zero-Downtime Auto-Migration from V1, V2, and V3 schemas on both SQLite and Neon PostgreSQL.
"""

from __future__ import annotations

import re
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

RM_TEAM_ID = "rm_team"

DEFAULT_RMS = [
    ("Devi", 1),
    ("Uday", 2),
    ("Vijji", 3),
    ("Pallavi A", 4),
    ("Pallavi G", 5),
    ("Varma", 6),
]


def make_edu_team_id(rm_name: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "_", rm_name.strip().lower()).strip("_")
    return f"edu_{slug}"


class DatabaseManager:
    def __init__(self, db_url: str | None = None):
        raw = (db_url or "").strip()
        self.is_postgres = raw.startswith(("postgres://", "postgresql://"))
        if self.is_postgres:
            self.dsn = raw
            self.sqlite_path = None
        else:
            self.dsn = None
            self.sqlite_path = (
                raw.replace("sqlite:///", "", 1)
                if raw.startswith("sqlite:///")
                else (raw or "rm_updates.db")
            )
        self._init_and_migrate_schema()

    @property
    def ph(self) -> str:
        return "%s" if self.is_postgres else "?"

    @contextmanager
    def transaction(self, write_lock: bool = False):
        if self.is_postgres:
            import psycopg2
            import psycopg2.extras

            conn = psycopg2.connect(self.dsn)
            try:
                with conn:
                    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                        if write_lock:
                            cur.execute("SELECT pg_advisory_xact_lock(948274);")
                        yield cur
            finally:
                conn.close()
        else:
            conn = sqlite3.connect(self.sqlite_path, timeout=20, isolation_level=None)
            conn.row_factory = sqlite3.Row
            try:
                conn.execute("PRAGMA journal_mode=WAL;")
                conn.execute("BEGIN IMMEDIATE;" if write_lock else "BEGIN;")
                cur = conn.cursor()
                yield cur
                conn.execute("COMMIT;")
            except Exception:
                conn.execute("ROLLBACK;")
                raise
            finally:
                conn.close()

    def _table_exists(self, cur, table_name: str) -> bool:
        p = self.ph
        if self.is_postgres:
            cur.execute(
                f"SELECT 1 FROM information_schema.tables WHERE table_schema = 'public' AND table_name = {p};",
                (table_name,),
            )
        else:
            cur.execute(
                f"SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = {p};",
                (table_name,),
            )
        return cur.fetchone() is not None

    def _column_exists(self, cur, table_name: str, column_name: str) -> bool:
        p = self.ph
        if self.is_postgres:
            cur.execute(
                f"""
                SELECT 1 FROM information_schema.columns
                WHERE table_schema = 'public' AND table_name = {p} AND column_name = {p};
                """,
                (table_name, column_name),
            )
            return cur.fetchone() is not None
        cur.execute(f"PRAGMA table_info({table_name});")
        return any(r["name"] == column_name for r in cur.fetchall())

    def _init_and_migrate_schema(self) -> None:
        p = self.ph
        with self.transaction(write_lock=True) as cur:
            # 1. Core tables
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS portal_teams (
                    team_id TEXT PRIMARY KEY,
                    team_name TEXT NOT NULL,
                    team_type TEXT NOT NULL,
                    owner_rm TEXT NOT NULL DEFAULT '',
                    recipient_email TEXT NOT NULL DEFAULT '',
                    webhook_url TEXT NOT NULL DEFAULT '',
                    team_pin TEXT NOT NULL DEFAULT ''
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS portal_members (
                    team_id TEXT NOT NULL,
                    member_name TEXT NOT NULL,
                    display_order INTEGER NOT NULL DEFAULT 99,
                    is_active INTEGER NOT NULL DEFAULT 1,
                    member_pin TEXT NOT NULL DEFAULT '',
                    PRIMARY KEY (team_id, member_name)
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS portal_updates (
                    team_id TEXT NOT NULL,
                    report_date TEXT NOT NULL,
                    member_name TEXT NOT NULL,
                    is_leave INTEGER NOT NULL DEFAULT 0,
                    priorities TEXT NOT NULL DEFAULT '',
                    sessions TEXT NOT NULL DEFAULT '',
                    contributions TEXT NOT NULL DEFAULT '',
                    next_plan TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (team_id, report_date, member_name)
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS portal_dispatch_log (
                    team_id TEXT NOT NULL,
                    report_date TEXT NOT NULL,
                    status TEXT NOT NULL,
                    triggered_by TEXT NOT NULL,
                    sent_at TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT '',
                    revision_count INTEGER NOT NULL DEFAULT 1,
                    PRIMARY KEY (team_id, report_date)
                );
                """
            )

            # 2. Safe V2/V3 -> V4 column upgrades
            if not self._column_exists(cur, "portal_members", "member_pin"):
                cur.execute("ALTER TABLE portal_members ADD COLUMN member_pin TEXT NOT NULL DEFAULT '';")
            if not self._column_exists(cur, "portal_dispatch_log", "revision_count"):
                cur.execute("ALTER TABLE portal_dispatch_log ADD COLUMN revision_count INTEGER NOT NULL DEFAULT 1;")

            # 3. V1 -> V4 migration if portal_teams is empty
            cur.execute(f"SELECT team_id FROM portal_teams WHERE team_id = {p};", (RM_TEAM_ID,))
            if not cur.fetchone():
                cur.execute(
                    f"""
                    INSERT INTO portal_teams (team_id, team_name, team_type, owner_rm, recipient_email, webhook_url, team_pin)
                    VALUES ({p}, 'RM Daily Update', 'RM', '', '', '', '');
                    """,
                    (RM_TEAM_ID,),
                )

                v1_members = []
                if self._table_exists(cur, "team_members"):
                    cur.execute("SELECT rm_name, display_order, is_active FROM team_members;")
                    v1_members = cur.fetchall()
                    for m in v1_members:
                        cur.execute(
                            f"""
                            INSERT INTO portal_members (team_id, member_name, display_order, is_active, member_pin)
                            VALUES ({p}, {p}, {p}, {p}, '')
                            ON CONFLICT (team_id, member_name) DO NOTHING;
                            """,
                            (RM_TEAM_ID, m["rm_name"], m["display_order"], m["is_active"]),
                        )

                if not v1_members:
                    for name, order in DEFAULT_RMS:
                        cur.execute(
                            f"""
                            INSERT INTO portal_members (team_id, member_name, display_order, is_active, member_pin)
                            VALUES ({p}, {p}, {p}, 1, '')
                            ON CONFLICT (team_id, member_name) DO NOTHING;
                            """,
                            (RM_TEAM_ID, name, order),
                        )

                if self._table_exists(cur, "daily_updates"):
                    cur.execute(
                        "SELECT report_date, rm_name, is_leave, priorities, sessions, contributions, next_plan, updated_at FROM daily_updates;"
                    )
                    for u in cur.fetchall():
                        cur.execute(
                            f"""
                            INSERT INTO portal_updates
                                (team_id, report_date, member_name, is_leave, priorities, sessions, contributions, next_plan, updated_at)
                            VALUES ({p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p})
                            ON CONFLICT (team_id, report_date, member_name) DO NOTHING;
                            """,
                            (
                                RM_TEAM_ID,
                                str(u["report_date"]),
                                u["rm_name"],
                                u["is_leave"],
                                u["priorities"],
                                u["sessions"],
                                u["contributions"],
                                u["next_plan"],
                                u["updated_at"],
                            ),
                        )

                if self._table_exists(cur, "dispatch_log"):
                    cur.execute("SELECT report_date, status, triggered_by, sent_at, details FROM dispatch_log;")
                    for d in cur.fetchall():
                        cur.execute(
                            f"""
                            INSERT INTO portal_dispatch_log
                                (team_id, report_date, status, triggered_by, sent_at, details, revision_count)
                            VALUES ({p}, {p}, {p}, {p}, {p}, {p}, 1)
                            ON CONFLICT (team_id, report_date) DO NOTHING;
                            """,
                            (
                                RM_TEAM_ID,
                                str(d["report_date"]),
                                d["status"],
                                d["triggered_by"],
                                d["sent_at"],
                                d["details"],
                            ),
                        )

            # 4. Ensure every RM has a corresponding Educator Team and sync legacy team_pin -> member_pin
            cur.execute(
                f"SELECT member_name, member_pin FROM portal_members WHERE team_id = {p} ORDER BY display_order ASC;",
                (RM_TEAM_ID,),
            )
            rm_rows = cur.fetchall()
            for r in rm_rows:
                rm_name = r["member_name"]
                rm_member_pin = (r["member_pin"] or "").strip()
                edu_id = make_edu_team_id(rm_name)
                cur.execute(
                    f"""
                    INSERT INTO portal_teams (team_id, team_name, team_type, owner_rm, recipient_email, webhook_url, team_pin)
                    VALUES ({p}, {p}, 'EDUCATOR', {p}, '', '', '')
                    ON CONFLICT (team_id) DO NOTHING;
                    """,
                    (edu_id, f"{rm_name}'s Educators", rm_name),
                )
                # If RM previously set team_pin in V2/V3, sync it so RM login works seamlessly
                cur.execute(f"SELECT team_pin FROM portal_teams WHERE team_id = {p};", (edu_id,))
                t_row = cur.fetchone()
                t_pin = (t_row["team_pin"] or "").strip() if t_row else ""
                if t_pin and not rm_member_pin:
                    cur.execute(
                        f"UPDATE portal_members SET member_pin = {p} WHERE team_id = {p} AND member_name = {p};",
                        (t_pin, RM_TEAM_ID, rm_name),
                    )

    # ------------------------------------------------------------------
    # Authentication & PIN Management (Single Main Link)
    # ------------------------------------------------------------------
    def get_member_record(self, team_id: str, member_name: str) -> dict | None:
        p = self.ph
        with self.transaction() as cur:
            cur.execute(
                f"""
                SELECT team_id, member_name, display_order, is_active, member_pin
                FROM portal_members
                WHERE team_id = {p} AND member_name = {p};
                """,
                (team_id, member_name),
            )
            row = cur.fetchone()
            if not row:
                return None
            return {
                "team_id": row["team_id"],
                "member_name": row["member_name"],
                "display_order": row["display_order"],
                "is_active": bool(row["is_active"]),
                "member_pin": (row["member_pin"] or "").strip(),
            }

    def set_member_pin(self, team_id: str, member_name: str, new_pin: str) -> None:
        clean_pin = new_pin.strip()
        p = self.ph
        with self.transaction(write_lock=True) as cur:
            cur.execute(
                f"UPDATE portal_members SET member_pin = {p} WHERE team_id = {p} AND member_name = {p};",
                (clean_pin, team_id, member_name),
            )
            if team_id == RM_TEAM_ID:
                edu_id = make_edu_team_id(member_name)
                cur.execute(
                    f"UPDATE portal_teams SET team_pin = {p} WHERE team_id = {p};",
                    (clean_pin, edu_id),
                )

    # ------------------------------------------------------------------
    # Team & Roster Management
    # ------------------------------------------------------------------
    def list_teams(self, include_inactive_rm_teams: bool = False) -> list[dict]:
        p = self.ph
        with self.transaction() as cur:
            cur.execute("SELECT * FROM portal_teams ORDER BY team_type DESC, team_name ASC;")
            teams = [dict(r) for r in cur.fetchall()]
            if include_inactive_rm_teams:
                return teams
            cur.execute(
                f"SELECT member_name, display_order, is_active FROM portal_members WHERE team_id = {p};",
                (RM_TEAM_ID,),
            )
            rm_meta = {r["member_name"]: (r["is_active"], r["display_order"]) for r in cur.fetchall()}

        rm_core = [t for t in teams if t["team_id"] == RM_TEAM_ID]
        edu_teams = [
            t
            for t in teams
            if t["team_type"] == "EDUCATOR" and bool(rm_meta.get(t["owner_rm"], (1, 99))[0])
        ]
        edu_teams.sort(key=lambda t: (rm_meta.get(t["owner_rm"], (1, 99))[1], t["owner_rm"]))
        return rm_core + edu_teams

    def get_team(self, team_id: str) -> dict | None:
        p = self.ph
        with self.transaction() as cur:
            cur.execute(f"SELECT * FROM portal_teams WHERE team_id = {p};", (team_id,))
            row = cur.fetchone()
            return dict(row) if row else None

    def update_team_settings(
        self,
        team_id: str,
        recipient_email: str,
        webhook_url: str,
        team_pin: str | None = None,
    ) -> None:
        p = self.ph
        with self.transaction(write_lock=True) as cur:
            cur.execute(f"SELECT owner_rm FROM portal_teams WHERE team_id = {p};", (team_id,))
            t_row = cur.fetchone()
            owner_rm = (t_row["owner_rm"] or "").strip() if t_row else ""

            if team_pin is not None and team_pin.strip():
                clean_pin = team_pin.strip()
                cur.execute(
                    f"""
                    UPDATE portal_teams
                    SET recipient_email = {p}, webhook_url = {p}, team_pin = {p}
                    WHERE team_id = {p};
                    """,
                    (recipient_email.strip(), webhook_url.strip(), clean_pin, team_id),
                )
                if owner_rm:
                    cur.execute(
                        f"UPDATE portal_members SET member_pin = {p} WHERE team_id = {p} AND member_name = {p};",
                        (clean_pin, RM_TEAM_ID, owner_rm),
                    )
            else:
                cur.execute(
                    f"""
                    UPDATE portal_teams
                    SET recipient_email = {p}, webhook_url = {p}
                    WHERE team_id = {p};
                    """,
                    (recipient_email.strip(), webhook_url.strip(), team_id),
                )

    def get_team_roster(self, team_id: str, active_only: bool = True) -> list[dict]:
        p = self.ph
        sql = f"SELECT member_name, display_order, is_active, member_pin FROM portal_members WHERE team_id = {p}"
        if active_only:
            sql += " AND is_active = 1"
        sql += " ORDER BY display_order ASC, member_name ASC;"
        with self.transaction() as cur:
            cur.execute(sql, (team_id,))
            return [
                {
                    "member_name": r["member_name"],
                    "display_order": r["display_order"],
                    "is_active": bool(r["is_active"]),
                    "member_pin": (r["member_pin"] or "").strip(),
                }
                for r in cur.fetchall()
            ]

    def set_member_active(self, team_id: str, member_name: str, is_active: bool) -> None:
        p = self.ph
        with self.transaction(write_lock=True) as cur:
            cur.execute(
                f"UPDATE portal_members SET is_active = {p} WHERE team_id = {p} AND member_name = {p};",
                (1 if is_active else 0, team_id, member_name),
            )

    def add_team_member(self, team_id: str, member_name: str, initial_pin: str = "") -> bool:
        clean = member_name.strip()
        clean_pin = initial_pin.strip()
        if not clean:
            return False
        p = self.ph
        with self.transaction(write_lock=True) as cur:
            cur.execute(
                f"SELECT member_name FROM portal_members WHERE team_id = {p} AND LOWER(member_name) = LOWER({p});",
                (team_id, clean),
            )
            if cur.fetchone():
                return False
            cur.execute(f"SELECT COUNT(*) AS cnt FROM portal_members WHERE team_id = {p};", (team_id,))
            next_order = int(cur.fetchone()["cnt"]) + 1
            cur.execute(
                f"""
                INSERT INTO portal_members (team_id, member_name, display_order, is_active, member_pin)
                VALUES ({p}, {p}, {p}, 1, {p});
                """,
                (team_id, clean, next_order, clean_pin),
            )
            if team_id == RM_TEAM_ID:
                edu_id = make_edu_team_id(clean)
                cur.execute(
                    f"""
                    INSERT INTO portal_teams (team_id, team_name, team_type, owner_rm, recipient_email, webhook_url, team_pin)
                    VALUES ({p}, {p}, 'EDUCATOR', {p}, '', '', {p})
                    ON CONFLICT (team_id) DO NOTHING;
                    """,
                    (edu_id, f"{clean}'s Educators", clean, clean_pin),
                )
        return True

    # ------------------------------------------------------------------
    # Daily Updates & Same-Day Change Re-Trigger Engine
    # ------------------------------------------------------------------
    def get_updates_for_date(self, team_id: str, target_date: date) -> dict[str, dict]:
        p = self.ph
        d_str = target_date.isoformat()
        with self.transaction() as cur:
            cur.execute(
                f"SELECT * FROM portal_updates WHERE team_id = {p} AND report_date = {p};",
                (team_id, d_str),
            )
            result = {}
            for r in cur.fetchall():
                item = dict(r)
                item["is_leave"] = bool(item["is_leave"])
                result[item["member_name"]] = item
            return result

    def get_previous_plan(self, team_id: str, member_name: str, before_date: date) -> tuple[str | None, str]:
        p = self.ph
        d_str = before_date.isoformat()
        with self.transaction() as cur:
            cur.execute(
                f"""
                SELECT report_date, next_plan
                FROM portal_updates
                WHERE team_id = {p} AND member_name = {p} AND report_date < {p}
                  AND is_leave = 0 AND TRIM(next_plan) != ''
                ORDER BY report_date DESC
                LIMIT 1;
                """,
                (team_id, member_name, d_str),
            )
            row = cur.fetchone()
            if row:
                return row["report_date"], row["next_plan"].strip()
            return None, ""

    def get_dispatch_status(self, team_id: str, target_date: date) -> dict | None:
        p = self.ph
        with self.transaction() as cur:
            cur.execute(
                f"SELECT * FROM portal_dispatch_log WHERE team_id = {p} AND report_date = {p};",
                (team_id, target_date.isoformat()),
            )
            row = cur.fetchone()
            return dict(row) if row else None

    def save_update_and_check_trigger(
        self,
        team_id: str,
        target_date: date,
        member_name: str,
        is_leave: bool,
        priorities: str,
        sessions: str,
        contributions: str,
        next_plan: str,
    ) -> tuple[bool, int, int, int, bool]:
        """
        Atomically upserts a member's daily update inside `team_id`.
        Trigger rules:
          1. Waits until ALL active members of `team_id` have submitted for `target_date`.
          2. First time 100% completion is reached -> triggers Revision #1.
          3. If 100% completion was ALREADY reached (`SENT`) and any member edits/changes
             their update on the same day -> triggers AGAIN with incremented `revision_count` (#2, #3...)!
        Returns: (should_dispatch, completed_active, total_active, revision_number, data_changed)
        """
        p = self.ph
        d_str = target_date.isoformat()
        now_str = datetime.now(IST).strftime("%Y-%m-%d %I:%M %p IST")

        leave_int = 1 if is_leave else 0
        prio = "" if is_leave else priorities.strip()
        sess = "" if is_leave else sessions.strip()
        contrib = "" if is_leave else contributions.strip()
        plan = "" if is_leave else next_plan.strip()

        should_dispatch = False
        revision_number = 1
        data_changed = True

        with self.transaction(write_lock=True) as cur:
            cur.execute(
                f"""
                SELECT is_leave, priorities, sessions, contributions, next_plan
                FROM portal_updates
                WHERE team_id = {p} AND report_date = {p} AND member_name = {p};
                """,
                (team_id, d_str, member_name),
            )
            prev_row = cur.fetchone()
            if prev_row is not None:
                data_changed = (
                    int(prev_row["is_leave"]) != leave_int
                    or (prev_row["priorities"] or "") != prio
                    or (prev_row["sessions"] or "") != sess
                    or (prev_row["contributions"] or "") != contrib
                    or (prev_row["next_plan"] or "") != plan
                )

            cur.execute(
                f"""
                INSERT INTO portal_updates
                    (team_id, report_date, member_name, is_leave, priorities, sessions, contributions, next_plan, updated_at)
                VALUES ({p}, {p}, {p}, {p}, {p}, {p}, {p}, {p}, {p})
                ON CONFLICT (team_id, report_date, member_name) DO UPDATE SET
                    is_leave = EXCLUDED.is_leave,
                    priorities = EXCLUDED.priorities,
                    sessions = EXCLUDED.sessions,
                    contributions = EXCLUDED.contributions,
                    next_plan = EXCLUDED.next_plan,
                    updated_at = EXCLUDED.updated_at;
                """,
                (team_id, d_str, member_name, leave_int, prio, sess, contrib, plan, now_str),
            )

            cur.execute(
                f"SELECT member_name FROM portal_members WHERE team_id = {p} AND is_active = 1;",
                (team_id,),
            )
            active_members = {r["member_name"] for r in cur.fetchall()}

            cur.execute(
                f"SELECT member_name FROM portal_updates WHERE team_id = {p} AND report_date = {p};",
                (team_id, d_str),
            )
            submitted_members = {r["member_name"] for r in cur.fetchall()}

            completed_active = len(active_members & submitted_members)
            total_active = len(active_members)

            if total_active > 0 and active_members.issubset(submitted_members):
                cur.execute(
                    f"SELECT status, revision_count FROM portal_dispatch_log WHERE team_id = {p} AND report_date = {p};",
                    (team_id, d_str),
                )
                log_row = cur.fetchone()
                curr_status = log_row["status"] if log_row else None
                curr_rev = int(log_row["revision_count"] or 1) if log_row else 0

                if curr_status == "PENDING":
                    should_dispatch = False
                elif curr_status is None or curr_status == "FAILED":
                    revision_number = max(1, curr_rev)
                    cur.execute(
                        f"""
                        INSERT INTO portal_dispatch_log
                            (team_id, report_date, status, triggered_by, sent_at, details, revision_count)
                        VALUES ({p}, {p}, 'PENDING', {p}, {p}, 'Auto-triggered by final team submission', {p})
                        ON CONFLICT (team_id, report_date) DO UPDATE SET
                            status = 'PENDING',
                            triggered_by = EXCLUDED.triggered_by,
                            sent_at = EXCLUDED.sent_at,
                            details = EXCLUDED.details,
                            revision_count = EXCLUDED.revision_count;
                        """,
                        (team_id, d_str, member_name, now_str, revision_number),
                    )
                    should_dispatch = True
                elif curr_status == "SENT" and data_changed:
                    # Re-trigger when a member modifies their update after 100% completion!
                    revision_number = curr_rev + 1
                    cur.execute(
                        f"""
                        UPDATE portal_dispatch_log
                        SET status = 'PENDING',
                            triggered_by = {p},
                            sent_at = {p},
                            details = {p},
                            revision_count = {p}
                        WHERE team_id = {p} AND report_date = {p};
                        """,
                        (
                            member_name,
                            now_str,
                            f"Re-triggered (Update #{revision_number}) after edit by {member_name}",
                            revision_number,
                            team_id,
                            d_str,
                        ),
                    )
                    should_dispatch = True
                else:
                    revision_number = max(1, curr_rev)

        return should_dispatch, completed_active, total_active, revision_number, data_changed

    def finalize_dispatch_log(
        self,
        team_id: str,
        target_date: date,
        status: str,
        triggered_by: str,
        details: str,
        revision_number: int = 1,
    ) -> None:
        p = self.ph
        d_str = target_date.isoformat()
        now_str = datetime.now(IST).strftime("%Y-%m-%d %I:%M %p IST")
        with self.transaction(write_lock=True) as cur:
            cur.execute(
                f"""
                INSERT INTO portal_dispatch_log
                    (team_id, report_date, status, triggered_by, sent_at, details, revision_count)
                VALUES ({p}, {p}, {p}, {p}, {p}, {p}, {p})
                ON CONFLICT (team_id, report_date) DO UPDATE SET
                    status = EXCLUDED.status,
                    triggered_by = EXCLUDED.triggered_by,
                    sent_at = EXCLUDED.sent_at,
                    details = EXCLUDED.details,
                    revision_count = EXCLUDED.revision_count;
                """,
                (team_id, d_str, status, triggered_by, now_str, details, revision_number),
            )
