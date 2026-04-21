"""
SQLite state store.

Tables:
  pushed_workouts  — (week_label, title, warmup_km) → garmin_id + timestamp
  warmup_overrides — per-workout title overrides set via Telegram bot
                     (persisted across restarts, cleared after the week passes)
"""
from __future__ import annotations
import sqlite3
from datetime import date, datetime
from pathlib import Path


class State:
    def __init__(self, db_path: str):
        path = Path(db_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(path), check_same_thread=False)
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript("""
            CREATE TABLE IF NOT EXISTS pushed_workouts (
                week_label  TEXT NOT NULL,
                title       TEXT NOT NULL,
                warmup_km   REAL NOT NULL,
                garmin_id   TEXT NOT NULL,
                pushed_at   TEXT NOT NULL,
                PRIMARY KEY (week_label, title)
            );
            CREATE TABLE IF NOT EXISTS warmup_overrides (
                week_label  TEXT NOT NULL,
                title       TEXT NOT NULL,
                warmup_km   REAL NOT NULL,
                set_at      TEXT NOT NULL,
                PRIMARY KEY (week_label, title)
            );
        """)
        self._conn.commit()

    # -------------------------------------------------------- pushed workouts

    def get_pushed(self, week_label: str, title: str) -> tuple[str, float] | None:
        """Returns (garmin_id, warmup_km) if this workout was already pushed."""
        row = self._conn.execute(
            "SELECT garmin_id, warmup_km FROM pushed_workouts WHERE week_label=? AND title=?",
            (week_label, title),
        ).fetchone()
        return (row[0], row[1]) if row else None

    def mark_pushed(self, week_label: str, title: str, warmup_km: float, garmin_id: str) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO pushed_workouts VALUES (?,?,?,?,?)",
            (week_label, title, warmup_km, garmin_id, datetime.utcnow().isoformat()),
        )
        self._conn.commit()

    # ------------------------------------------------------- warmup overrides

    def set_warmup_override(self, week_label: str, title: str, km: float) -> None:
        self._conn.execute(
            "INSERT OR REPLACE INTO warmup_overrides VALUES (?,?,?,?)",
            (week_label, title, km, datetime.utcnow().isoformat()),
        )
        self._conn.commit()

    def get_warmup_override(self, week_label: str, title: str) -> float | None:
        row = self._conn.execute(
            "SELECT warmup_km FROM warmup_overrides WHERE week_label=? AND title=?",
            (week_label, title),
        ).fetchone()
        return row[0] if row else None

    def get_all_overrides(self, week_label: str) -> dict[str, float]:
        """title → warmup_km for all overrides in this week."""
        rows = self._conn.execute(
            "SELECT title, warmup_km FROM warmup_overrides WHERE week_label=?",
            (week_label,),
        ).fetchall()
        return {r[0]: r[1] for r in rows}

    def clear_old_overrides(self, keep_week_label: str) -> None:
        """Remove overrides from weeks older than the one we care about."""
        self._conn.execute(
            "DELETE FROM warmup_overrides WHERE week_label != ?",
            (keep_week_label,),
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()
