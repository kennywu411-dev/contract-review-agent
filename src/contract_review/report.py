"""审查报告导出（Word）：用户逐条采纳 / 驳回 / 改写之后，只把采纳和改写的意见写进 .docx。

结构：标题、当事人、摘要（最坏多花多少钱和谈判优先级，按已采纳的意见重算）、逐条意见
（条款、类型、等级、原文摘录、问题、修改建议、金额测算、依据原文引用）、页脚"构造数据，不构成法律意见"。
"""

from __future__ import annotations

import io
from datetime import datetime

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml.ns import qn
from docx.shared import Pt, RGBColor

from contract_review.contract_evalset import RISK_TYPES

FONT = "宋体"
FOOTER = "构造数据，不构成法律意见"
CITE_CHARS = 400  # 依据原文每条最多引这么多字
DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def risk_name(risk_type: str) -> str:
    return RISK_TYPES.get(risk_type, "其他风险" if risk_type == "other" else risk_type)


def yuan(x: float) -> str:
    return f"¥{x:,.2f}"


def _font(run, size: float | None = None, bold: bool = False, color: RGBColor | None = None):
    run.font.name = FONT
    run._element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT)
    if size:
        run.font.size = Pt(size)
    run.bold = bold
    if color is not None:
        run.font.color.rgb = color
    return run


def _para(doc_or_cell, text: str = "", size: float | None = None, bold: bool = False, **kw):
    p = doc_or_cell.add_paragraph()
    if text:
        _font(p.add_run(text), size, bold, kw.get("color"))
    return p


def _heading(doc, text: str, level: int):
    h = doc.add_heading(level=level)
    _font(h.add_run(text), color=RGBColor(0x1F, 0x2A, 0x44))
    return h


def kept_findings(findings: list[dict]) -> list[dict]:
    """只留采纳和改写的意见；改写的用用户写的修改建议替换。"""
    out = []
    for f in findings:
        if f.get("decision") == "accept":
            out.append(dict(f))
        elif f.get("decision") == "edit":
            out.append(dict(f) | {"suggestion": f.get("edited_suggestion") or f.get("suggestion")})
    return out


def adjusted_summary(quant: dict | None, findings: list[dict]) -> dict | None:
    """金额合计按已采纳的意见重算：被驳回的意见挂着的测算项从谈判优先级里去掉。

    没挂在任何意见上的测算项（如合规但多占用资金的付款条件）保留，和页面汇总区一致。"""
    summary = (quant or {}).get("summary") or {}
    priorities = summary.get("priorities") or []
    if not priorities:
        return None

    def keys(fs):
        return {k for f in fs for k in ((f.get("quant") or {}).get("keys") or [])}

    kept = keys(f for f in findings if f.get("decision") in ("accept", "edit"))
    dropped = keys(f for f in findings if f.get("decision") == "reject") - kept
    left = [p for p in priorities if p.get("key") not in dropped]
    sure = round(sum(p["amount"] for p in left if p.get("nature") == "sure"), 2)
    exposure = round(sum(p["amount"] for p in left if p.get("nature") == "exposure"), 2)
    return {
        "worst_total": round(sure + exposure, 2),
        "sure_total": sure,
        "exposure_total": exposure,
        "priorities": [p | {"rank": i} for i, p in enumerate(left, 1)],
        "dropped": len(priorities) - len(left),
    }


def _formula(f: dict, quant: dict | None) -> str:
    """意见挂着的测算项的算式（页面上点开金额看到的那一行）。"""
    keys = (f.get("quant") or {}).get("keys") or []
    items = {i.get("key"): i for i in (quant or {}).get("items") or []}
    return "；".join(items[k]["formula"] for k in keys if items.get(k, {}).get("formula"))


def _quant_text(f: dict, quant: dict | None) -> str:
    q = f.get("quant") or {}
    if not q:
        return ""
    if q.get("status") == "quantified" and q.get("amount"):
        formula = _formula(f, quant)
        return yuan(q["amount"]) + (f"\n{formula}" if formula else "")
    labels = {
        "unquantifiable": "无法量化",
        "needs_check": "需人工核对",
        "within_standard": "未超标",
    }
    status = labels.get(q.get("status", ""), q.get("status", ""))
    return f"{status}：{q['reason']}" if q.get("reason") else status


def build_report(body: dict) -> bytes:
    """body：ReportBody.model_dump()。返回 .docx 文件内容。"""
    findings = kept_findings(body.get("findings") or [])
    rejected = sum(1 for f in body.get("findings") or [] if f.get("decision") == "reject")
    citations = body.get("citations") or {}
    quant = body.get("quant")
    doc = Document()
    style = doc.styles["Normal"]
    style.font.name = FONT
    style.font.size = Pt(10.5)
    style.element.get_or_add_rPr().get_or_add_rFonts().set(qn("w:eastAsia"), FONT)

    title = doc.add_heading(level=0)
    _font(title.add_run(f"{body.get('title') or '合同'} 审查报告"))
    side = f"（{body['our_side']}方）" if body.get("our_side") in ("甲", "乙") else ""
    _para(doc, f"我方：{body.get('our_name') or '未填写'}{side}")
    _para(doc, f"对方：{body.get('counterparty') or '未填写'}")
    _para(
        doc,
        f"导出时间：{datetime.now():%Y-%m-%d %H:%M}　导出意见 {len(findings)} 条"
        + (f"（另有 {rejected} 条已驳回，未导出）" if rejected else ""),
        size=9,
        color=RGBColor(0x66, 0x66, 0x66),
    )

    _heading(doc, "一、摘要", 1)
    adj = adjusted_summary(quant, body.get("findings") or [])
    if adj:
        p = _para(doc)
        _font(p.add_run("按现在的条款签，最坏情况多花 "))
        _font(p.add_run(yuan(adj["worst_total"])), 14, bold=True, color=RGBColor(0xB4, 0x23, 0x18))
        _para(
            doc,
            f"不改就确定多花 {yuan(adj['sure_total'])} · 最坏情景下的敞口 "
            f"{yuan(adj['exposure_total'])}"
            + ("（已去掉被驳回意见对应的金额）" if adj["dropped"] else ""),
            size=9,
        )
        _para(doc, "谈判优先级", bold=True)
        for p in adj["priorities"]:
            _para(doc, f"{p['rank']}. {p.get('clause') or ''} {p['title']}　{yuan(p['amount'])}")
    if body.get("summary"):
        _para(doc, "总体结论", bold=True)
        for line in str(body["summary"]).splitlines():
            if line.strip():
                _para(doc, line.strip())
    if not adj and not body.get("summary"):
        _para(doc, f"共 {len(findings)} 条审查意见，逐条见下文。")

    _heading(doc, "二、逐条意见", 1)
    if not findings:
        _para(doc, "没有采纳的审查意见。")
    for n, f in enumerate(findings, 1):
        clause = f.get("clause") or "缺失条款"
        _heading(doc, f"{n}. {clause}｜{risk_name(f.get('risk_type', ''))}｜{f['level']}风险", 2)
        rows = [
            ("原文摘录", f.get("quote") or "（条款缺失，无原文）"),
            ("问题", f.get("reason") or ""),
            ("修改建议（已改写）" if f.get("decision") == "edit" else "修改建议", f["suggestion"]),
        ]
        amount = _quant_text(f, quant)
        if amount:
            rows.append(("金额测算", amount))
        if f.get("needs_human_review"):
            rows.append(("复核", "依据不足或拿不准，建议转法务人工复核"))
        table = doc.add_table(rows=0, cols=2)
        table.style = "Table Grid"
        for k, v in rows:
            cells = table.add_row().cells
            cells[0].width = Pt(80)
            _font(cells[0].paragraphs[0].add_run(k), bold=True)
            _font(cells[1].paragraphs[0].add_run(str(v)))
        refs = [c for c in f.get("citations") or [] if c in citations]
        if refs:
            _para(doc, "依据原文", bold=True)
        for cid in refs:
            c = citations[cid]
            if c.get("kind") == "table":  # 台账查询结果：列名 + 前 10 行
                p = _para(doc, f"[{cid}] 供应商台账查询结果", size=9, bold=True)
                rows_ = [" | ".join(map(str, r)) for r in (c.get("rows") or [])[:10]]
                text = "\n".join([" | ".join(c.get("columns") or []), *rows_])
            else:
                where = "、".join(c.get("articles") or [])
                p = _para(doc, f"[{cid}] 《{c.get('title', '')}》{where}", size=9, bold=True)
                text = str(c.get("text", "")).strip()
            if len(text) > CITE_CHARS:
                text = text[:CITE_CHARS] + "……"
            q = _para(doc, text, size=9, color=RGBColor(0x44, 0x44, 0x44))
            q.paragraph_format.left_indent = Pt(18)
            p.paragraph_format.space_after = Pt(0)

    footer = doc.sections[0].footer.paragraphs[0]
    footer.alignment = WD_ALIGN_PARAGRAPH.CENTER
    _font(footer.add_run(FOOTER), 9, color=RGBColor(0x88, 0x88, 0x88))
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
