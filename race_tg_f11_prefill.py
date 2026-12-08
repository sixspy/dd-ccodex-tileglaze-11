"""tileglaze-11 · 并发双请求：两支铅笔同时向同一批次预填同一色差样。

用法：
    uvicorn app:app --port 13811          # 先起服务
    python race_tg_f11_prefill.py         # 再跑本脚本

期望：互斥车道只放行一支铅笔（200 held），退回另一支（409）；
若两个预填数都留下（两个 200），说明争用缺陷仍在，退出码 1。
"""
from __future__ import annotations

import sys
import threading
import time

import httpx

BASE = "http://127.0.0.1:13811"
RUN_NO = "TG-2026-1204-02"  # 合格章未盖的在制批次
VALUES = (0.8, 0.9)  # 两支铅笔各自写下的数


def main() -> int:
    with httpx.Client(base_url=BASE, timeout=10.0) as client:
        r = client.post("/api/login", json={"username": "glaze01", "password": "glaze01"})
        r.raise_for_status()
        headers = {"X-Token": r.json()["token"]}

        runs = client.get("/api/mes/runs", params={"q": RUN_NO}, headers=headers).json()
        run = next((x for x in runs["items"] if x["run_no"] == RUN_NO), None)
        if not run:
            print(f"找不到批次 {RUN_NO}")
            return 2
        run_id = run["id"]
        sample_no = f"DE-TG-01-R{int(time.time())}"  # 每轮一只新样，脚本可重复跑
        print(f"批次 {RUN_NO}（id={run_id}，合格章未盖），两支铅笔同时预填 {sample_no}")

        barrier = threading.Barrier(2)
        outcomes: list[tuple[int, dict]] = []

        def pencil(value: float) -> None:
            barrier.wait(timeout=10)
            resp = client.post(
                f"/api/mes/runs/{run_id}/delta/prefill",
                json={"sample_no": sample_no, "de_value": value},
                headers=headers,
            )
            outcomes.append((resp.status_code, resp.json()))

        threads = [
            threading.Thread(target=pencil, args=(v,)) for v in VALUES
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(20)

        for value, (code, body) in zip(VALUES, sorted(outcomes)):
            tag = {200: "留下", 409: "退回"}.get(code, "异常")
            print(f"  铅笔 ΔE={value}: HTTP {code} {tag} -> {body.get('error') or body.get('note')}")

        held = sum(1 for code, _ in outcomes if code == 200)
        returned = sum(1 for code, _ in outcomes if code == 409)
        shadow = client.get("/api/mes/shadow", headers=headers).json()["items"]
        kept = [
            b for b in shadow
            if b["kind"] == "delta_prefill" and sample_no in (b["payload"] or "")
        ]
        detail = client.get(f"/api/mes/runs/{run_id}", headers=headers).json()
        column = detail["delta_column"]
        print(f"影子匣里该样预填数: {len(kept)} 个；正式色差栏: {column['label']}")

        if held == 1 and returned == 1 and len(kept) == 1 and column["de_value"] is None:
            print("通过：一支铅笔留下，一支被退回，色差栏升正前保持空白")
            return 0
        print("失败：两支铅笔的数都留下了，或色差栏被预填污染")
        return 1


if __name__ == "__main__":
    sys.exit(main())
