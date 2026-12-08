"""tileglaze-11 · 争用失败测：两支铅笔同时预填 DE-TG-01。

互斥车道服务（mutex_lane）必须只放行一支铅笔、退回另一支；
现状让两个数都留下。修复后影子匣里同一色差样只留一个数。
"""
from __future__ import annotations

import json
import sqlite3
import threading

import pytest

from backend.bootstrap import db
from backend.mes import glaze_line, mutex_lane, shadow_hold


@pytest.fixture()
def db_path(tmp_path):
    path = tmp_path / "f11_race.db"
    c = sqlite3.connect(path)
    c.row_factory = sqlite3.Row
    for sql in db.SCHEMA:
        c.execute(sql)
    c.commit()
    glaze_line.create_run(
        c, run_no="TG-F11-RACE-01", car_no="K-08", glaze_code="GZ-Amber-12", status="kiln_out"
    )
    c.close()
    return path


def _connect(path):
    c = sqlite3.connect(path, timeout=15, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def _run_id(path):
    c = _connect(path)
    rid = c.execute("SELECT id FROM glaze_runs WHERE run_no='TG-F11-RACE-01'").fetchone()["id"]
    c.close()
    return rid


def test_two_pencils_one_returned(db_path):
    """两支铅笔同时预填 DE-TG-01：互斥车道让一支留下、一支退回。"""
    rid = _run_id(db_path)
    barrier = threading.Barrier(2)
    outcomes = []

    def pencil(holder, value):
        conn = _connect(db_path)
        try:
            barrier.wait(timeout=10)
            held = shadow_hold.hold_delta_prefill(conn, rid, "DE-TG-01", value, holder=holder)
            outcomes.append(("held", holder, held["de_value"]))
        except mutex_lane.LaneRejectedError:
            outcomes.append(("returned", holder, None))
        finally:
            conn.close()

    t1 = threading.Thread(target=pencil, args=("pencil-A", 0.8))
    t2 = threading.Thread(target=pencil, args=("pencil-B", 0.9))
    t1.start(); t2.start(); t1.join(20); t2.join(20)

    kinds = sorted(o[0] for o in outcomes)
    assert kinds == ["held", "returned"], f"两支铅笔要有一支被退回，实际：{outcomes}"

    conn = _connect(db_path)
    bins = conn.execute(
        "SELECT payload FROM shadow_bins WHERE kind='delta_prefill'"
    ).fetchall()
    assert len(bins) == 1, "同一色差样的预填数只能留下一个"
    kept = json.loads(bins[0]["payload"])
    assert kept["sample_no"] == "DE-TG-01"
    marks = conn.execute(
        "SELECT * FROM mutex_marks WHERE lock_name LIKE '%DE-TG-01%'"
    ).fetchall()
    assert len(marks) >= 1, "被退回的铅笔要在互斥车道留痕"
    losers = {m["loser"] for m in marks}
    held_holder = next(o[1] for o in outcomes if o[0] == "held")
    returned_holder = next(o[1] for o in outcomes if o[0] == "returned")
    assert returned_holder in losers
    assert held_holder not in losers
    conn.close()


def test_second_sequential_prefill_returned(db_path):
    """同一色差样第二支铅笔（顺序到达）同样被退回，第一个数不动。"""
    rid = _run_id(db_path)
    conn = _connect(db_path)
    first = shadow_hold.hold_delta_prefill(conn, rid, "DE-TG-01", 0.8, holder="pencil-A")
    assert first["held"] is True
    with pytest.raises(mutex_lane.LaneRejectedError):
        shadow_hold.hold_delta_prefill(conn, rid, "DE-TG-01", 0.9, holder="pencil-B")
    bins = conn.execute(
        "SELECT payload FROM shadow_bins WHERE kind='delta_prefill'"
    ).fetchall()
    assert len(bins) == 1
    assert json.loads(bins[0]["payload"])["de_value"] == 0.8
    conn.close()
