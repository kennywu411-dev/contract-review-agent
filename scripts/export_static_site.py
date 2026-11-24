"""把回放模式要用的数据导出成静态 JSON，给在线演示（GitHub Pages）用。

在线演示就是 web/ 这个前端本身：用 NEXT_PUBLIC_STATIC=1 构建，GET 读这里导出的文件，审查在浏览器里
按录制时的节奏重放，和本地回放模式（CRA_MODE=replay）是同一份录制、同一套界面。

合同示范文本（tpl-*）有版权、原文不进仓库：引用只保留名称和条目编号，原文清空；
脚本最后检查输出里没有示范文本的原文。

用法：uv run python scripts/export_static_site.py      # 写到 web/public/static-api/
"""

from __future__ import annotations

import json
import os
import shutil

os.environ["CRA_MODE"] = "replay"

from fastapi.testclient import TestClient  # noqa: E402

from contract_review import replay  # noqa: E402
from contract_review.api import create_app  # noqa: E402
from contract_review.config import ROOT  # noqa: E402

OUT = ROOT / "web" / "public" / "static-api"


def strip_templates(citations: dict) -> dict:
    out = {}
    for k, c in citations.items():
        if c.get("kind") == "doc" and str(c.get("doc_id", "")).startswith("tpl-"):
            c = {**c, "text": "", "copyright": True}
        out[k] = c
    return out


def strip_step(rec: dict) -> dict:
    """检索工具返回的原始文本不输出（可能含示范文本原文），只保留命中了哪些片段。"""
    calls = []
    for c in rec.get("tool_calls", []):
        if c.get("name") == "search_docs":
            hits = c.get("citations") or []
            note = f"命中 {len(hits)} 个片段：{'、'.join(hits)}（在线演示不显示检索原文）"
            c = {**c, "output": note}
        calls.append(c)
    return {**rec, "tool_calls": calls}


def turn_events(rec: replay.Recording, turn: dict) -> list[dict]:
    """和 /api/review 的 SSE 顺序一致：step* → review → verified → done（session 由前端生成）。"""
    steps = replay.step_records(turn)
    events = [{"t": t / 1000, "event": "step", "data": strip_step(r)} for t, r in steps]
    result = replay.replay_result(rec, turn).to_dict()
    result["trace"] = {"trace_id": turn["trace"].get("trace_id")}
    result["citations"] = strip_templates(result.get("citations", {}))
    verified = replay.replay_verified(turn)
    end = float(turn.get("wall_ms", 0.0)) / 1000
    events += [
        {"t": end, "event": "review", "data": result},
        {"t": end, "event": "verified", "data": verified.__dict__},
        {"t": end, "event": "done", "data": {}},
    ]
    return events


def main() -> None:
    shutil.rmtree(OUT, ignore_errors=True)
    (OUT / "review").mkdir(parents=True)
    with TestClient(create_app(mode="replay")) as c:
        (OUT / "health.json").write_text(json.dumps({"mode": "replay", "api_key": False}))
        for path in ("tenants", "samples"):
            data = c.get(f"/api/{path}").json()
            (OUT / f"{path}.json").write_text(json.dumps(data, ensure_ascii=False), "utf-8")
    n = 0
    for cid, rec in replay.recordings().items():
        turns = [turn_events(rec, t) for t in rec.turns]
        data = {"contract_id": cid, "tenant": rec.tenant, "turns": turns}
        (OUT / "review" / f"{cid}.json").write_text(
            json.dumps(data, ensure_ascii=False, default=str), "utf-8"
        )
        n += 1
    # 示范文本原文不能出现在输出里：抽查每份示范文本引用片段的前 30 个字
    blob = "".join(p.read_text("utf-8") for p in OUT.rglob("*.json"))
    for rec in replay.recordings().values():
        for t in rec.turns:
            for c in t["trace"].get("citations", {}).values():
                text = c.get("text", "")
                if str(c.get("doc_id", "")).startswith("tpl-") and len(text) > 30:
                    assert text[:30] not in blob, f"示范文本原文泄漏：{c['doc_id']}"
    size = sum(p.stat().st_size for p in OUT.rglob("*")) / 2**20
    where = OUT.relative_to(ROOT)
    print(f"导出 {n} 份审查回放 + tenants / samples / health → {where}（{size:.1f} MB）")


if __name__ == "__main__":
    main()
