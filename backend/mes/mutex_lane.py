"""装车/喷釉位争用痕（只读列出 + 简化 race 记录）与互斥车道（tileglaze-11）。"""
from __future__ import annotations

import contextlib
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Iterator


class LaneRejectedError(Exception):
    """互斥车道：后到的铅笔被退回。"""


_LANES: dict[str, threading.Lock] = {}
_LANES_META = threading.Lock()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


@contextlib.contextmanager
def lane_guard(lock_name: str) -> Iterator[None]:
    """同一车道锁在进程内串行放行；lane_locks 唯一约束在库层兜底。"""
    with _LANES_META:
        lk = _LANES.setdefault(lock_name, threading.Lock())
    lk.acquire()
    try:
        yield
    finally:
        lk.release()


def prefill_lock_name(run_id: int, sample_no: str) -> str:
    return f"delta_prefill:{run_id}:{sample_no}"


def enter_lane(conn: sqlite3.Connection, lock_name: str, holder: str) -> None:
    """驶入互斥车道（不占提交权，由调用方同事务一并提交）。

    同一 lock_name 只放行第一支铅笔；后来者触发唯一约束被退回。
    """
    conn.execute(
        "INSERT INTO lane_locks(lock_name, holder, created_at) VALUES (?,?,?)",
        (lock_name, holder, _now()),
    )


def note_returned(
    conn: sqlite3.Connection, lock_name: str, loser: str
) -> dict[str, Any]:
    """铅笔被退回：在互斥车道留痕（谁持有、谁退回）。"""
    row = conn.execute(
        "SELECT holder FROM lane_locks WHERE lock_name=?", (lock_name,)
    ).fetchone()
    winner = row["holder"] if row else "unknown"
    return record_race(conn, lock_name, winner, loser or "pencil")


def record_race(
    conn: sqlite3.Connection, lock_name: str, winner: str, loser: str
) -> dict[str, Any]:
    conn.execute(
        """INSERT INTO mutex_marks(lock_name, winner, loser, created_at)
        VALUES (?,?,?,?)""",
        (lock_name, winner, loser, _now()),
    )
    conn.commit()
    return {"lock": lock_name, "winner": winner, "loser": loser, "recorded": True}


def recent(conn: sqlite3.Connection, limit: int = 50) -> list[dict[str, Any]]:
    cur = conn.execute(
        "SELECT * FROM mutex_marks ORDER BY id DESC LIMIT ?", (limit,)
    )
    return [dict(r) for r in cur.fetchall()]


def locks_for_car(conn: sqlite3.Connection, car_no: str) -> list[dict[str, Any]]:
    like = f"%{car_no}%"
    cur = conn.execute(
        "SELECT * FROM mutex_marks WHERE lock_name LIKE ? ORDER BY id DESC LIMIT 20",
        (like,),
    )
    return [dict(r) for r in cur.fetchall()]


def locks_for_booth(conn: sqlite3.Connection, booth: str) -> list[dict[str, Any]]:
    like = f"%{booth}%"
    cur = conn.execute(
        "SELECT * FROM mutex_marks WHERE lock_name LIKE ? ORDER BY id DESC LIMIT 20",
        (like,),
    )
    return [dict(r) for r in cur.fetchall()]