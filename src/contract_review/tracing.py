"""可选的 Langfuse 追踪：每次审查一条 agent observation，每个子 Agent 一个子 agent observation，
每次模型调用一个 generation（模型、输入、输出、token、花费）。

默认关闭，不影响任何行为和评测（评测脚本不经过这里）；设置了 LANGFUSE_PUBLIC_KEY /
LANGFUSE_SECRET_KEY（以及自部署时的 LANGFUSE_HOST）并安装可选依赖（uv sync --extra tracing）
后自动打开。自部署 Langfuse 见 docs/tracing.md。

做法（Langfuse Python SDK 的 start_observation）：RealEngine 每次审查开一个 Trace，把这次要用的模型
包一层 TracedLLM 再交给审查代码；审查逻辑一行不改。模型调用的统一入口是 llm.create，
TracedLLM 在这里上报 generation。多 Agent 的三个专职组在线程池里并行，contextvar 传不过去，
所以不用"当前 observation"，而是每个 TracedLLM 直接持有本次审查的 Trace；
generation 属于哪个子 Agent 由这次调用的工具和用户消息判断（见 agent_of），
子 Agent observation 在第一次调用时创建，调用了终止工具（或本轮结束）时关闭。
"""

from __future__ import annotations

import logging
import os
import threading
from functools import cache
from typing import Any

from contract_review.llm import cost_usd

log = logging.getLogger(__name__)

# 调用了这些工具，说明这个子 Agent 的工具循环结束了
TERMINAL_TOOLS = {
    "plan_review",
    "submit_review",
    "ask_clarification",
    "answer_followup",
    "final_answer",
}
# 多 Agent 专职组：用户消息以"【组名】"开头（multi_agent._subagent）
GROUP_LABELS = {"价款与履约": "pricing", "责任与违约": "liability", "权利与争议": "rights"}
MAX_TEXT = 4000


@cache
def client() -> Any | None:
    """配置了密钥且装了 langfuse 才返回客户端；否则 None（追踪关闭）。"""
    if not (os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")):
        return None
    try:
        from langfuse import get_client
    except ImportError:
        log.warning("设置了 LANGFUSE_* 但没装 langfuse：uv sync --extra tracing")
        return None
    return get_client()


def enabled() -> bool:
    return client() is not None


def _text(content: Any) -> str:
    return (content if isinstance(content, str) else str(content))[:MAX_TEXT]


def agent_of(kwargs: dict) -> str:
    """按这次模型调用的参数判断是哪个子 Agent 发起的（只读参数，不改调用）。"""
    tools = {t.get("name") for t in kwargs.get("tools") or []}
    messages = kwargs.get("messages") or []
    first = messages[0].get("content", "") if messages else ""
    if "plan_review" in tools:
        return "planner"
    if "submit_review" in tools:
        if isinstance(first, str) and first.startswith("【"):
            label = first[1 : first.find("】")]
            return GROUP_LABELS.get(label, label)
        return "review"  # 单 Agent 审查、追问轮
    if kwargs.get("tool_choice", {}).get("type") == "tool":
        return "quant"  # 金额测算：强制调用抄数工具（quant_extract._call）
    if "final_answer" in tools:
        return "ask"  # 法规问答
    return "llm"


def _output(resp: Any) -> list[dict]:
    out = []
    for b in getattr(resp, "content", []) or []:
        if b.type == "text":
            out.append({"type": "text", "text": b.text[:MAX_TEXT]})
        elif b.type == "tool_use":
            out.append({"type": "tool_use", "name": b.name, "input": _text(b.input)})
    return out


class Trace:
    """一次审查（或问答）的根 observation。追踪关闭时所有方法都是空操作。"""

    def __init__(self, name: str, input: dict, metadata: dict | None = None) -> None:
        lf = client()
        self.span = (
            lf.start_observation(name=name, as_type="agent", input=input, metadata=metadata or {})
            if lf
            else None
        )
        self.children: dict[str, Any] = {}
        self.lock = threading.Lock()
        self.finished = False

    def wrap(self, llm, agent: str | None = None):
        """agent 为空时按每次调用的参数判断子 Agent；关闭时原样返回。"""
        return TracedLLM(llm, self, agent) if self.span is not None else llm

    def child(self, agent: str):
        with self.lock:
            obs = self.children.get(agent)
            if obs is None:
                obs = self.span.start_observation(name=agent, as_type="agent")
                self.children[agent] = obs
            return obs

    def close_child(self, agent: str) -> None:
        with self.lock:
            obs = self.children.pop(agent, None)
        if obs is not None:
            obs.end()

    def finish(self, output: dict | None = None, error: str = "") -> None:
        """写输出并关闭；只生效一次（正常结束时调用，异常时由 __exit__ 调用）。"""
        if self.span is None or self.finished:
            return
        self.finished = True
        with self.lock:
            left, self.children = list(self.children.values()), {}
        for obs in left:  # 步数用完、没调终止工具的子 Agent
            obs.end()
        kw: dict[str, Any] = {"output": output or {}}
        if error:
            kw |= {"level": "ERROR", "status_message": error[:500]}
        self.span.update(**kw)
        self.span.end()

    def __enter__(self) -> Trace:
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.finish(error=f"{exc_type.__name__}: {exc}" if exc is not None else "")


class TracedLLM:
    """包一层模型：每次 create 作为对应子 Agent 的 generation 上报。接口和被包的模型相同。"""

    def __init__(self, inner, trace: Trace, agent: str | None = None) -> None:
        self.inner = inner
        self.trace = trace
        self.agent = agent
        self.model = inner.model

    def __getattr__(self, name):  # client、fallbacks 等其他属性原样转给被包的模型
        return getattr(self.inner, name)

    def create(self, **kwargs: Any) -> Any:
        agent = self.agent or agent_of(kwargs)
        messages = kwargs.get("messages") or []
        gen = self.trace.child(agent).start_observation(
            name=f"llm:{agent}",
            as_type="generation",
            model=self.model,
            input=_text(messages[-1].get("content", "")) if messages else "",
            metadata={"turns": len(messages), "max_tokens": kwargs.get("max_tokens")},
        )
        try:
            resp = self.inner.create(**kwargs)
        except Exception as e:
            gen.update(level="ERROR", status_message=f"{type(e).__name__}: {e}"[:500])
            gen.end()
            self.trace.close_child(agent)
            raise
        usage = resp.usage
        gen.update(
            model=getattr(resp, "model", None) or self.model,
            output=_output(resp),
            usage_details={
                "input": usage.input_tokens,
                "output": usage.output_tokens,
                "cache_read_input_tokens": getattr(usage, "cache_read_input_tokens", 0) or 0,
                "cache_creation_input_tokens": getattr(usage, "cache_creation_input_tokens", 0)
                or 0,
            },
            # 花费用项目自己的价目表算（llm.PRICING），和 trace、评测报告同一个口径
            cost_details={"total": cost_usd(self.model, usage)},
            metadata={"stop_reason": getattr(resp, "stop_reason", None)},
        )
        gen.end()
        uses = [b.name for b in getattr(resp, "content", []) or [] if b.type == "tool_use"]
        # 这一轮没有工具调用、调用了终止工具，或是一次性调用（金额测算、校验）：子 Agent 结束
        if not uses or TERMINAL_TOOLS & set(uses) or agent in ("quant", "verify", "llm"):
            self.trace.close_child(agent)
        return resp


def review_output(r, ver) -> dict:
    """根 observation 的输出：结论、意见数、转人工数、金额合计、花费。"""
    q = (r.quant or {}).get("summary") or {}
    findings = ver.findings or r.findings
    return {
        "kind": r.kind,
        "our_side": r.our_side,
        "findings": len(findings),
        "high": sum(1 for f in findings if f.get("level") == "高"),
        "needs_human_review": sum(1 for f in findings if f.get("needs_human_review")),
        "verify_flagged": ver.flagged,
        "worst_total": q.get("worst_total"),
        "trace_id": r.trace.get("trace_id"),
        "cost_usd": r.cost_usd + ver.cost_usd,
        "steps": r.steps,
    }
