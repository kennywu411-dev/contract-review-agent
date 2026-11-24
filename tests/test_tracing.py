"""追踪：没配置时完全不介入；配置后每次审查一条 agent observation，
每个子 Agent 一个子 agent observation，每次模型调用一个 generation。"""

from contract_review import tracing
from contract_review.multi_agent import review_contract_multi
from tests.test_multi_agent import CONTRACT, RoutedLLM, f
from tests.test_tools import box, ch


class FakeObs:
    def __init__(self, log, name, **kw):
        self.log, self.name, self.kw, self.updates = log, name, kw, []
        log.append(self)

    def start_observation(self, name, **kw):
        return FakeObs(self.log, name, parent=self.name, **kw)

    def update(self, **kw):
        self.updates.append(kw)

    def end(self):
        self.kw["ended"] = True


class FakeClient:
    def __init__(self):
        self.log = []

    def start_observation(self, name, **kw):
        return FakeObs(self.log, name, **kw)


EXTRA = {
    "pricing": {"our_side": "甲", "summary": "p", "findings": [f("第四条", "inspection")]},
    "liability": {"our_side": "甲", "summary": "l", "findings": [f("第八条", "penalty")]},
    "rights": {"our_side": "甲", "summary": "r", "findings": []},
}


def run(llm):
    return review_contract_multi(
        CONTRACT, "huaxin", llm, lambda: box([ch("law", "common", "法条")]), quant=False
    )


def test_disabled_by_default(monkeypatch):
    monkeypatch.delenv("LANGFUSE_PUBLIC_KEY", raising=False)
    tracing.client.cache_clear()
    llm = RoutedLLM()
    with tracing.Trace("review", {}) as t:
        assert t.wrap(llm) is llm and t.span is None
    assert not tracing.enabled()


def test_review_trace_has_subagents_and_generations(monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(tracing, "client", lambda: fake)
    plain = run(RoutedLLM(extra=EXTRA))
    with tracing.Trace("review", {"chars": len(CONTRACT)}, {"tenant": "huaxin"}) as t:
        r = run(t.wrap(RoutedLLM(extra=EXTRA)))
        t.finish({"kind": r.kind})
    # 包一层不改变审查结果
    assert [(x["clause"], x["risk_type"]) for x in r.findings] == [
        (x["clause"], x["risk_type"]) for x in plain.findings
    ]
    root = fake.log[0]
    assert root.name == "review" and root.kw["as_type"] == "agent" and root.kw["ended"]
    assert root.updates[-1]["output"] == {"kind": "review"}
    agents = {o.name for o in fake.log if o.kw.get("as_type") == "agent" and o is not root}
    assert agents == {"planner", "pricing", "liability", "rights"}
    assert all(o.kw.get("parent") == "review" for o in fake.log if o.name in agents)
    gens = [o for o in fake.log if o.kw.get("as_type") == "generation"]
    assert len(gens) == 7  # 主审 1 次 + 三组各 2 次（检索、提交）
    assert {g.kw["parent"] for g in gens} == agents
    assert all(g.kw["ended"] and g.kw["model"] == "claude-haiku-5-5" for g in gens)
    last = gens[-1].updates[-1]
    assert last["usage_details"]["input"] == 100 and last["cost_details"]["total"] > 0
    assert all(o.kw.get("ended") for o in fake.log)  # 子 Agent 调用终止工具后都已关闭


def test_error_marks_generation_and_trace(monkeypatch):
    fake = FakeClient()
    monkeypatch.setattr(tracing, "client", lambda: fake)

    class Boom:
        model = "claude-haiku-5-5"

        def create(self, **kw):
            raise RuntimeError("网络断了")

    try:
        with tracing.Trace("review", {}) as t:
            t.wrap(Boom(), agent="verify").create(messages=[{"role": "user", "content": "x"}])
    except RuntimeError:
        pass
    gen = next(o for o in fake.log if o.kw.get("as_type") == "generation")
    assert gen.updates[-1]["level"] == "ERROR" and gen.kw["ended"]
    assert fake.log[0].updates[-1]["level"] == "ERROR"


def test_agent_of_classifies_calls():
    assert tracing.agent_of({"tools": [{"name": "plan_review"}]}) == "planner"
    msgs = [{"role": "user", "content": "【责任与违约】你是专职审查员"}]
    assert tracing.agent_of({"tools": [{"name": "submit_review"}], "messages": msgs}) == "liability"
    assert tracing.agent_of({"tools": [{"name": "submit_review"}], "messages": []}) == "review"
    assert tracing.agent_of({"tools": [{}], "tool_choice": {"type": "tool"}}) == "quant"
