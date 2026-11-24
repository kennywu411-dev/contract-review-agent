"""回放模式：不调用模型，重放 runs/demo/ 的录制，事件序列和数据形状与实时模式一致。"""

import json
import time

import pytest
from fastapi.testclient import TestClient

from contract_review import replay
from contract_review.api import create_app
from contract_review.review_agent import ReviewResult
from tests.test_api import FakeEngine, events

pytestmark = pytest.mark.skipif(
    not replay.recordings(), reason="没有 runs/demo 录制（record_demo.py 生成）"
)
DEMO_IDS = list(replay.DEMO_TAGS)


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("CRA_REPLAY_SPEED", "1000")
    return TestClient(create_app(mode="replay"))


def sample(client, cid):
    return next(s for s in client.get("/api/samples").json() if s["id"] == cid)


def review(client, s, **extra):
    body = {"contract": s["text"], "tenant": s["tenant"]} | extra
    return events(client.post("/api/review", json=body))


def test_health_reports_mode(client, monkeypatch):
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.setattr("contract_review.llm._load_dotenv", lambda: None)
    assert client.get("/api/health").json() == {"mode": "replay", "api_key": False}
    live = TestClient(create_app(engine=FakeEngine(), mode="live"))
    assert live.get("/api/health").json()["mode"] == "live"


def test_mode_from_env(monkeypatch):
    monkeypatch.setenv("CRA_MODE", "replay")
    assert replay.mode() == "replay"
    monkeypatch.setenv("CRA_MODE", "live")
    assert replay.mode() == "live"
    monkeypatch.setenv("CRA_REPLAY_SPEED", "abc")
    assert replay.speed() == 1.0


def test_replay_samples_only_recorded_with_labels(client):
    data = client.get("/api/samples").json()
    assert [s["id"] for s in data] == [c for c in DEMO_IDS if c in replay.recordings()]
    assert all(s["recorded"] and s["label"] and s["tag"] for s in data)
    by_id = {s["id"]: s for s in data}
    # 金额来自录制结果：worst_total = 384,706.94
    if "v3-goods-12" in by_id:
        assert by_id["v3-goods-12"]["label"] == "4 行标的采购合同：算出最坏多花 ¥38.5 万"
        assert by_id["v3-goods-12"]["tag"] == "金额测算"
    if "goods-r3" in by_id:
        assert by_id["goods-r3"]["our_name"] == ""  # 反问那份：当事人留空


def test_live_samples_recorded_first_and_all_labelled():
    data = TestClient(create_app(engine=FakeEngine(), mode="live")).get("/api/samples").json()
    recorded = [s for s in data if s["recorded"]]
    assert data[: len(recorded)] == recorded and len(data) > len(recorded)
    assert all(s["label"] and s["tag"] for s in data)
    assert len({s["id"] for s in data}) == len(data)


@pytest.mark.parametrize("cid", DEMO_IDS)
def test_replay_sequence_matches_live_shape(client, cid):
    if cid not in replay.recordings():
        pytest.skip("没有这份录制")
    rec = replay.recordings()[cid]
    evs = review(client, sample(client, cid))
    names = [n for n, _ in evs]
    turn = rec.turns[0]
    assert names == ["session"] + ["step"] * len(turn["events"]) + ["review", "verified", "done"]
    data = dict(evs)["review"]
    # 和实时模式完全相同的形状：r.to_dict()，trace 只留 trace_id
    assert set(data) == set(ReviewResult("huaxin", "review").to_dict())
    assert data["trace"] == {"trace_id": turn["trace"]["trace_id"]}
    assert data["findings"] == turn["trace"]["result"]["findings"]
    assert data["citations"] == json.loads(json.dumps(turn["trace"]["citations"]))
    assert dict(evs)["verified"] == turn["verify"]
    steps = [d for n, d in evs if n == "step"]
    # 主审推送的是原始记录（不带 agent），专职组和金额测算带 agent
    for st, ev in zip(steps, turn["events"], strict=True):
        assert st["step"] == ev["step"]
        assert st.get("agent", "planner") == ev["agent"]
        assert ("agent" in st) == (ev["agent"] != "planner")
        assert {"usage", "cost_usd", "llm_ms", "assistant", "tool_calls"} <= set(st)


def test_clarify_then_followup_replays_second_turn(client):
    if "goods-r3" not in replay.recordings():
        pytest.skip("没有这份录制")
    evs = review(client, sample(client, "goods-r3"))
    first = dict(evs)
    assert first["review"]["kind"] == "clarify" and first["review"]["clarification"]
    sid = first["session"]["session_id"]
    body = {"question": "我方是甲方。", "tenant": "huaxin", "session_id": sid}
    evs2 = events(client.post("/api/review", json=body))
    names = [n for n, _ in evs2]
    assert names[0] == "step" and names[-3:] == ["review", "verified", "done"]  # 追问不再发 session
    assert dict(evs2)["review"]["kind"] == "review" and dict(evs2)["review"]["findings"]
    # 录制里只有两轮：再追问提示配置 API key
    evs3 = events(client.post("/api/review", json=body | {"question": "第四条怎么改？"}))
    assert evs3 == [("error", {"message": replay.FOLLOWUP_MESSAGE}), ("done", {})]


def test_followup_on_reviewed_recording_is_not_recorded(client):
    cid = next(c for c in DEMO_IDS if c != "goods-r3" and c in replay.recordings())
    s = sample(client, cid)
    sid = dict(review(client, s))["session"]["session_id"]
    body = {"question": "第一条怎么改？", "tenant": s["tenant"], "session_id": sid}
    evs = events(client.post("/api/review", json=body))
    assert evs[-2:] == [("error", {"message": replay.FOLLOWUP_MESSAGE}), ("done", {})]


def test_unknown_contract_returns_error_then_done(client):
    evs = review(client, {"text": "第一条 随便写的合同。", "tenant": "huaxin"})
    assert [n for n, _ in evs] == ["session", "error", "done"]
    assert evs[1][1]["message"] == replay.MISS_MESSAGE


def test_match_ignores_whitespace_and_checks_tenant(client):
    s = sample(client, DEMO_IDS[0])
    spaced = s["text"].replace("\n", "\n\n  ")
    assert [n for n, _ in review(client, s | {"text": spaced})][-3:] == [
        "review",
        "verified",
        "done",
    ]
    other = next(t for t in ("huaxin", "yunqi", "ruifeng") if t != s["tenant"])
    evs = review(client, s | {"tenant": other})
    assert evs[1][0] == "error" and "录制时的我方是" in evs[1][1]["message"]


def test_contract_id_fallback_when_text_edited(client):
    s = sample(client, DEMO_IDS[0])
    evs = review(client, s | {"text": s["text"] + "\n补充：双方确认。"}, contract_id=s["id"])
    assert [n for n, _ in evs][-3:] == ["review", "verified", "done"]


def test_ask_in_replay_returns_clear_error(client):
    evs = events(client.post("/api/ask", json={"question": "定金上限多少", "tenant": "huaxin"}))
    assert evs == [("error", {"message": replay.ASK_MESSAGE}), ("done", {})]


def test_replay_follows_recorded_timing():
    rec = next(iter(replay.recordings().values()))
    turn = rec.turns[0]
    factor = turn["wall_ms"] / 50  # 整轮压到约 50 毫秒
    engine = replay.ReplayEngine(speed_factor=factor)
    stamps = []
    t0 = time.perf_counter()
    engine.review(rec.text, rec.tenant, lambda r: stamps.append(time.perf_counter() - t0))
    elapsed = (time.perf_counter() - t0) * 1000
    assert len(stamps) == len(turn["events"]) and stamps == sorted(stamps)
    assert 45 <= elapsed < 1000
    first = turn["events"][0]["t_ms"] / factor / 1000
    assert stamps[0] >= first * 0.9


def test_same_answer():
    rec = "我方是甲方。"
    assert replay.same_answer("我方是甲方。", rec)
    assert replay.same_answer("我方是甲方", rec)
    assert replay.same_answer("我是甲方", rec)
    assert not replay.same_answer("我方是乙方。", rec)
    assert not replay.same_answer("不是甲方，是乙方", rec)
    assert not replay.same_answer("第四条怎么改？", rec)


def test_clarify_followup_with_other_side_is_refused(client):
    if "goods-r3" not in replay.recordings():
        pytest.skip("没有这份录制")
    s = sample(client, "goods-r3")
    assert s["followup"] == "我方是甲方。"
    sid = dict(review(client, s))["session"]["session_id"]
    body = {"question": "我方是乙方。", "tenant": "huaxin", "session_id": sid}
    evs = events(client.post("/api/review", json=body))
    assert evs[-2][0] == "error" and "我方是甲方" in evs[-2][1]["message"]
    # 被拒后还能用录制的回答继续
    evs2 = events(client.post("/api/review", json=body | {"question": "我是甲方"}))
    assert dict(evs2)["review"]["kind"] == "review"
