"""上传合同转文本：现场用 python-docx 生成 Word 夹具，转出来的文本要能被条款切分识别。"""

import io
from pathlib import Path

import pytest
from docx import Document
from fastapi.testclient import TestClient

from contract_review.api import create_app
from contract_review.extract import ExtractError, clean_markdown, extract_text, fix_radicals
from contract_review.multi_agent import split_contract
from tests.test_api import FakeEngine

DOCX_MIME = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"


def make_docx() -> bytes:
    doc = Document()
    doc.add_heading("工业品买卖合同", level=0)
    doc.add_paragraph("甲方（买受人）：华信制造有限公司")
    doc.add_paragraph("乙方（出卖人）：常州驰远电机有限公司")
    doc.add_heading("第一条 标的、数量和价款", level=2)
    p = doc.add_paragraph("单价：人民币")
    p.add_run("3600").bold = True
    p.add_run("元/台，数量 10 台。")
    table = doc.add_table(rows=2, cols=3)
    for i, v in enumerate(["品名", "单价", "数量"]):
        table.rows[0].cells[i].text = v
    for i, v in enumerate(["电动机", "3600", "10"]):
        table.rows[1].cells[i].text = v
    doc.add_paragraph("第二条 检验与验收")
    doc.add_paragraph("乙方交付后 2 日内甲方未提出异议的，视为验收合格。")
    doc.add_paragraph("第三条 争议解决")
    doc.add_paragraph("由乙方住所地人民法院管辖。")
    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


@pytest.fixture
def client():
    return TestClient(create_app(engine=FakeEngine(), mode="live"))


def test_docx_to_text_keeps_clause_headings():
    text = extract_text(make_docx(), "合同.docx")
    _, clauses = split_contract(text)
    assert list(clauses) == ["第一条", "第二条", "第三条"]
    assert "**" not in text and "#" not in text and "|" not in text
    assert "单价：人民币3600元/台" in text and "电动机  3600  10" in text
    assert "\n\n" not in text


def test_clean_markdown_strips_marks():
    md = "# 合同\n\n\n\n## **第一条** 价款\\_说明\n| a | b |\n|---|---|\n| 1 | 2 |\n![x](y.png)[链接](http://x)"
    assert clean_markdown(md) == "合同\n第一条 价款_说明\na  b\n1  2\n链接"


def test_txt_utf8_and_gbk():
    body = "第一条 价款\n单价 100 元。"
    assert extract_text(body.encode("utf-8"), "a.txt") == body
    assert extract_text(body.encode("gbk"), "a.TXT") == body


@pytest.mark.parametrize(
    ("data", "name", "status"),
    [
        (b"x", "a.doc", 415),
        (b"x", "a.xlsx", 415),
        (b"", "a.txt", 400),
        (b"not a zip", "a.docx", 415),
        (b"not a pdf", "a.pdf", 415),
        (b"a" * (5 * 1024 * 1024 + 1), "a.txt", 413),
    ],
)
def test_rejects_bad_files(data, name, status):
    with pytest.raises(ExtractError) as e:
        extract_text(data, name)
    assert e.value.status == status and str(e.value)


def test_extract_endpoint(client):
    r = client.post("/api/extract", files={"file": ("采购合同.docx", make_docx(), DOCX_MIME)})
    assert r.status_code == 200
    d = r.json()
    assert d["filename"] == "采购合同.docx" and d["chars"] == len(d["text"]) and d["clauses"] == 3
    assert d["text"].startswith("工业品买卖合同") and d["warnings"] == []


def test_extract_endpoint_errors_in_chinese(client):
    r = client.post("/api/extract", files={"file": ("a.doc", b"x", "application/msword")})
    assert r.status_code == 415 and "另存为 .docx" in r.json()["detail"]
    r = client.post("/api/extract", files={"file": ("a.txt", "没有条款".encode(), "text/plain")})
    assert r.status_code == 200 and "条款标题" in r.json()["warnings"][0]


FIXTURES = Path(__file__).parent / "fixtures"


def test_fix_radicals_maps_kangxi_and_supplement():
    # 浏览器、Word 导出的中文 PDF 常见：外形相同的部首字符，不换回汉字就认不出"第一条"
    assert fix_radicals("第⼀条 ⼯业品 ⼈⺠币 ⻔窗") == "第一条 工业品 人民币 门窗"
    assert fix_radicals("第一条（价款）") == "第一条（价款）"  # 普通汉字和全角标点不动


def test_pdf_to_text():
    text = extract_text((FIXTURES / "upc_sample.pdf").read_bytes(), "规定.pdf")
    assert "第一条" in text and "⼀" not in text


def test_pdf_with_password_is_rejected():
    from pypdf import PdfReader, PdfWriter

    w = PdfWriter(clone_from=PdfReader(FIXTURES / "upc_sample.pdf"))
    w.encrypt("secret", algorithm="RC4-128")
    buf = io.BytesIO()
    w.write(buf)
    with pytest.raises(ExtractError, match="打开密码"):
        extract_text(buf.getvalue(), "加密.pdf")
