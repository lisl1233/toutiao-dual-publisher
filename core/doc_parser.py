import io
import re
from pathlib import Path
from typing import Tuple
import docx


def _decode_text_bytes(raw_bytes: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "utf-16"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def _extract_docx_text(raw_bytes: bytes) -> str:
    document = docx.Document(io.BytesIO(raw_bytes))
    blocks = []

    # Follow document body order for paragraphs and tables
    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    for child in document.element.body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, document)
            text = para.text.strip()
            if not text:
                continue
            style_name = (para.style.name or "").lower() if para.style else ""
            if "heading 1" in style_name or "标题 1" in style_name:
                blocks.append(f"# {text}")
            elif "heading 2" in style_name or "标题 2" in style_name:
                blocks.append(f"## {text}")
            elif "heading 3" in style_name or "标题 3" in style_name:
                blocks.append(f"### {text}")
            else:
                blocks.append(text)
        elif isinstance(child, CT_Tbl):
            table = Table(child, document)
            rows_md = []
            for r_idx, row in enumerate(table.rows):
                cells = [re.sub(r"\s+", " ", c.text.strip()) for c in row.cells]
                if any(cells):
                    rows_md.append("| " + " | ".join(cells) + " |")
                    if r_idx == 0:
                        rows_md.append("| " + " | ".join(["---"] * len(cells)) + " |")
            if rows_md:
                blocks.append("\n".join(rows_md))

    return "\n\n".join(blocks)


def parse_uploaded_document(filename: str, raw_bytes: bytes) -> Tuple[str, dict]:
    suffix = Path(filename).suffix.lower()
    if suffix == ".docx":
        content = _extract_docx_text(raw_bytes)
        doc_type = "Word 文档 (.docx)"
    elif suffix in (".md", ".markdown"):
        content = _decode_text_bytes(raw_bytes)
        doc_type = "Markdown 文档 (.md)"
    elif suffix in (".txt", ""):
        content = _decode_text_bytes(raw_bytes)
        doc_type = "纯文本文档 (.txt)"
    else:
        raise ValueError(f"暂不支持该文件后缀 ({suffix})，请拖入 .docx、.md 或 .txt 文件，或直接粘贴正文。")

    cleaned = clean_research_noise(content)
    stats = {
        "filename": filename,
        "doc_type": doc_type,
        "char_count": len(cleaned),
        "line_count": len([ln for ln in cleaned.splitlines() if ln.strip()]),
    }
    return cleaned, stats


def clean_research_noise(text: str) -> str:
    # Normalize line endings and collapse excessive blank lines
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n{4,}", "\n\n\n", text)
    return text.strip()
