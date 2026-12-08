"""错釉影子扣留只读册（题面「整车退回或影子扣留择一」参照）。

tileglaze-11 · 乙写法：色差预填数字只暂存影子扣留匣，
色差栏升正前保持空白，合格章盖下之后才原子升正。
"""
from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from typing import Any

from backend.mes import mutex_lane


class ShadowHoldError(Exception):
    """影子扣留匣口径错误（tileglaze-11 · 乙写法）。"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _run_stamped(conn: sqlite3.Connection, run_id: int) -> bool:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM stamp_rows WHERE run_id=? AND stamped=1",
        (run_id,),
    ).fetchone()
    return bool(row["n"])


def hold_delta_prefill(
    conn: sqlite3.Connection,
    run_id: int,
    sample_no: str,
    de_value: float,
    holder: str = "",
) -> dict[str, Any]:
    """乙写法：提前写下的数字只暂存影子扣留匣，正式色差栏保持空白。

    互斥车道保证同一色差样只留一支铅笔；章已盖的批次请走甲路径正式栏。
    """
    row = conn.execute("SELECT id FROM glaze_runs WHERE id=?", (run_id,)).fetchone()
    if not row:
        raise KeyError(f"批次#{run_id}不存在")
    if _run_stamped(conn, run_id):
        raise ShadowHoldError(
            f"合格章已盖，色差请走正式栏（甲路径），影子匣不收预填：批次#{run_id}"
        )
    lock = mutex_lane.prefill_lock_name(run_id, sample_no)
    pencil = holder or "pencil"
    with mutex_lane.lane_guard(lock):
        try:
            mutex_lane.enter_lane(conn, lock, pencil)
            conn.execute(
                "INSERT INTO shadow_bins(kind, payload, promoted) VALUES ('delta_prefill', ?, 0)",
                (
                    json.dumps(
                        {
                            "run_id": run_id,
                            "sample_no": sample_no,
                            "de_value": de_value,
                            "holder": pencil,
                            "at": _now(),
                        }
                    ),
                ),
            )
            conn.commit()
        except sqlite3.IntegrityError as e:
            conn.rollback()
            mutex_lane.note_returned(conn, lock, pencil)
            raise mutex_lane.LaneRejectedError(
                f"互斥车道：{sample_no} 已有铅笔在位，{pencil} 退回"
            ) from e
    return {
        "ok": True,
        "held": True,
        "run_id": run_id,
        "sample_no": sample_no,
        "de_value": de_value,
        "official_column": None,
        "note": "数字暂存影子扣留匣，色差栏升正前保持空白",
    }


def promote_delta_after_stamp(conn: sqlite3.Connection, run_id: int) -> dict[str, Any]:
    """乙写法：合格章盖下之后，影子匣里的预填数原子升正进正式色差栏。

    章未盖不得升正；升正与落章状态在同一事务里完成。
    """
    if not _run_stamped(conn, run_id):
        raise ShadowHoldError(f"合格章未盖，影子匣不得升正：批次#{run_id}")
    bins = conn.execute(
        "SELECT * FROM shadow_bins WHERE kind='delta_prefill' AND promoted=0"
    ).fetchall()
    targets: list[tuple[int, dict[str, Any]]] = []
    for b in bins:
        try:
            payload = json.loads(b["payload"] or "{}")
        except json.JSONDecodeError:
            continue
        if payload.get("run_id") == run_id:
            targets.append((b["id"], payload))
    conn.execute("BEGIN IMMEDIATE")
    try:
        promoted: list[str] = []
        for bin_id, payload in targets:
            conn.execute(
                """INSERT INTO delta_e_samples(
                    sample_no, run_id, de_value, returned, prefill_blocked, stamped)
                VALUES (?,?,?,0,0,1)
                ON CONFLICT(sample_no) DO UPDATE SET
                    de_value=excluded.de_value, stamped=1, prefill_blocked=0""",
                (payload["sample_no"], run_id, payload["de_value"]),
            )
            conn.execute("UPDATE shadow_bins SET promoted=1 WHERE id=?", (bin_id,))
            promoted.append(payload["sample_no"])
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return {"ok": True, "run_id": run_id, "promoted": promoted}


def list_bins(conn: sqlite3.Connection, kind: str | None = None) -> list[dict[str, Any]]:
    if kind:
        cur = conn.execute(
            "SELECT * FROM shadow_bins WHERE kind=? ORDER BY id DESC", (kind,)
        )
    else:
        cur = conn.execute("SELECT * FROM shadow_bins ORDER BY id DESC LIMIT 100")
    out = []
    for row in cur.fetchall():
        item = dict(row)
        try:
            item["payload_obj"] = json.loads(row["payload"] or "{}")
        except json.JSONDecodeError:
            item["payload_obj"] = {}
        out.append(item)
    return out


def describe_mis_glaze(conn: sqlite3.Connection, run_no: str) -> dict[str, Any]:
    cur = conn.execute("SELECT id FROM glaze_runs WHERE run_no=?", (run_no,))
    run = cur.fetchone()
    if not run:
        return {"run_no": run_no, "found": False}
    bins = conn.execute(
        "SELECT * FROM shadow_bins WHERE kind='mis_glaze' AND payload LIKE ?",
        (f"%{run_no}%",),
    ).fetchall()
    return {
        "run_no": run_no,
        "found": True,
        "shadow_count": len(bins),
        "items": [dict(b) for b in bins],
        "note": "正式退回或影子扣留写路径在 mis_glaze 空桩择一",
    }


def seed_demo_bin(conn: sqlite3.Connection, run_no: str) -> dict[str, Any]:
    payload = json.dumps({"run_no": run_no, "reason": "demo_shadow", "at": _now()})
    conn.execute(
        "INSERT INTO shadow_bins(kind, payload, promoted) VALUES (?,?,0)",
        ("mis_glaze", payload),
    )
    conn.commit()
    return list_bins(conn, "mis_glaze")[0]