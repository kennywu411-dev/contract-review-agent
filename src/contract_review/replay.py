"""回放模式（CRA_MODE=replay）：不调用模型，按录制时的节奏重放 runs/demo/ 里的真实审查。

录制文件由 record_demo.py 生成（走 RealEngine.review，和 Web 审查页同一条路径），每份一个 JSON：
{contract_id, tenant, sql_backend, turns: [{question, trace, verify, events, wall_ms}]}。
events 是录制时 on_step 回调的时间戳（agent、step、t_ms），trace["steps"] 是每一步的完整记录。

重放引擎和 RealEngine 的 review / ask 接口相同，api.py 的会话、记忆、SSE 推送代码原样复用，
所以事件序列和数据形状与实时模式一致：
- step：从 trace["steps"] 里按 (agent, step) 取出那一步的记录，按录制的 t_ms 推送。
  主审（planner）在实时模式里推送的是不带 agent 字段的原始记录，这里同样去掉；
  专职组和金额测算带 agent 字段，和实时模式一样保留。
- review：用 trace["result"] 等字段还原 ReviewResult（字段对照见 replay_result）。
- verified：录制的 asdict(ver) 原样还原成 VerifiedReview。

匹配规则：合同全文去掉所有空白后完全相同、且我方公司（tenant）相同；匹配不到抛 ReplayMiss。
反问的那份（录制时先反问、再带"我方是 X 方"重审）：首轮重放反问，同一会话的下一次追问
和录制的回答同义（原句一致，或说的是同一方）时重放第二轮，否则提示回放只录了那一种回答。
"""

from __future__ import annotations

import copy
import json
import os
import re
import time
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from contract_review.config import ROOT, TENANTS
from contract_review.contract_evalset import CONTRACTS_PATH, CONTRACTS_V2_PATH

DEMO_DIR = ROOT / "runs" / "demo"
V3_PATH = ROOT / "evals" / "contracts_v3.jsonl"
# 录制过的示例合同 → 演示的能力；也是 /api/samples 里的排序（和 record_demo.py 的默认顺序一致）
DEMO_TAGS = {
    "v3-goods-12": "金额测算",
    "v3-agri-10": "台账比价",
    "goods-r3": "反问补全立场",
    "v2-agri-r2": "跨条款风险",
    "v2-dproc-r3": "我方是乙方",
    "agri-c2": "干净合同不误报",
}
MISS_MESSAGE = "回放模式只能审查录制过的示例合同；配置 API key 后可以审查任意合同"
FOLLOWUP_MESSAGE = "回放模式只能重放录制过的对话，这一轮没有录制；配置 API key 后可以自由追问"
ASK_MESSAGE = "回放模式没有录制法规问答；配置 API key 后可以使用法规问答"
_SPACES = re.compile(r"\s+")
_PUNCT = re.compile(r"[\s，。,.！!？?：:；;、]+")
_SIDE = re.compile(r"[甲乙]方")
_HEAD = re.compile(r"^\s*第[零一二三四五六七八九十百\d]+条(?!的|约定|规定|所|中|之|项下|第)", re.M)


class ReplayMiss(Exception):
    """回放模式下没有对应录制：消息直接推给前端（不加异常类名）。"""


def mode() -> str:
    """CRA_MODE=replay 为回放模式；其余（默认）为实时模式。"""
    return "replay" if os.environ.get("CRA_MODE", "").strip().lower() == "replay" else "live"


def speed() -> float:
    """CRA_REPLAY_SPEED：回放倍速，默认 1（按录制时的真实耗时）；填错或 ≤0 时按 1。"""
    try:
        s = float(os.environ.get("CRA_REPLAY_SPEED", "1"))
    except ValueError:
        return 1.0
    return s if s > 0 else 1.0


def normalize(text: str) -> str:
    return _SPACES.sub("", text or "")


def same_answer(question: str, recorded: str) -> bool:
    """追问和录制的回答是否同义：去掉空白和标点后相同，或提到的甲乙方完全一致。

    "我是甲方""甲方"都算；"我方是乙方"、"不是甲方是乙方"不算，免得用甲方的录制回答乙方的问题。"""
    if _PUNCT.sub("", question) == _PUNCT.sub("", recorded):
        return True
    want = set(_SIDE.findall(recorded))
    return bool(want) and set(_SIDE.findall(question)) == want


def followup_of(rec: Recording) -> str:
    """反问那份录制的第二轮回答（比如"我方是甲方。"），前端据此只放开这一个按钮；其他录制为空。"""
    if len(rec.turns) > 1 and rec.turns[0]["trace"]["result"]["kind"] == "clarify":
        return rec.turns[1]["question"]
    return ""


def count_clauses(text: str) -> int:
    return len(_HEAD.findall(text or ""))


@cache
def evalset_contracts() -> dict[str, dict]:
    """v1、v2、v3 三套评测集里的合同（只取样例需要的字段），按 id 索引。"""
    out: dict[str, dict] = {}
    for path, kind in ((V3_PATH, "v3"), (CONTRACTS_PATH, "v1"), (CONTRACTS_V2_PATH, "v2")):
        if not path.exists():
            continue
        for line in path.read_text("utf-8").splitlines():
            if not line.strip():
                continue
            d = json.loads(line)
            out[d["id"]] = {
                "id": d["id"],
                "title": d["title"],
                "tenant": d["tenant"],
                "our_side": d.get("our_side", ""),
                "our_name": d.get("our_name", ""),
                "counterparty": d.get("counterparty", ""),
                "clarify": bool(d.get("clarify", False)),
                "text": d["text"],
                "lines": (d.get("variants") or {}).get("lines"),
                "evalset": kind,
            }
    return out


@dataclass
class Recording:
    contract_id: str
    tenant: str
    text: str
    turns: list[dict]


@cache
def recordings(demo_dir: Path = DEMO_DIR) -> dict[str, Recording]:
    """runs/demo/*.json 里能在评测集找到合同全文的录制，按 DEMO_TAGS 的顺序排。"""
    contracts = evalset_contracts()
    found: dict[str, Recording] = {}
    for p in sorted(demo_dir.glob("*.json")) if demo_dir.is_dir() else []:
        d = json.loads(p.read_text("utf-8"))
        c = contracts.get(d.get("contract_id", ""))
        if c is None or not d.get("turns"):
            continue
        found[d["contract_id"]] = Recording(d["contract_id"], d["tenant"], c["text"], d["turns"])
    order = list(DEMO_TAGS)
    return dict(
        sorted(found.items(), key=lambda kv: order.index(kv[0]) if kv[0] in order else len(order))
    )


def match(contract: str, tenant: str, demo_dir: Path = DEMO_DIR) -> Recording:
    """按合同全文（去掉空白后）匹配录制；全文对上但公司不同，提示换成录制时的公司。"""
    body = normalize(contract)
    for rec in recordings(demo_dir).values():
        if normalize(rec.text) != body:
            continue
        if rec.tenant != tenant:
            raise ReplayMiss(
                f"这份示例合同录制时的我方是{TENANTS.get(rec.tenant, rec.tenant)}，"
                "回放模式下请选这家公司；配置 API key 后可以换任意公司审查"
            )
        return rec
    raise ReplayMiss(MISS_MESSAGE)


# ---------------- 从录制还原实时模式的数据 ----------------


def step_records(turn: dict) -> list[tuple[float, dict]]:
    """[(录制时的 t_ms, 实时模式 on_step 推送的记录)]，按录制的推送顺序。"""
    pool: dict[tuple[str, int], list[dict]] = {}
    for st in turn["trace"].get("steps", []):
        pool.setdefault((st.get("agent", "planner"), st.get("step")), []).append(st)
    out = []
    for ev in turn.get("events", []):
        steps = pool.get((ev.get("agent", "planner"), ev.get("step")))
        if not steps:
            continue
        rec = dict(steps.pop(0))
        if rec.get("agent", "planner") == "planner":
            rec.pop("agent", None)  # 主审的 on_step 推送原始记录，不带 agent（multi_agent._plan）
        out.append((float(ev.get("t_ms", 0.0)), rec))
    return out


def replay_result(rec: Recording, turn: dict):
    """还原 ReviewResult：结论字段取 trace["result"]，引用、花费、耗时取 trace 顶层。

    steps（审查 agent 的模型调用次数）不在 result 里：按 trace 里非金额测算的步骤数还原，
    和 multi_agent / review_agent 的计数口径一致（金额测算那一步不计入 result.steps）。"""
    from contract_review.review_agent import ReviewResult

    trace = copy.deepcopy(turn["trace"])
    res = trace.get("result", {})
    return ReviewResult(
        tenant=rec.tenant,
        kind=res.get("kind", "fallback"),
        our_side=res.get("our_side", ""),
        summary=res.get("summary", ""),
        findings=res.get("findings", []),
        clarification=res.get("clarification", ""),
        answer=res.get("answer", ""),
        answer_clause=res.get("answer_clause"),
        answer_citations=res.get("answer_citations", []),
        answer_needs_human=res.get("answer_needs_human", False),
        invalid_citations=res.get("invalid_citations", []),
        citations=trace.get("citations", {}),
        quant=res.get("quant") or {},
        steps=sum(1 for s in trace.get("steps", []) if s.get("agent") != "quant"),
        cost_usd=trace.get("cost_usd", 0.0),
        latency_ms=trace.get("latency_ms", 0.0),
        trace=trace,
    )


def replay_verified(turn: dict):
    from contract_review.review_verify import VerifiedReview

    return VerifiedReview(**copy.deepcopy(turn["verify"]))


class ReplayEngine:
    """和 RealEngine 同样的接口；不加载检索模型、不连台账、不调用模型。"""

    def __init__(self, demo_dir: Path = DEMO_DIR, speed_factor: float | None = None) -> None:
        self.demo_dir = demo_dir
        self.speed = speed_factor or speed()

    def resolve(self, contract: str, contract_id: str | None) -> str:
        """全文对不上、但带了录制过的示例 id 时，换成录制时的合同全文（前端改过空白、标点等）。"""
        recs = recordings(self.demo_dir)
        body = normalize(contract)
        if any(normalize(r.text) == body for r in recs.values()):
            return contract
        if contract_id and contract_id in recs:
            return recs[contract_id].text
        return contract

    def review(
        self,
        contract: str,
        tenant: str,
        on_step,
        history: str = "",
        question: str = "",
        first_review: bool = False,
    ):
        rec = match(contract, tenant, self.demo_dir)
        if not question:
            turn = rec.turns[0]
        elif (
            first_review
            and len(rec.turns) > 1
            and rec.turns[0]["trace"]["result"]["kind"] == ("clarify")
        ):
            recorded = rec.turns[1]["question"]
            if not same_answer(question, recorded):
                raise ReplayMiss(
                    f"回放模式只录了回答“{recorded}”的那一轮；回答其他内容需要配置 API key"
                )
            turn = rec.turns[1]  # 首轮反问后用户补充立场：重放录制的第二轮
        else:
            raise ReplayMiss(FOLLOWUP_MESSAGE)
        t0 = time.perf_counter()

        def wait_until(t_ms: float) -> None:
            delay = t0 + t_ms / 1000 / self.speed - time.perf_counter()
            if delay > 0:
                time.sleep(delay)

        for t_ms, record in step_records(turn):
            wait_until(t_ms)
            on_step(record)
        wait_until(float(turn.get("wall_ms", 0.0)))  # 录制的总耗时里还有依据校验
        return replay_result(rec, turn), replay_verified(turn)

    def ask(self, question: str, tenant: str, on_step, history: str = ""):
        raise ReplayMiss(ASK_MESSAGE)


# ---------------- 示例合同的人话标签 ----------------


def _wan(yuan: float) -> str:
    v = f"{yuan / 10000:.1f}".removesuffix(".0")
    return f"¥{v} 万"


def _final(rec: Recording) -> tuple[dict, list[dict]]:
    turn = rec.turns[-1]
    return turn["trace"]["result"], turn["verify"]["findings"] or turn["trace"]["result"][
        "findings"
    ]


def demo_label(rec: Recording, contract: dict) -> str:
    """录制过的合同：数字全部从录制结果里读。"""
    tag = DEMO_TAGS.get(rec.contract_id, "")
    result, findings = _final(rec)
    n = len(findings)
    high = sum(1 for f in findings if f["level"] == "高")
    hm = sum(1 for f in findings if f["level"] != "低")
    types = {f["risk_type"] for f in findings}
    clauses = count_clauses(rec.text)
    q = result.get("quant") or {}
    if tag == "金额测算" and q.get("status") == "ok":
        lines = len(q.get("lines", []))
        return f"{lines} 行标的采购合同：算出最坏多花 {_wan(q['summary']['worst_total'])}"
    if tag == "台账比价" and q.get("lines"):
        devs = [
            (ln["unit_price"] / ln["ledger"]["avg"] - 1) * 100
            for ln in q["lines"]
            if ln.get("ledger") and ln["ledger"].get("avg")
        ]
        if devs:
            verdict = "报出单价偏高" if "unit_price" in types else "没有误报单价"
            return (
                f"{len(devs)} 个品目逐一比对台账均价：偏离 {min(devs):+.1f}%～{max(devs):+.1f}%，"
                f"{verdict}"
            )
    if tag == "反问补全立场" and rec.turns[0]["trace"]["result"]["kind"] == "clarify":
        extra = "，含单价高于台账历史价" if "unit_price" in types else ""
        return f"甲乙方留空：先反问我方立场，补全后报出 {n} 条意见{extra}"
    if tag == "跨条款风险":
        return f"{clauses} 条的长合同：跨条款查出 {n} 条意见（{high} 条高风险）"
    if tag == "我方是乙方" and result.get("our_side") == "乙":
        title = contract["title"]
        return f"我方是乙方的{title}（{clauses} 条）：报出 {n} 条意见（{high} 条高风险）"
    if tag == "干净合同不误报":
        low = n - hm
        tail = f"，仅 {low} 条低风险提示" if low else ""
        return f"干净合同（{contract['title']}）：高/中风险 {hm} 条{tail}"
    return f"{contract['title']}：报出 {n} 条意见（{high} 条高风险）"


def plain_label(c: dict) -> tuple[str, str]:
    """没录制的合同：只用合同本身的信息（标题、立场、条款数），不读金标准答案。"""
    parts = ["当事人留空，需先反问立场"] if c["clarify"] else [f"我方是{c['our_side']}方"]
    if c.get("lines"):
        parts.append(f"{c['lines']} 行标的")
    parts.append(f"{count_clauses(c['text'])} 个条款")
    if c["evalset"] == "v3":
        tag = "金额测算"
    elif c["clarify"]:
        tag = "反问补全立场"
    elif c["our_side"] == "乙":
        tag = "我方是乙方"
    else:
        tag = "逐条审查"
    return f"{c['title']}：{'，'.join(parts)}", tag
