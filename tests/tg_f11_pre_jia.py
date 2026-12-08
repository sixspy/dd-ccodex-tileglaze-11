"""tileglaze-11 · 失败测甲：色差质检服务（qc_delta）合格章未盖禁预填。

甲写法口径：色差栏写入与合格章状态放进同一数据库事务；
章未盖则预填失败，正式色差栏不增。后补的合格章也不能把预填算数。
"""
from __future__ import annotations

import sqlite3

import pytest
from fastapi.testclient import TestClient

import app as app_module
from app import app
from backend.bootstrap import db
from backend.mes import glaze_line, qc_delta


@pytest.fixture()
def conn(tmp_path):
    c = sqlite3.connect(tmp_path / "f11_jia.db")
    c.row_factory = sqlite3.Row
    for sql in db.SCHEMA:
        c.execute(sql)
    c.commit()
    yield c
    c.close()


@pytest.fixture()
def seeded_conn(tmp_path):
    c = sqlite3.connect(tmp_path / "f11_jia_seed.db", check_same_thread=False)
    c.row_factory = sqlite3.Row
    for sql in db.SCHEMA:
        c.execute(sql)
    c.commit()
    db.seed(c)
    yield c
    c.close()


def _new_run(conn, run_no="TG-F11-JIA-01"):
    return glaze_line.create_run(
        conn, run_no=run_no, car_no="K-08", glaze_code="GZ-Amber-12", status="kiln_out"
    )


def _filled_values(conn, run_id):
    rows = conn.execute(
        "SELECT de_value FROM delta_e_samples WHERE run_id=? AND de_value IS NOT NULL",
        (run_id,),
    ).fetchall()
    return [r["de_value"] for r in rows]


def test_unstamped_prefill_rejected_and_column_stays_empty(conn):
    """合格章未盖：色差质检服务写色差必须失败，正式色差栏不增。"""
    run = _new_run(conn)
    with pytest.raises(qc_delta.PrefillBlockedError):
        qc_delta.register_sample(conn, "DE-F11-JIA-1", run["id"], 0.8)
    assert _filled_values(conn, run["id"]) == []
    n = conn.execute(
        "SELECT COUNT(*) n FROM delta_e_samples WHERE sample_no='DE-F11-JIA-1'"
    ).fetchone()["n"]
    assert n == 0, "预填失败连铅笔痕都不许留在样例行上"


def test_placeholder_without_value_may_register(conn):
    """只登记色差样、不写数值：允许，色差栏留白。"""
    run = _new_run(conn)
    s = qc_delta.register_sample(conn, "DE-F11-JIA-2", run["id"])
    assert s["de_value"] is None
    assert _filled_values(conn, run["id"]) == []


def test_stamped_write_lands(conn):
    """合格章盖下后，零点八才准进正式色差栏。"""
    run = _new_run(conn)
    qc_delta.stamp_row(conn, run["id"], True, True)
    s = qc_delta.register_sample(conn, "DE-F11-JIA-3", run["id"], 0.8)
    assert s["de_value"] == 0.8
    assert _filled_values(conn, run["id"]) == [0.8]


def test_late_stamp_does_not_count_rejected_prefill(conn):
    """空白栏被预填（被拒）以后，后补的合格章也不能把预填算数。"""
    run = _new_run(conn)
    with pytest.raises(qc_delta.PrefillBlockedError):
        qc_delta.register_sample(conn, "DE-F11-JIA-4", run["id"], 0.8)
    qc_delta.stamp_row(conn, run["id"], True, True)  # 后补的合格章
    assert _filled_values(conn, run["id"]) == []
    n = conn.execute(
        "SELECT COUNT(*) n FROM delta_e_samples WHERE sample_no='DE-F11-JIA-4'"
    ).fetchone()["n"]
    assert n == 0, "被拒的预填不得因后补盖章而复生"


def test_write_official_delta_also_guarded(conn):
    """占位样补写数值同样走甲口径：章未盖则失败，盖章后落栏。"""
    run = _new_run(conn)
    qc_delta.register_sample(conn, "DE-F11-JIA-5", run["id"])  # 占位，栏留白
    with pytest.raises(qc_delta.PrefillBlockedError):
        qc_delta.write_official_delta(conn, run["id"], "DE-F11-JIA-5", 0.8)
    assert _filled_values(conn, run["id"]) == []
    qc_delta.stamp_row(conn, run["id"], True, True)
    s = qc_delta.write_official_delta(conn, run["id"], "DE-F11-JIA-5", 0.8)
    assert s["de_value"] == 0.8


# ---- 登录页检查：只读质检席尝试填写应失败（甲路径 API） ----


def _login(client, username, password):
    r = client.post("/api/login", json={"username": username, "password": password})
    assert r.status_code == 200
    return {"X-Token": r.json()["token"]}


def test_viewer_seat_cannot_prefill(seeded_conn, monkeypatch):
    """登录用只读质检席（view01）尝试填写色差，应失败。"""
    monkeypatch.setattr(app_module, "_conn", seeded_conn)
    client = TestClient(app)
    h = _login(client, "view01", "view01")
    r = client.post(
        "/api/mes/runs/2/delta/prefill",
        json={"sample_no": "DE-F11-JIA-V", "de_value": 0.8},
        headers=h,
    )
    assert r.status_code == 401
    r = client.post(
        "/api/mes/runs/2/delta/official",
        json={"sample_no": "DE-F11-JIA-V", "de_value": 0.8},
        headers=h,
    )
    assert r.status_code == 401


def test_official_endpoint_unstamped_rejected(seeded_conn, monkeypatch):
    """操作席走正式栏 API：章未盖 400，盖章后 200 落栏。"""
    monkeypatch.setattr(app_module, "_conn", seeded_conn)
    client = TestClient(app)
    h = _login(client, "glaze01", "glaze01")
    r = client.post(
        "/api/mes/runs/2/delta/official",
        json={"sample_no": "DE-F11-JIA-API", "de_value": 0.8},
        headers=h,
    )
    assert r.status_code == 400
    r = client.post(
        "/api/mes/runs/2/stamp",
        json={"viscosity_ok": True, "delta_ok": True},
        headers=h,
    )
    assert r.status_code == 200
    r = client.post(
        "/api/mes/runs/2/delta/official",
        json={"sample_no": "DE-F11-JIA-API", "de_value": 0.8},
        headers=h,
    )
    assert r.status_code == 200
    d = client.get("/api/mes/runs/2", headers=h).json()
    assert d["delta_column"]["de_value"] == 0.8
