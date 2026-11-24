"""导出 Word 审查报告：只写采纳和改写的意见；读回 .docx 检查内容。"""

import io

from docx import Document
from fastapi.testclient import TestClient

from contract_review.api import create_app
from contract_review.report import DOCX_MIME, adjusted_summary
from tests.test_api import FakeEngine


def finding(clause, rtype, suggestion, decision, keys=(), amount=None, **kw):
    q = {"status": "quantified", "keys": list(keys), "amount": amount, "reason": ""}
    return {
        "clause": clause,
        "risk_type": rtype,
        "level": "高",
        "quote": f"{clause}原文",
        "reason": f"{clause}的问题",
        "suggestion": suggestion,
        "citations": ["C1", "T1"],
        "needs_human_review": False,
        "quant": q if keys else {"status": "unquantifiable", "keys": [], "reason": "取决于损失"},
        "decision": decision,
    } | kw


QUANT = {
    "summary": {
        "sure_total": 124920.0,
        "exposure_total": 233075.25,
        "worst_total": 357995.25,
        "priorities": [
            {
                "rank": 1,
                "key": "deposit_excess",
                "title": "定金超过法定上限 20% 的部分",
                "clause": "第六条",
                "nature": "exposure",
                "amount": 164137.5,
            },
            {
                "rank": 2,
                "key": "price_overpay",
                "title": "单价高于台账历史均价：本单多付",
                "clause": "第一条",
                "nature": "sure",
                "amount": 124920.0,
            },
            {
                "rank": 3,
                "key": "penalty_gap",
                "title": "违约金不对等",
                "clause": "第九条",
                "nature": "exposure",
                "amount": 68937.75,
            },
        ],
    },
    "items": [
        {"key": "price_overpay", "formula": "液压油：（2,284 − 1,659.4）× 200 = 124,920.00 元"}
    ],
}
BODY = {
    "title": "工业品买卖合同",
    "our_name": "华信制造有限公司",
    "counterparty": "南通海拓润滑油有限公司",
    "our_side": "甲",
    "summary": "价款与履约：发现三处问题。",
    "findings": [
        finding(
            "第一条", "unit_price", "单价改为 1,700 元/桶", "accept", ["price_overpay"], 124920.0
        ),
        finding(
            "第六条",
            "deposit",
            "定金改为 20%（驳回的建议）",
            "reject",
            ["deposit_excess"],
            164137.5,
        ),
        finding(
            "第九条",
            "penalty",
            "原来的违约金建议",
            "edit",
            ["penalty_gap"],
            68937.75,
            edited_suggestion="双方逾期违约金均为每日万分之三（用户改写）",
        ),
        finding("第四条", "inspection", "检验期改为十五日", "accept"),
    ],
    "citations": {
        "C1": {
            "kind": "doc",
            "title": "华信制造有限公司合同审查管理规范（构造）",
            "articles": ["第十条"],
            "text": "第十条 约定定金的，定金数额不得超过合同标的额的百分之二十。",
        },
        "T1": {"kind": "table", "columns": ["item", "avg_price"], "rows": [["液压油", 1659.4]]},
    },
    "quant": QUANT,
}


def all_text(doc) -> str:
    parts = [p.text for p in doc.paragraphs]
    for t in doc.tables:
        parts += [c.text for row in t.rows for c in row.cells]
    parts += [p.text for p in doc.sections[0].footer.paragraphs]
    return "\n".join(parts)


def test_report_docx_only_accepted_and_edited():
    client = TestClient(create_app(engine=FakeEngine(), mode="live"))
    r = client.post("/api/report.docx", json=BODY)
    assert r.status_code == 200
    assert r.headers["content-type"] == DOCX_MIME
    assert "attachment" in r.headers["content-disposition"]
    text = all_text(Document(io.BytesIO(r.content)))
    assert "工业品买卖合同 审查报告" in text and "华信制造有限公司（甲方）" in text
    assert "单价改为 1,700 元/桶" in text and "检验期改为十五日" in text
    assert "双方逾期违约金均为每日万分之三（用户改写）" in text and "修改建议（已改写）" in text
    assert "驳回的建议" not in text and "原来的违约金建议" not in text
    assert "第六条｜" not in text and "另有 1 条已驳回" in text
    # 摘要按采纳的意见重算：去掉被驳回的定金一项
    assert "¥193,857.75" in text and "定金超过法定上限" not in text
    assert "液压油：（2,284 − 1,659.4）× 200" in text  # 金额测算带算式
    assert "定金数额不得超过合同标的额的百分之二十" in text and "供应商台账查询结果" in text
    assert "构造数据，不构成法律意见" in text


def test_edit_without_text_rejected():
    client = TestClient(create_app(engine=FakeEngine(), mode="live"))
    body = BODY | {"findings": [finding("第一条", "unit_price", "s", "edit")]}
    r = client.post("/api/report.docx", json=body)
    assert r.status_code == 422 and "改写" in r.json()["detail"]


def test_adjusted_summary_keeps_unattached_items():
    adj = adjusted_summary(QUANT, [finding("第九条", "penalty", "s", "reject", ["penalty_gap"])])
    assert [p["key"] for p in adj["priorities"]] == ["deposit_excess", "price_overpay"]
    assert adj["worst_total"] == 289057.5 and adj["dropped"] == 1
    assert adjusted_summary(None, []) is None
