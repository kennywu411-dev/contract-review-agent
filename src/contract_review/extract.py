"""上传合同转纯文本：.docx 用 python-docx 按原顺序读段落和表格（单元格之间留两个空格），
.pdf 用 pypdf 读文字层，.txt 直接解码（UTF-8，失败再试 GB18030）。两个库本来就是依赖
（导出 Word 报告、读法规 PDF），不为上传另装转换工具。

清洗只做这几件事，目的是让条款切分（行首"第一条""第二条"）认得出来，不改正文的字句：
- 部首字符换回汉字：Word、浏览器导出的中文 PDF 常把"一""工""方"编码成外形相同的康熙部首
  （⼀ U+2F00），不换的话"第⼀条"认不出是条款开头
- 去掉 Markdown 标记（粘贴或 .txt 里可能带）：标题井号、加粗、转义反斜杠、表格竖线、图片和链接
- 行尾空白、多余空行
"""

from __future__ import annotations

import io
import re
import unicodedata

MAX_BYTES = 5 * 1024 * 1024
ALLOWED = {".docx", ".pdf", ".txt"}
# 文件头：docx 是 zip 包，PDF 以 %PDF 开头；后缀和内容对不上就拒绝
MAGIC = {".docx": b"PK\x03\x04", ".pdf": b"%PDF"}


class ExtractError(ValueError):
    """消息直接给用户看（中文）；status 是对应的 HTTP 状态码。"""

    def __init__(self, message: str, status: int = 422) -> None:
        super().__init__(message)
        self.status = status


_IMAGE = re.compile(r"!\[[^\]]*\]\([^)]*\)")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_HEADING = re.compile(r"^[ \t]{0,3}#{1,6}[ \t]+")
_EMPHASIS = re.compile(r"(\*\*|__)(.+?)\1")
_ESCAPE = re.compile(r"\\([\\`*_{}\[\]()#+\-.!|>~])")
_TABLE_RULE = re.compile(r"^\s*\|?\s*:?-{3,}:?\s*(\|\s*:?-{3,}:?\s*)*\|?\s*$")
_BLANKS = re.compile(r"\n(?:[ \t]*\n)+")  # 空行全部合并：段落一行一段，和示例合同的排版一致
_RADICALS = re.compile(r"[\u2e80-\u2fdf]")
# 部首补充区（U+2E80–2EFF）没有 Unicode 兼容分解，常见的简体字形手工对照；康熙部首区用 NFKC
_SUPPLEMENT = dict(
    zip(
        "⺁⺟⺠⻄⻅⻆⻉⻋⻑⻓⻔⻘⻚⻛⻜⻝⻢⻣⻤⻥⻦⻩⻬⻮⻰⻳",
        "厂母民西见角贝车長长门青页风飞食马骨鬼鱼鸟黄齐齿龙龟",
        strict=True,
    )
)


def fix_radicals(text: str) -> str:
    """把 PDF 文字层里的部首字符换回对应汉字；换不了的原样保留。"""

    def one(m: re.Match) -> str:
        c = m.group(0)
        return _SUPPLEMENT.get(c) or unicodedata.normalize("NFKC", c)

    return _RADICALS.sub(one, text)


def clean_markdown(md: str) -> str:
    lines = []
    md = fix_radicals(md).replace("\r\n", "\n").replace("\r", "\n").replace("\f", "\n")
    md = _IMAGE.sub("", md)
    for line in md.split("\n"):
        if _TABLE_RULE.match(line):
            continue  # 表格分隔行 |---|---|
        if line.strip().startswith("|"):  # 表格行：单元格之间留两个空格
            cells = [c.strip() for c in line.strip().strip("|").split("|")]
            line = "  ".join(c for c in cells if c)
        line = _HEADING.sub("", line)
        line = _LINK.sub(r"\1", line)
        line = _EMPHASIS.sub(r"\2", line)
        line = _ESCAPE.sub(r"\1", line)
        lines.append(line.rstrip())
    return _BLANKS.sub("\n", "\n".join(lines)).strip()


def _decode_txt(data: bytes) -> str:
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise ExtractError("文本文件编码无法识别，请另存为 UTF-8 编码后再上传")


def _docx_text(data: bytes) -> str:
    """按文档顺序读段落和表格；合并单元格在 python-docx 里会重复出现，按单元格对象去重。"""
    from docx import Document
    from docx.text.paragraph import Paragraph

    lines = []
    for block in Document(io.BytesIO(data)).iter_inner_content():
        if isinstance(block, Paragraph):
            lines.append(block.text)
            continue
        for row in block.rows:
            seen: set[int] = set()
            cells = []
            for cell in row.cells:
                if id(cell._tc) in seen:
                    continue
                seen.add(id(cell._tc))
                if t := cell.text.strip():
                    cells.append(t.replace("\n", " "))
            lines.append("  ".join(cells))
    return "\n".join(lines)


def _pdf_text(data: bytes) -> str:
    from pypdf import PdfReader

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted and not reader.decrypt(""):  # 只有打开密码为空的加密 PDF 能读
        raise ExtractError("PDF 有打开密码，请去掉密码后再上传")
    return "\n".join(page.extract_text() or "" for page in reader.pages)


def extract_text(data: bytes, filename: str) -> str:
    """返回清洗后的纯文本；出错抛 ExtractError（中文消息）。"""
    name = (filename or "").strip()
    suffix = name[name.rfind(".") :].lower() if "." in name else ""
    if suffix == ".doc":
        raise ExtractError("不支持旧版 Word（.doc），请在 Word 里另存为 .docx 后再上传", 415)
    if suffix not in ALLOWED:
        raise ExtractError("只支持 .docx、.pdf、.txt 格式的合同文件", 415)
    if not data:
        raise ExtractError("文件是空的", 400)
    if len(data) > MAX_BYTES:
        raise ExtractError(f"文件超过 {MAX_BYTES // 1024 // 1024}MB，请压缩或只上传合同正文", 413)
    magic = MAGIC.get(suffix)
    if magic and not data.startswith(magic):
        raise ExtractError(f"文件内容不是有效的 {suffix} 文件，请检查后重新上传", 415)
    if suffix == ".txt":
        text = _decode_txt(data)
    else:
        try:
            text = _docx_text(data) if suffix == ".docx" else _pdf_text(data)
        except ExtractError:
            raise
        except Exception as e:  # 损坏的文件
            msg = f"文件解析失败（{type(e).__name__}），请确认文件没有加密或损坏"
            raise ExtractError(msg) from e
    text = clean_markdown(text)
    if not text:
        hint = "可能是扫描件，请上传可以复制文字的 PDF 或 Word" if suffix == ".pdf" else ""
        raise ExtractError(f"没有从文件里提取到文字{('：' + hint) if hint else ''}")
    return text
