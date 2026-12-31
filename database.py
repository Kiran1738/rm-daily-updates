"""
Multi-Team Role-Based Database, Connection Pool & Fast Cache Engine (V6).
Key V6 Upgrades:
  1. High-Speed Connection Pooling (`ThreadedConnectionPool` with TCP keepalives & stale-socket recovery):
     Reduces repeated cross-region SSL handshakes to Neon PostgreSQL.
  2. Single-Round-Trip Batched Reads (`get_login_directory`, `get_team_dashboard_bundle`) + Thread-Safe
     In-Memory Micro-Cache (15s TTL, invalidated immediately on any write).
  3. Safe Resignation / Deletion Workflow (`delete_team_member`, `delete_rm_member`):
     Supports deleting resigned Educators or RMs (with optional Educator transfer to another RM and
     optional historical update purge).
"""

from __future__ import annotations

import re
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import date, datetime
from zoneinfo import ZoneInfo

SCHEMA_VERSION = "6.0"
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
    schema_version = SCHEMA_VERSION

    def __init__(self, db_url: str | None = None, cache_ttl: float = 15.0):
        raw = (db_url or "").strip()
        self.is_postgres = raw.startswith(("postgres://", "postgresql://"))
        self._pool = None
        self._pool_lock = threading.Lock()
        self._cache: dict[tuple, tuple[float, object]] = {}
        self._cache_lock = threading.Lock()
        self._cache_ttl = cache_ttl

        if self.is_postgres:
            self.dsn = raw
            self.sqlite_path = None
            self._init_pg_pool()
        else:
            self.dsn = None
            self.sqlite_path = (
                raw.replace("sqlite:///", "", 1)
                if raw.startswith("sqlite:///")
                else (raw or "rm_updates.db")
            )
        self._init_and_migrate_schema()

    def _init_pg_pool(self) -> None:
        import psycopg2.pool

        with self._pool_lock:
            if self._pool is None:
                self._pool = psycopg2.pool.ThreadedConnectionPool(
                    minconn=1,
                    maxconn=8,
                    dsn=self.dsn,
                    keepalives=1,
                    keepalives_idle=30,
                    keepalives_interval=10,
                    keepalives_count=5,
                    connect_timeout=10,
                )

    def _get_healthy_pg_conn(self):
        import psycopg2

        if self._pool is None:
            self._init_pg_pool()

        conn = self._pool.getconn()
        try:
            if conn.closed:
                self._pool.putconn(conn, close=True)
                conn = self._pool.getconn()
            else:
                # Fast ping to detect sockets closed during Neon scale-to-zero sleep
                with conn.cursor() as probe:
                    probe.execute("SELECT 1;")
                conn.rollback()
            return conn
        except psycopg2.Error:
            try:
                self._pool.putconn(conn, close=True)
            except Exception:
                pass
            return self._pool.getconn()

    @property
    def ph(self) -> str:
        return "%s" if self.is_postgres else "?"

    # ------------------------------------------------------------------
    # Micro-Cache Helpers (Fast repeat reads, immediate write clear)
    # ------------------------------------------------------------------
    def _cache_get(self, key: tuple):
        if self._cache_ttl <= 0:
            return None, False
        now = time.monotonic()
        with self._cache_lock:
            entry = self._cache.get(key)
            if entry is not None and (now - entry[0]) < self._cache_ttl:
                return entry[1], True
        return None, False

    def _cache_set(self, key: tuple, value: object) -> None:
        if self._cache_ttl <= 0:
            return
        with self._cache_lock:
            self._cache[key] = (time.monotonic(), value)

    def invalidate_cache(self) -> None:
        with self._cache_lock:
            self._cache.clear()

    @contextmanager
    def transaction(self, write_lock: bool = False):
        if self.is_postgres:
            import psycopg2.extras

            conn = self._get_healthy_pg_conn()
            discard_conn = False
            try:
                with conn:
                    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as cur:
                        if write_lock:
                            cur.execute("SELECT pg_advisory_xact_lock(948276);")
                        yield cur
            except Exception:
                discard_conn = bool(conn.closed)
                raise
            finally:
                try:
                    self._pool.putconn(conn, close=discard_conn)
                except Exception:
                    pass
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

            # Indexes for fast lookups
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_members_team_active ON portal_members (team_id, is_active, display_order);"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_updates_team_date ON portal_updates (team_id, report_date);"
            )
            cur.execute(
                "CREATE INDEX IF NOT EXISTS idx_updates_prev_plan ON portal_updates (team_id, member_name, report_date);"
            )

            if not self._column_exists(cur, "portal_members", "member_pin"):
                cur.execute("ALTER TABLE portal_members ADD COLUMN member_pin TEXT NOT NULL DEFAULT '';")
            if not self._column_exists(cur, "portal_dispatch_log", "revision_count"):
                cur.execute("ALTER TABLE portal_dispatch_log ADD COLUMN revision_count INTEGER NOT NULL DEFAULT 1;")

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

            cur.execute(
                f"SELECT member_name, member_pin FROM portal_members WHERE team_id = {p} ORDER BY display_order ASC;",
                (RM_TEAM_ID,),
            )
            for r in cur.fetchall():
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
                cur.execute(f"SELECT team_pin FROM portal_teams WHERE team_id = {p};", (edu_id,))
                t_row = cur.fetchone()
                t_pin = (t_row["team_pin"] or "").strip() if t_row else ""
                if t_pin and not rm_member_pin:
                    cur.execute(
                        f"UPDATE portal_members SET member_pin = {p} WHERE team_id = {p} AND member_name = {p};",
                        (t_pin, RM_TEAM_ID, rm_name),
                    )
        self.invalidate_cache()

    # ------------------------------------------------------------------
    # FAST BATCHED READS (Single Connection / Micro-Cache)
    # ------------------------------------------------------------------
    def get_login_directory(self) -> dict:
        """
        Fetches all active RMs, their PINs, and every active Educator under each RM
        in ONE single database connection.
        """
        ck = ("login_dir",)
        cached, hit = self._cache_get(ck)
        if hit:
            return cached  # type: ignore[return-value]

        with self.transaction() as cur:
            cur.execute(
                """
                SELECT team_id, member_name, display_order, is_active, member_pin
                FROM portal_members
                WHERE is_active = 1
                ORDER BY display_order ASC, member_name ASC;
                """
            )
            member_rows = cur.fetchall()

            cur.execute("SELECT team_id, team_pin FROM portal_teams;")
            team_pins = {r["team_id"]: (r["team_pin"] or "").strip() for r in cur.fetchall()}

        active_rms: list[str] = []
        rm_pins: dict[str, str] = {}
        educators_by_rm: dict[str, list[dict]] = {}

        by_team: dict[str, list[dict]] = {}
        for r in member_rows:
            tid = r["team_id"]
            by_team.setdefault(tid, []).append(
                {
                    "member_name": r["member_name"],
                    "member_pin": (r["member_pin"] or "").strip(),
                }
            )

        for rm_item in by_team.get(RM_TEAM_ID, []):
            rm_n = rm_item["member_name"]
            edu_tid = make_edu_team_id(rm_n)
            active_rms.append(rm_n)
            rm_pins[rm_n] = rm_item["member_pin"] or team_pins.get(edu_tid, "")
            educators_by_rm[rm_n] = by_team.get(edu_tid, [])

        bundle = {
            "active_rms": active_rms,
            "rm_pins": rm_pins,
            "educators_by_rm": educators_by_rm,
        }
        self._cache_set(ck, bundle)
        return bundle

    def get_team_dashboard_bundle(self, team_id: str, target_date: date) -> dict:
        """
        Fetches team metadata, full roster, active roster, target_date updates, and dispatch status
        in ONE single database round-trip instead of 4-5 separate queries.
        """
        d_str = target_date.isoformat()
        ck = ("bundle", team_id, d_str)
        cached, hit = self._cache_get(ck)
        if hit:
            return cached  # type: ignore[return-value]

        p = self.ph
        with self.transaction() as cur:
            cur.execute(f"SELECT * FROM portal_teams WHERE team_id = {p};", (team_id,))
            t_row = cur.fetchone()
            team_meta = dict(t_row) if t_row else None

            cur.execute(
                f"""
                SELECT member_name, display_order, is_active, member_pin
                FROM portal_members
                WHERE team_id = {p}
                ORDER BY display_order ASC, member_name ASC;
                """,
                (team_id,),
            )
            all_roster = [
                {
                    "member_name": r["member_name"],
                    "display_order": r["display_order"],
                    "is_active": bool(r["is_active"]),
                    "member_pin": (r["member_pin"] or "").strip(),
                }
                for r in cur.fetchall()
            ]

            cur.execute(
                f"SELECT * FROM portal_updates WHERE team_id = {p} AND report_date = {p};",
                (team_id, d_str),
            )
            updates = {}
            for r in cur.fetchall():
                item = dict(r)
                item["is_leave"] = bool(item["is_leave"])
                updates[item["member_name"]] = item

            cur.execute(
                f"SELECT * FROM portal_dispatch_log WHERE team_id = {p} AND report_date = {p};",
                (team_id, d_str),
            )
            d_row = cur.fetchone()
            dispatch_info = dict(d_row) if d_row else None

        active_names = [m["member_name"] for m in all_roster if m["is_active"]]
        bundle = {
            "team_meta": team_meta,
            "all_roster": all_roster,
            "active_roster": active_names,
            "updates": updates,
            "dispatch_info": dispatch_info,
        }
        self._cache_set(ck, bundle)
        return bundle

    # ------------------------------------------------------------------
    # Authentication & Individual Queries (Cached)
    # ------------------------------------------------------------------
    def get_member_record(self, team_id: str, member_name: str) -> dict | None:
        ck = ("member_rec", team_id, member_name)
        cached, hit = self._cache_get(ck)
        if hit:
            return cached  # type: ignore[return-value]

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
            res = (
                {
                    "team_id": row["team_id"],
                    "member_name": row["member_name"],
                    "display_order": row["display_order"],
                    "is_active": bool(row["is_active"]),
                    "member_pin": (row["member_pin"] or "").strip(),
                }
                if row
                else None
            )
        self._cache_set(ck, res)
        return res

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
        self.invalidate_cache()

    def list_teams(self, include_inactive_rm_teams: bool = False) -> list[dict]:
        ck = ("list_teams", include_inactive_rm_teams)
        cached, hit = self._cache_get(ck)
        if hit:
            return cached  # type: ignore[return-value]

        p = self.ph
        with self.transaction() as cur:
            cur.execute("SELECT * FROM portal_teams ORDER BY team_type DESC, team_name ASC;")
            teams = [dict(r) for r in cur.fetchall()]
            if include_inactive_rm_teams:
                self._cache_set(ck, teams)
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
        res = rm_core + edu_teams
        self._cache_set(ck, res)
        return res

    def get_team(self, team_id: str) -> dict | None:
        ck = ("team", team_id)
        cached, hit = self._cache_get(ck)
        if hit:
            return cached  # type: ignore[return-value]

        p = self.ph
        with self.transaction() as cur:
            cur.execute(f"SELECT * FROM portal_teams WHERE team_id = {p};", (team_id,))
            row = cur.fetchone()
            res = dict(row) if row else None
        self._cache_set(ck, res)
        return res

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
        self.invalidate_cache()

    def get_team_roster(self, team_id: str, active_only: bool = True) -> list[dict]:
        ck = ("roster", team_id, active_only)
        cached, hit = self._cache_get(ck)
        if hit:
            return cached  # type: ignore[return-value]

        p = self.ph
        sql = f"SELECT member_name, display_order, is_active, member_pin FROM portal_members WHERE team_id = {p}"
        if active_only:
            sql += " AND is_active = 1"
        sql += " ORDER BY display_order ASC, member_name ASC;"
        with self.transaction() as cur:
            cur.execute(sql, (team_id,))
            res = [
                {
                    "member_name": r["member_name"],
                    "display_order": r["display_order"],
                    "is_active": bool(r["is_active"]),
                    "member_pin": (r["member_pin"] or "").strip(),
                }
                for r in cur.fetchall()
            ]
        self._cache_set(ck, res)
        return res

    def set_member_active(self, team_id: str, member_name: str, is_active: bool) -> None:
        p = self.ph
        with self.transaction(write_lock=True) as cur:
            cur.execute(
                f"UPDATE portal_members SET is_active = {p} WHERE team_id = {p} AND member_name = {p};",
                (1 if is_active else 0, team_id, member_name),
            )
        self.invalidate_cache()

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
        self.invalidate_cache()
        return True

    # ------------------------------------------------------------------
    # Safe Resignation / Permanent Deletion for Educators & RMs
    # ------------------------------------------------------------------
    def delete_team_member(
        self,
        team_id: str,
        member_name: str,
        purge_history: bool = False,
    ) -> bool:
        """
        Permanently removes an Educator (or team member) who resigned.
        - Removes them immediately from `portal_members` (login dropdown, active roster, pending pills).
        - If `purge_history=True`, also deletes their historical rows in `portal_updates`.
        """
        if team_id == RM_TEAM_ID:
            return self.delete_rm_member(member_name, transfer_to_rm=None, purge_history=purge_history)

        p = self.ph
        with self.transaction(write_lock=True) as cur:
            cur.execute(
                f"DELETE FROM portal_members WHERE team_id = {p} AND member_name = {p};",
                (team_id, member_name),
            )
            deleted = (cur.rowcount or 0) > 0
            if purge_history:
                cur.execute(
                    f"DELETE FROM portal_updates WHERE team_id = {p} AND member_name = {p};",
                    (team_id, member_name),
                )
        self.invalidate_cache()
        return deleted

    def delete_rm_member(
        self,
        rm_name: str,
        transfer_to_rm: str | None = None,
        purge_history: bool = False,
    ) -> bool:
        """
        Permanently removes a resigned RM from `rm_team` and cleanly handles their Educator team:
        - If `transfer_to_rm` is provided, migrates all Educators (with PINs & updates)
          from `edu_<old_rm>` to `edu_<transfer_to_rm>` so no Educator gets stranded.
        - Otherwise removes `edu_<old_rm>` roster and workspace metadata cleanly.
        """
        p = self.ph
        old_edu_team = make_edu_team_id(rm_name)
        target_rm = (transfer_to_rm or "").strip()

        with self.transaction(write_lock=True) as cur:
            cur.execute(
                f"DELETE FROM portal_members WHERE team_id = {p} AND member_name = {p};",
                (RM_TEAM_ID, rm_name),
            )
            deleted = (cur.rowcount or 0) > 0
            if purge_history:
                cur.execute(
                    f"DELETE FROM portal_updates WHERE team_id = {p} AND member_name = {p};",
                    (RM_TEAM_ID, rm_name),
                )

            if target_rm and target_rm != rm_name:
                new_edu_team = make_edu_team_id(target_rm)
                cur.execute(
                    f"""
                    INSERT INTO portal_teams (team_id, team_name, team_type, owner_rm, recipient_email, webhook_url, team_pin)
                    VALUES ({p}, {p}, 'EDUCATOR', {p}, '', '', '')
                    ON CONFLICT (team_id) DO NOTHING;
                    """,
                    (new_edu_team, f"{target_rm}'s Educators", target_rm),
                )
                cur.execute(f"SELECT COUNT(*) AS cnt FROM portal_members WHERE team_id = {p};", (new_edu_team,))
                base_order = int(cur.fetchone()["cnt"])

                cur.execute(
                    f"""
                    SELECT member_name, is_active, member_pin
                    FROM portal_members
                    WHERE team_id = {p}
                    ORDER BY display_order ASC;
                    """,
                    (old_edu_team,),
                )
                old_edus = cur.fetchall()
                for idx, edu in enumerate(old_edus, start=1):
                    cur.execute(
                        f"""
                        INSERT INTO portal_members (team_id, member_name, display_order, is_active, member_pin)
                        VALUES ({p}, {p}, {p}, {p}, {p})
                        ON CONFLICT (team_id, member_name) DO NOTHING;
                        """,
                        (
                            new_edu_team,
                            edu["member_name"],
                            base_order + idx,
                            edu["is_active"],
                            edu["member_pin"],
                        ),
                    )
                    cur.execute(
                        f"""
                        INSERT INTO portal_updates
                            (team_id, report_date, member_name, is_leave, priorities, sessions, contributions, next_plan, updated_at)
                        SELECT {p}, report_date, member_name, is_leave, priorities, sessions, contributions, next_plan, updated_at
                        FROM portal_updates
                        WHERE team_id = {p} AND member_name = {p}
                        ON CONFLICT (team_id, report_date, member_name) DO NOTHING;
                        """,
                        (new_edu_team, old_edu_team, edu["member_name"]),
                    )

            cur.execute(f"DELETE FROM portal_members WHERE team_id = {p};", (old_edu_team,))
            cur.execute(f"DELETE FROM portal_teams WHERE team_id = {p};", (old_edu_team,))
            if purge_history or (target_rm and target_rm != rm_name):
                cur.execute(f"DELETE FROM portal_updates WHERE team_id = {p};", (old_edu_team,))
            cur.execute(f"DELETE FROM portal_dispatch_log WHERE team_id = {p};", (old_edu_team,))

        self.invalidate_cache()
        return deleted

    # ------------------------------------------------------------------
    # Updates & Same-Day Edit Re-Trigger Engine
    # ------------------------------------------------------------------
    def get_updates_for_date(self, team_id: str, target_date: date) -> dict[str, dict]:
        d_str = target_date.isoformat()
        ck = ("updates", team_id, d_str)
        cached, hit = self._cache_get(ck)
        if hit:
            return cached  # type: ignore[return-value]

        p = self.ph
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
        self._cache_set(ck, result)
        return result

    def get_previous_plan(self, team_id: str, member_name: str, before_date: date) -> tuple[str | None, str]:
        d_str = before_date.isoformat()
        ck = ("prev_plan", team_id, member_name, d_str)
        cached, hit = self._cache_get(ck)
        if hit:
            return cached  # type: ignore[return-value]

        p = self.ph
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
            res = (row["report_date"], row["next_plan"].strip()) if row else (None, "")
        self._cache_set(ck, res)
        return res

    def get_dispatch_status(self, team_id: str, target_date: date) -> dict | None:
        d_str = target_date.isoformat()
        ck = ("dispatch", team_id, d_str)
        cached, hit = self._cache_get(ck)
        if hit:
            return cached  # type: ignore[return-value]

        p = self.ph
        with self.transaction() as cur:
            cur.execute(
                f"SELECT * FROM portal_dispatch_log WHERE team_id = {p} AND report_date = {p};",
                (team_id, d_str),
            )
            row = cur.fetchone()
            res = dict(row) if row else None
        self._cache_set(ck, res)
        return res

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

        self.invalidate_cache()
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
        self.invalidate_cache()
