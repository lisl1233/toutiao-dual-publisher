import io
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import docx
from PIL import Image

from core.table_renderer import render_table_to_image

BLIP_TAG = "{http://schemas.openxmlformats.org/drawingml/2006/main}blip"
R_EMBED_ATTR = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}embed"
IMAGEDATA_TAG = "{urn:schemas-microsoft-com:vml}imagedata"
R_ID_ATTR = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id"


def _decode_text_bytes(raw_bytes: bytes) -> str:
    for enc in ("utf-8-sig", "utf-8", "gb18030", "utf-16"):
        try:
            return raw_bytes.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def clean_toutiao_line(text: str) -> str:
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"\[\d+(?:,\s*\d+)*\]", "", text)
    text = re.sub(r"【\d+†[^】]*】", "", text)
    text = re.sub(r"\s{2,}", " ", text)
    return text.strip()


def clean_research_noise(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"\n{4,}", "\n\n\n", text)
    return text.strip()


def _save_image_blob_preserving_ratio(raw_bytes: bytes, dest_path: Path, max_side: int = 1600) -> bool:
    try:
        img = Image.open(io.BytesIO(raw_bytes))
        if img.width < 48 or img.height < 48:
            return False

        if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
            rgba = img.convert("RGBA")
            white_bg = Image.new("RGB", rgba.size, (255, 255, 255))
            white_bg.paste(rgba, mask=rgba.split()[3])
            rgb_img = white_bg
        else:
            rgb_img = img.convert("RGB")

        if max(rgb_img.width, rgb_img.height) > max_side:
            ratio = max_side / float(max(rgb_img.width, rgb_img.height))
            new_size = (max(1, int(rgb_img.width * ratio)), max(1, int(rgb_img.height * ratio)))
            rgb_img = rgb_img.resize(new_size, Image.Resampling.LANCZOS)

        dest_path.parent.mkdir(parents=True, exist_ok=True)
        rgb_img.save(dest_path, format="JPEG", quality=92)
        return True
    except Exception:
        return False


def _extract_rids_from_xml_element(xml_el: Any) -> List[str]:
    rids: List[str] = []
    for node in xml_el.iter():
        if node.tag == BLIP_TAG:
            rid = node.get(R_EMBED_ATTR)
            if rid:
                rids.append(rid)
        elif node.tag == IMAGEDATA_TAG:
            rid = node.get(R_ID_ATTR)
            if rid:
                rids.append(rid)
    return rids


def count_docx_images_and_tables(raw_bytes: bytes) -> Tuple[int, int]:
    try:
        document = docx.Document(io.BytesIO(raw_bytes))
        seen = set()
        img_count = 0
        for r_id in _extract_rids_from_xml_element(document.element.body):
            if r_id in seen:
                continue
            part = document.part.related_parts.get(r_id)
            if not part or not getattr(part, "blob", None):
                continue
            try:
                im = Image.open(io.BytesIO(part.blob))
                if im.width >= 48 and im.height >= 48:
                    img_count += 1
                    seen.add(r_id)
            except Exception:
                continue

        tbl_count = sum(1 for t in document.tables if len(t.rows) >= 2 and len(t.columns) >= 2)
        return img_count, tbl_count
    except Exception:
        return 0, 0


def _paragraph_with_bold_markdown(para: Any) -> str:
    if not para.runs:
        return para.text.strip()
    chunks: List[str] = []
    for run in para.runs:
        txt = run.text
        if not txt:
            continue
        if run.bold and txt.strip():
            chunks.append(f"**{txt.strip()}**")
        else:
            chunks.append(txt)
    joined = "".join(chunks).strip()
    joined = re.sub(r"\*\*\s*\*\*", "", joined)
    return joined


def _extract_docx_table_matrix(table: Any) -> Tuple[List[str], List[List[str]]]:
    headers: List[str] = []
    rows: List[List[str]] = []
    for r_idx, row in enumerate(table.rows):
        cells = [re.sub(r"\s+", " ", c.text.strip()) for c in row.cells]
        if not any(cells):
            continue
        if not headers:
            headers = cells
        else:
            rows.append(cells)
    return headers, rows


def _table_matrix_to_lines(headers: List[str], rows: List[List[str]]) -> List[str]:
    lines: List[str] = []
    for cells in rows:
        if headers and len(headers) == len(cells):
            pairs = [f"{headers[i]}：{cells[i]}" for i in range(len(cells)) if cells[i]]
            if pairs:
                lines.append("• " + " ｜ ".join(pairs))
        else:
            lines.append("• " + " ｜ ".join(c for c in cells if c))
    return lines


def _extract_docx_text(raw_bytes: bytes) -> str:
    document = docx.Document(io.BytesIO(raw_bytes))
    blocks: List[str] = []

    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    img_counter = 0
    for child in document.element.body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, document)
            rids = _extract_rids_from_xml_element(child)
            text = _paragraph_with_bold_markdown(para)
            style_name = (para.style.name or "").lower() if para.style else ""

            if text:
                plain = re.sub(r"\*\*", "", text).strip()
                if "title" in style_name or "标题" == style_name.strip():
                    blocks.append(f"# {plain}")
                elif "heading 1" in style_name or "标题 1" in style_name:
                    blocks.append(f"# {plain}")
                elif "heading 2" in style_name or "标题 2" in style_name:
                    blocks.append(f"## {plain}")
                elif "heading 3" in style_name or "标题 3" in style_name:
                    blocks.append(f"### {plain}")
                else:
                    blocks.append(text)

            for r_id in rids:
                part = document.part.related_parts.get(r_id)
                if part and getattr(part, "blob", None):
                    try:
                        im = Image.open(io.BytesIO(part.blob))
                        if im.width >= 48 and im.height >= 48:
                            img_counter += 1
                            blocks.append(f"[文档内嵌图片 {img_counter}]")
                    except Exception:
                        pass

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


def _count_markdown_tables(text: str) -> int:
    count = 0
    in_tbl = False
    tbl_rows = 0
    for ln in text.splitlines():
        s = ln.strip()
        if s.startswith("|") and s.endswith("|") and s.count("|") >= 3:
            in_tbl = True
            tbl_rows += 1
        else:
            if in_tbl and tbl_rows >= 2:
                count += 1
            in_tbl = False
            tbl_rows = 0
    if in_tbl and tbl_rows >= 2:
        count += 1
    return count


def parse_uploaded_document(filename: str, raw_bytes: bytes) -> Tuple[str, dict]:
    suffix = Path(filename).suffix.lower()
    embedded_images = 0
    table_count = 0
    if suffix == ".docx":
        content = _extract_docx_text(raw_bytes)
        embedded_images, table_count = count_docx_images_and_tables(raw_bytes)
        doc_type = "Word 文档 (.docx)"
    elif suffix in (".md", ".markdown"):
        content = _decode_text_bytes(raw_bytes)
        table_count = _count_markdown_tables(content)
        doc_type = "Markdown 文档 (.md)"
    elif suffix in (".txt", ""):
        content = _decode_text_bytes(raw_bytes)
        table_count = _count_markdown_tables(content)
        doc_type = "纯文本文档 (.txt)"
    else:
        raise ValueError(f"暂不支持该文件后缀 ({suffix})，请拖入 .html、.mhtml、.docx、.md 或 .txt 文件。")

    cleaned = clean_research_noise(content)
    stats = {
        "filename": filename,
        "doc_type": doc_type,
        "char_count": len(cleaned),
        "line_count": len([ln for ln in cleaned.splitlines() if ln.strip()]),
        "embedded_images": embedded_images,
        "table_count": table_count,
    }
    return cleaned, stats


def parse_docx_direct_to_article(
    raw_bytes: bytes,
    job_id: str,
    images_dir: Path,
    fallback_title: str = "",
    render_tables_as_images: bool = True,
    watermark_text: str = "",
) -> Dict[str, Any]:
    from core.image_provider import _normalize_to_16x9_jpeg

    document = docx.Document(io.BytesIO(raw_bytes))
    images_dir.mkdir(parents=True, exist_ok=True)

    from docx.oxml.table import CT_Tbl
    from docx.oxml.text.paragraph import CT_P
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    article_title = ""
    backup_titles: List[str] = []
    sections: List[Dict[str, Any]] = []
    current_sec: Dict[str, Any] = {
        "heading": "",
        "paragraphs": [],
        "need_image": False,
        "is_table_image": False,
        "image_prompt_en": "",
        "image_caption_zh": "",
        "image_url": "",
        "image_local_path": "",
    }
    extracted_raw_first_blob: Optional[bytes] = None
    extracted_count = 0
    rendered_table_count = 0

    def flush_current_if_nonempty() -> None:
        nonlocal current_sec
        if current_sec["heading"] or current_sec["paragraphs"] or current_sec["need_image"]:
            sections.append(current_sec)
            current_sec = {
                "heading": "",
                "paragraphs": [],
                "need_image": False,
                "is_table_image": False,
                "image_prompt_en": "",
                "image_caption_zh": "",
                "image_url": "",
                "image_local_path": "",
            }

    skip_reference_section = False

    for child in document.element.body.iterchildren():
        if isinstance(child, CT_P):
            para = Paragraph(child, document)
            style_name = (para.style.name or "").lower() if para.style else ""
            raw_txt = _paragraph_with_bold_markdown(para)
            plain_txt = clean_toutiao_line(re.sub(r"\*\*", "", raw_txt))
            formatted_txt = clean_toutiao_line(raw_txt)

            is_title_style = "title" in style_name or style_name.strip() == "标题"
            is_h1 = "heading 1" in style_name or "标题 1" in style_name
            is_h2 = "heading 2" in style_name or "标题 2" in style_name or "heading 3" in style_name or "标题 3" in style_name

            if plain_txt:
                if (is_h1 or is_h2) and re.match(r"^(references|sources|bibliography|参考资料|参考文献|引用来源)$", plain_txt, re.I):
                    skip_reference_section = True
                    continue

                if not article_title and (is_title_style or is_h1 or len(plain_txt) <= 45):
                    full_title = plain_txt.lstrip("# ").strip()
                    article_title = full_title[:30]
                    if len(full_title) > 30:
                        backup_titles.append(full_title[-28:])
                    continue

                if is_h1 or is_h2 or formatted_txt.startswith("## ") or formatted_txt.startswith("# "):
                    skip_reference_section = False
                    flush_current_if_nonempty()
                    current_sec["heading"] = plain_txt.lstrip("# ").strip()
                elif not skip_reference_section:
                    current_sec["paragraphs"].append(formatted_txt)

            if not skip_reference_section:
                rids = _extract_rids_from_xml_element(child)
                for r_id in rids:
                    part = document.part.related_parts.get(r_id)
                    if not part or not getattr(part, "blob", None):
                        continue
                    if current_sec["need_image"]:
                        flush_current_if_nonempty()

                    sec_idx_preview = len(sections)
                    std_path = images_dir / f"section_{sec_idx_preview}.jpg"
                    if _save_image_blob_preserving_ratio(part.blob, std_path):
                        if extracted_raw_first_blob is None:
                            extracted_raw_first_blob = part.blob
                        extracted_count += 1
                        current_sec["need_image"] = True
                        current_sec["is_table_image"] = False
                        current_sec["image_local_path"] = str(std_path.resolve())
                        current_sec["image_url"] = f"/api/jobs/{job_id}/images/section_{sec_idx_preview}.jpg?v=1"
                        current_sec["image_caption_zh"] = current_sec["heading"] or f"文档原图 {extracted_count}"
                        current_sec["image_prompt_en"] = "Clean editorial illustration matching section topic, 16:9, text-free"
                        flush_current_if_nonempty()

        elif isinstance(child, CT_Tbl) and not skip_reference_section:
            table = Table(child, document)
            headers, rows = _extract_docx_table_matrix(table)
            if render_tables_as_images and len(headers) >= 2 and len(rows) >= 1:
                if current_sec["need_image"]:
                    flush_current_if_nonempty()
                sec_idx_preview = len(sections)
                std_path = images_dir / f"section_{sec_idx_preview}.jpg"
                cap = current_sec["heading"] or f"核心数据对比表 {rendered_table_count + 1}"
                if render_table_to_image(headers, rows, std_path, caption=cap, watermark_text=watermark_text):
                    rendered_table_count += 1
                    current_sec["need_image"] = True
                    current_sec["is_table_image"] = True
                    current_sec["image_local_path"] = str(std_path.resolve())
                    current_sec["image_url"] = f"/api/jobs/{job_id}/images/section_{sec_idx_preview}.jpg?v=1"
                    current_sec["image_caption_zh"] = f"数据表格渲染图 {rendered_table_count}"
                    current_sec["image_prompt_en"] = "Data comparison infographic card"
                    flush_current_if_nonempty()
                    continue

            for row_line in _table_matrix_to_lines(headers, rows):
                cleaned_row = clean_toutiao_line(row_line)
                if cleaned_row:
                    current_sec["paragraphs"].append(cleaned_row)

    flush_current_if_nonempty()

    if not article_title:
        article_title = (fallback_title or "深度调研报告精选解读")[:30]

    for idx, s in enumerate(sections):
        s["index"] = idx

    cover_url = ""
    cover_local = ""
    if extracted_raw_first_blob is not None:
        cover_path = images_dir / "cover.jpg"
        try:
            im = Image.open(io.BytesIO(extracted_raw_first_blob))
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                rgba = im.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[3])
                buf = io.BytesIO()
                bg.save(buf, format="JPEG", quality=92)
                _normalize_to_16x9_jpeg(buf.getvalue(), cover_path)
            else:
                _normalize_to_16x9_jpeg(extracted_raw_first_blob, cover_path)
            cover_local = str(cover_path.resolve())
            cover_url = f"/api/jobs/{job_id}/images/cover.jpg?v=1"
        except Exception:
            pass

    total_chars = sum(len(s["heading"]) + sum(len(p) for p in s["paragraphs"]) for s in sections)
    return {
        "title": article_title,
        "backup_titles": backup_titles[:2],
        "summary": sections[0]["paragraphs"][0][:80] if (sections and sections[0]["paragraphs"]) else article_title,
        "tags": [],
        "cover_prompt_en": "Clean editorial widescreen cover illustration, 16:9, no text, no watermark",
        "cover_caption_zh": "文档原图封面" if cover_url else "封面主图",
        "cover_image_url": cover_url,
        "cover_local_path": cover_local,
        "sections": sections,
        "word_count": total_chars,
        "extracted_doc_images": extracted_count,
        "rendered_table_images": rendered_table_count,
    }


def parse_text_direct_to_article(
    raw_text: str,
    job_id: str = "",
    images_dir: Optional[Path] = None,
    render_tables_as_images: bool = True,
    watermark_text: str = "",
) -> Dict[str, Any]:
    lines = [ln.strip() for ln in clean_research_noise(raw_text).splitlines()]
    article_title = ""
    backup_titles: List[str] = []
    sections: List[Dict[str, Any]] = []
    current_sec: Dict[str, Any] = {
        "heading": "",
        "paragraphs": [],
        "need_image": False,
        "is_table_image": False,
        "image_prompt_en": "Clean editorial photography, modern insight, 16:9, text-free, no watermark",
        "image_caption_zh": "",
        "image_url": "",
        "image_local_path": "",
    }

    skip_refs = False
    rendered_table_count = 0
    md_table_buffer: List[List[str]] = []

    def flush_sec() -> None:
        nonlocal current_sec
        if current_sec["heading"] or current_sec["paragraphs"] or current_sec["need_image"]:
            sections.append(current_sec)
            current_sec = {
                "heading": "",
                "paragraphs": [],
                "need_image": False,
                "is_table_image": False,
                "image_prompt_en": "Clean editorial photography, modern insight, 16:9, text-free, no watermark",
                "image_caption_zh": "",
                "image_url": "",
                "image_local_path": "",
            }

    def flush_md_table() -> None:
        nonlocal md_table_buffer, rendered_table_count
        if not md_table_buffer:
            return
        headers = md_table_buffer[0]
        rows = md_table_buffer[1:]
        md_table_buffer = []
        if not rows:
            return

        if render_tables_as_images and images_dir is not None and job_id and len(headers) >= 2:
            if current_sec["need_image"]:
                flush_sec()
            sec_idx_preview = len(sections)
            images_dir.mkdir(parents=True, exist_ok=True)
            std_path = images_dir / f"section_{sec_idx_preview}.jpg"
            cap = current_sec["heading"] or f"核心数据对比表 {rendered_table_count + 1}"
            if render_table_to_image(headers, rows, std_path, caption=cap, watermark_text=watermark_text):
                rendered_table_count += 1
                current_sec["need_image"] = True
                current_sec["is_table_image"] = True
                current_sec["image_local_path"] = str(std_path.resolve())
                current_sec["image_url"] = f"/api/jobs/{job_id}/images/section_{sec_idx_preview}.jpg?v=1"
                current_sec["image_caption_zh"] = f"数据表格渲染图 {rendered_table_count}"
                flush_sec()
                return

        for row_line in _table_matrix_to_lines(headers, rows):
            cleaned_r = clean_toutiao_line(row_line)
            if cleaned_r and not skip_refs:
                current_sec["paragraphs"].append(cleaned_r)

    for ln in lines:
        if not ln:
            flush_md_table()
            continue
        if re.match(r"^\[(文档内嵌图片|网页内嵌图片|网页远程配图)\s*\d+\]$", ln):
            continue

        if ln.startswith("|") and ln.endswith("|"):
            cells = [c.strip() for c in ln.strip("|").split("|")]
            if all(re.match(r"^[-:]+$", c) for c in cells if c):
                continue
            if not skip_refs:
                md_table_buffer.append(cells)
            continue
        else:
            flush_md_table()

        heading_match = re.match(r"^(#{1,4})\s+(.+)$", ln)
        if heading_match:
            level = len(heading_match.group(1))
            h_txt = clean_toutiao_line(re.sub(r"\*\*", "", heading_match.group(2)))
            if re.match(r"^(references|sources|bibliography|参考资料|参考文献|引用来源)$", h_txt, re.I):
                skip_refs = True
                continue
            skip_refs = False
            if level == 1 and not article_title:
                article_title = h_txt[:30]
                if len(h_txt) > 30:
                    backup_titles.append(h_txt[-28:])
                continue
            flush_sec()
            current_sec["heading"] = h_txt
            current_sec["image_caption_zh"] = h_txt
            continue

        if skip_refs:
            continue

        cleaned_para = clean_toutiao_line(ln)
        if not cleaned_para:
            continue

        if not article_title and not sections and not current_sec["paragraphs"] and len(cleaned_para) <= 45:
            plain_first = re.sub(r"\*\*", "", cleaned_para)
            article_title = plain_first[:30]
            continue

        current_sec["paragraphs"].append(cleaned_para)

    flush_md_table()
    flush_sec()

    if not sections and raw_text.strip():
        sections.append(
            {
                "heading": "",
                "paragraphs": [clean_toutiao_line(p) for p in raw_text.splitlines() if clean_toutiao_line(p)],
                "need_image": False,
                "is_table_image": False,
                "image_prompt_en": "Clean editorial photography, 16:9, text-free",
                "image_caption_zh": "正文配图",
                "image_url": "",
                "image_local_path": "",
            }
        )

    if not article_title:
        first_line = sections[0]["paragraphs"][0] if (sections and sections[0]["paragraphs"]) else "深度调研报告精选"
        article_title = re.sub(r"\*\*", "", first_line)[:28]

    for idx, s in enumerate(sections):
        s["index"] = idx

    total_chars = sum(len(s["heading"]) + sum(len(p) for p in s["paragraphs"]) for s in sections)
    return {
        "title": article_title,
        "backup_titles": backup_titles[:2],
        "summary": sections[0]["paragraphs"][0][:80] if (sections and sections[0]["paragraphs"]) else article_title,
        "tags": [],
        "cover_prompt_en": "Clean editorial widescreen cover photography, 16:9, text-free, no watermark",
        "cover_caption_zh": article_title,
        "cover_image_url": "",
        "cover_local_path": "",
        "sections": sections,
        "word_count": total_chars,
        "extracted_doc_images": 0,
        "rendered_table_images": rendered_table_count,
    }
