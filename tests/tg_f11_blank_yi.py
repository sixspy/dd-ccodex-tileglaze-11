"""tileglaze-11 · 失败测乙：淋釉批次不得把空白色差栏显示成已填假绿。

乙写法口径：提前写下的数字只暂存影子扣留匣；色差栏升正前保持空白；
盖章之后才原子升正。与甲写法口径不得混用。
"""
from __future__ import annotations

import json
import sqlite3

import pytest
from fastapi.testclient import TestClient

import app as app_module
from app import app
from backend.bootstrap import db
from backend.mes import glaze_line, kiln_cars, qc_delta, shadow_hold


@pytest.fixture()
def conn(tmp_path):
    c = sqlite3.connect(tmp_path / "f11_yi.db")
    c.row_factory = sqlite3.Row
    for sql in db.SCHEMA:
        c.execute(sql)
    c.commit()
    yield c
    c.close()


@pytest.fixture()
def seeded_conn(tmp_path):
    c = sqlite3.connect(tmp_path / "f11_yi_seed.db", check_same_thread=False)
    c.row_factory = sqlite3.Row
    for sql in db.SCHEMA:
        c.execute(sql)
    c.commit()
    db.seed(c)
    yield c
    c.close()


def _new_run(conn, run_no="TG-F11-YI-01"):
    return glaze_line.create_run(
        conn, run_no=run_no, car_no="K-11", glaze_code="GZ-Jade-07", status="kiln_out"
    )


def test_prefill_goes_to_shadow_column_stays_blank(conn):
    """提前写下的数字只暂存影子扣留匣，正式色差栏保持空白。"""
    run = _new_run(conn)
    held = shadow_hold.hold_delta_prefill(conn, run["id"], "DE-F11-YI-1", 0.8, holder="glaze01")
    assert held["held"] is True
    bins = shadow_hold.list_bins(conn, "delta_prefill")
    assert len(bins) == 1
    assert bins[0]["payload_obj"]["de_value"] == 0.8
    assert bins[0]["promoted"] == 0
    n = conn.execute(
        "SELECT COUNT(*) n FROM delta_e_samples WHERE run_id=? AND de_value IS NOT NULL",
        (run["id"],),
    ).fetchone()["n"]
    assert n == 0, "影子匣暂存期间，正式色差栏必须空白"


def test_blank_column_not_shown_as_filled(conn):
    """假绿核心：栏里漏进的铅笔数，未盖章时页面一律显示空白。"""
    run = _new_run(conn)
    # 模拟漏进样例行的铅笔痕（绕过甲口径的脏数据）
    conn.execute(
        "INSERT INTO delta_e_samples(sample_no, run_id, de_value, returned, prefill_blocked, stamped)"
        " VALUES ('DE-F11-YI-2', ?, 0.8, 0, 1, 0)",
        (run["id"],),
    )
    conn.commit()
    d = glaze_line.get_run_detail(conn, run["id"])
    assert d["delta_column"]["stamped"] is False
    assert d["delta_column"]["de_value"] is None, "合格章未盖，色差栏必须留白"
    shown = [s["de_value"] for s in d["delta_samples"]]
    assert shown == [None], "铅笔痕不得外显成已填假绿"


def test_promotion_requires_stamp(conn):
    """章未盖，影子匣不得升正。"""
    run = _new_run(conn)
    shadow_hold.hold_delta_prefill(conn, run["id"], "DE-F11-YI-3", 0.8, holder="glaze01")
    with pytest.raises(shadow_hold.ShadowHoldError):
        shadow_hold.promote_delta_after_stamp(conn, run["id"])
    bins = shadow_hold.list_bins(conn, "delta_prefill")
    assert bins[0]["promoted"] == 0
    d = glaze_line.get_run_detail(conn, run["id"])
    assert d["delta_column"]["de_value"] is None


def test_atomic_promotion_after_stamp(conn):
    """盖章之后才原子升正：零点八等章落后再出现在色差栏。"""
    run = _new_run(conn)
    shadow_hold.hold_delta_prefill(conn, run["id"], "DE-F11-YI-4", 0.8, holder="glaze01")
    qc_delta.stamp_row(conn, run["id"], True, True)
    out = shadow_hold.promote_delta_after_stamp(conn, run["id"])
    assert out["promoted"] == ["DE-F11-YI-4"]
    bins = shadow_hold.list_bins(conn, "delta_prefill")
    assert bins[0]["promoted"] == 1
    row = conn.execute(
        "SELECT de_value, stamped FROM delta_e_samples WHERE sample_no='DE-F11-YI-4'"
    ).fetchone()
    assert row["de_value"] == 0.8 and row["stamped"] == 1
    d = glaze_line.get_run_detail(conn, run["id"])
    assert d["delta_column"]["de_value"] == 0.8


def test_seeded_stamped_run_shows_value(seeded_conn):
    """对照：种子批次 TG-2026-1204-01 合格章已盖，0.8 正常显示。"""
    d = glaze_line.get_run_detail(seeded_conn, 1)
    assert d["delta_column"]["stamped"] is True
    assert d["delta_column"]["de_value"] == 0.8


def test_kiln_car_shows_stamp_presence(seeded_conn):
    """窑车页只看合格章在不在，不把铅笔数字收进栏。"""
    cars = {c["car_no"]: c for c in kiln_cars.list_cars(seeded_conn)}
    assert cars["K-08"]["stamp_state"] == 1  # TG-2026-1204-01 已盖
    assert cars["K-11"]["stamp_state"] == 0  # TG-2026-1204-02 未盖
    for c in cars.values():
        assert "de_value" not in c, "窑车栏位不得收进色差数字"


# ---- 五页巡查：淋釉批次 / 窑车 / 喷釉位 / 回收釉（登录席见测甲） ----


def _login(client, username="glaze01", password="glaze01"):
    r = client.post("/api/login", json={"username": username, "password": password})
    assert r.status_code == 200
    return {"X-Token": r.json()["token"]}


def test_pages_prefill_flow_and_blank_column(seeded_conn, monkeypatch):
    """淋釉批次页：预填进影子匣，色差栏留白；盖章升正后才见 0.8。"""
    monkeypatch.setattr(app_module, "_conn", seeded_conn)
    client = TestClient(app)
    h = _login(client)
    r = client.post(
        "/api/mes/runs/2/delta/prefill",
        json={"sample_no": "DE-F11-YI-API", "de_value": 0.8},
        headers=h,
    )
    assert r.status_code == 200 and r.json()["held"] is True
    d = client.get("/api/mes/runs/2", headers=h).json()
    assert d["delta_column"]["de_value"] is None, "升正前色差栏保持空白"
    r = client.post("/api/mes/runs/2/delta/promote", headers=h)
    assert r.status_code == 400, "章未盖不得升正"
    r = client.post(
        "/api/mes/runs/2/stamp",
        json={"viscosity_ok": True, "delta_ok": True},
        headers=h,
    )
    assert r.status_code == 200
    r = client.post("/api/mes/runs/2/delta/promote", headers=h)
    assert r.status_code == 200
    d = client.get("/api/mes/runs/2", headers=h).json()
    assert d["delta_column"]["de_value"] == 0.8


def test_cars_page_exposes_stamp_state(seeded_conn, monkeypatch):
    """窑车页：合格章是否还没盖，一目了然。"""
    monkeypatch.setattr(app_module, "_conn", seeded_conn)
    client = TestClient(app)
    h = _login(client)
    items = {c["car_no"]: c for c in client.get("/api/mes/cars", headers=h).json()["items"]}
    assert items["K-08"]["stamp_label"] == "已盖"
    assert items["K-11"]["stamp_label"] == "未盖"


def test_booths_and_reclaim_pages_carry_no_delta(seeded_conn, monkeypatch):
    """喷釉位不预填枪旁备注，回收釉不写色差数字。"""
    monkeypatch.setattr(app_module, "_conn", seeded_conn)
    client = TestClient(app)
    h = _login(client)
    for path in ("/api/mes/booths", "/api/mes/reclaim"):
        body = json.dumps(client.get(path, headers=h).json(), ensure_ascii=False)
        assert "de_value" not in body and "prefill" not in body
