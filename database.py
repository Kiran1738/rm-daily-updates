"""
Database & Atomic Last-Person Trigger Engine for RM Daily Updates.
- Locally: Works out-of-the-box using built-in SQLite (WAL + BEGIN IMMEDIATE locking).
- Streamlit Cloud: Supports permanent cloud PostgreSQL (Neon / Supabase) via DATABASE_URL.
"""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from datetime import date, datetime
from zoneinfo import ZoneInfo

IST = ZoneInfo("Asia/Kolkata")

DEFAULT_TEAM = [
    ("Devi", 1),
    ("Uday", 2),
    ("Vijji", 3),
    ("Pallavi A", 4),
    ("Pallavi G", 5),
    ("Varma", 6),
]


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
        self._init_schema()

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
                            cur.execute("SELECT pg_advisory_xact_lock(948271);")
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

    def _init_schema(self) -> None:
        p = self.ph
        with self.transaction(write_lock=True) as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS team_members (
                    rm_name TEXT PRIMARY KEY,
                    display_order INTEGER NOT NULL DEFAULT 99,
                    is_active INTEGER NOT NULL DEFAULT 1
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS daily_updates (
                    report_date TEXT NOT NULL,
                    rm_name TEXT NOT NULL,
                    is_leave INTEGER NOT NULL DEFAULT 0,
                    priorities TEXT NOT NULL DEFAULT '',
                    sessions TEXT NOT NULL DEFAULT '',
                    contributions TEXT NOT NULL DEFAULT '',
                    next_plan TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    PRIMARY KEY (report_date, rm_name)
                );
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS dispatch_log (
                    report_date TEXT PRIMARY KEY,
                    status TEXT NOT NULL,
                    triggered_by TEXT NOT NULL,
                    sent_at TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT ''
                );
                """
            )
            cur.execute("SELECT COUNT(*) AS cnt FROM team_members;")
            row = cur.fetchone()
            cnt = row["cnt"] if row else 0
            if cnt == 0:
                for name, order in DEFAULT_TEAM:
                    cur.execute(
                        f"INSERT INTO team_members (rm_name, display_order, is_active) VALUES ({p}, {p}, 1);",
                        (name, order),
                    )

    def get_team_roster(self, active_only: bool = True) -> list[dict]:
        sql = "SELECT rm_name, display_order, is_active FROM team_members"
        if active_only:
            sql += " WHERE is_active = 1"
        sql += " ORDER BY display_order ASC, rm_name ASC;"
        with self.transaction() as cur:
            cur.execute(sql)
            return [
                {
                    "rm_name": r["rm_name"],
                    "display_order": r["display_order"],
                    "is_active": bool(r["is_active"]),
                }
                for r in cur.fetchall()
            ]

    def set_member_active(self, rm_name: str, is_active: bool) -> None:
        p = self.ph
        with self.transaction(write_lock=True) as cur:
            cur.execute(
                f"UPDATE team_members SET is_active = {p} WHERE rm_name = {p};",
                (1 if is_active else 0, rm_name),
            )

    def add_team_member(self, rm_name: str) -> bool:
        clean = rm_name.strip()
        if not clean:
            return False
        p = self.ph
        with self.transaction(write_lock=True) as cur:
            cur.execute(f"SELECT rm_name FROM team_members WHERE rm_name = {p};", (clean,))
            if cur.fetchone():
                return False
            cur.execute("SELECT COUNT(*) AS cnt FROM team_members;")
            next_order = int(cur.fetchone()["cnt"]) + 1
            cur.execute(
                f"INSERT INTO team_members (rm_name, display_order, is_active) VALUES ({p}, {p}, 1);",
                (clean, next_order),
            )
        return True

    def get_updates_for_date(self, target_date: date) -> dict[str, dict]:
        p = self.ph
        d_str = target_date.isoformat()
        with self.transaction() as cur:
            cur.execute(
                f"SELECT * FROM daily_updates WHERE report_date = {p};",
                (d_str,),
            )
            result = {}
            for r in cur.fetchall():
                item = dict(r)
                item["is_leave"] = bool(item["is_leave"])
                result[item["rm_name"]] = item
            return result

    def get_previous_plan(self, rm_name: str, before_date: date) -> tuple[str | None, str]:
        p = self.ph
        d_str = before_date.isoformat()
        with self.transaction() as cur:
            cur.execute(
                f"""
                SELECT report_date, next_plan
                FROM daily_updates
                WHERE rm_name = {p} AND report_date < {p} AND is_leave = 0 AND TRIM(next_plan) != ''
                ORDER BY report_date DESC
                LIMIT 1;
                """,
                (rm_name, d_str),
            )
            row = cur.fetchone()
            if row:
                return row["report_date"], row["next_plan"].strip()
            return None, ""

    def get_dispatch_status(self, target_date: date) -> dict | None:
        p = self.ph
        with self.transaction() as cur:
            cur.execute(
                f"SELECT * FROM dispatch_log WHERE report_date = {p};",
                (target_date.isoformat(),),
            )
            row = cur.fetchone()
            return dict(row) if row else None

    def save_update_and_check_trigger(
        self,
        target_date: date,
        rm_name: str,
        is_leave: bool,
        priorities: str,
        sessions: str,
        contributions: str,
        next_plan: str,
    ) -> tuple[bool, int, int]:
        """
        Atomically upserts the RM's update and checks if EVERY active RM has now submitted.
        Claims an exclusive PENDING lock in dispatch_log so concurrent submissions never double-send.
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
        with self.transaction(write_lock=True) as cur:
            cur.execute(
                f"""
                INSERT INTO daily_updates
                    (report_date, rm_name, is_leave, priorities, sessions, contributions, next_plan, updated_at)
                VALUES ({p}, {p}, {p}, {p}, {p}, {p}, {p}, {p})
                ON CONFLICT (report_date, rm_name) DO UPDATE SET
                    is_leave = EXCLUDED.is_leave,
                    priorities = EXCLUDED.priorities,
                    sessions = EXCLUDED.sessions,
                    contributions = EXCLUDED.contributions,
                    next_plan = EXCLUDED.next_plan,
                    updated_at = EXCLUDED.updated_at;
                """,
                (d_str, rm_name, leave_int, prio, sess, contrib, plan, now_str),
            )

            cur.execute("SELECT rm_name FROM team_members WHERE is_active = 1;")
            active_rms = {r["rm_name"] for r in cur.fetchall()}

            cur.execute(f"SELECT rm_name FROM daily_updates WHERE report_date = {p};", (d_str,))
            submitted_rms = {r["rm_name"] for r in cur.fetchall()}

            completed_active = len(active_rms & submitted_rms)
            total_active = len(active_rms)

            if total_active > 0 and active_rms.issubset(submitted_rms):
                cur.execute(f"SELECT status FROM dispatch_log WHERE report_date = {p};", (d_str,))
                log_row = cur.fetchone()
                curr_status = log_row["status"] if log_row else None

                if curr_status not in ("SENT", "PENDING"):
                    cur.execute(
                        f"""
                        INSERT INTO dispatch_log (report_date, status, triggered_by, sent_at, details)
                        VALUES ({p}, 'PENDING', {p}, {p}, 'Auto-triggered by final team submission')
                        ON CONFLICT (report_date) DO UPDATE SET
                            status = 'PENDING',
                            triggered_by = EXCLUDED.triggered_by,
                            sent_at = EXCLUDED.sent_at,
                            details = EXCLUDED.details;
                        """,
                        (d_str, rm_name, now_str),
                    )
                    should_dispatch = True

        return should_dispatch, completed_active, total_active

    def finalize_dispatch_log(
        self,
        target_date: date,
        status: str,
        triggered_by: str,
        details: str,
    ) -> None:
        p = self.ph
        d_str = target_date.isoformat()
        now_str = datetime.now(IST).strftime("%Y-%m-%d %I:%M %p IST")
        with self.transaction(write_lock=True) as cur:
            cur.execute(
                f"""
                INSERT INTO dispatch_log (report_date, status, triggered_by, sent_at, details)
                VALUES ({p}, {p}, {p}, {p}, {p})
                ON CONFLICT (report_date) DO UPDATE SET
                    status = EXCLUDED.status,
                    triggered_by = EXCLUDED.triggered_by,
                    sent_at = EXCLUDED.sent_at,
                    details = EXCLUDED.details;
                """,
                (d_str, status, triggered_by, now_str, details),
            )
