import base64
import email
import io
import re
import urllib.parse
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
import httpx
from lxml import html as lxml_html
from PIL import Image

from core.table_renderer import render_table_to_image
from core.doc_parser import (
    _save_image_blob_preserving_ratio,
    clean_toutiao_line,
)

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)

UI_NOISE_PATTERNS = [
    r"^Gemini\s*可能会显示不准确的信息.*$",
    r"^Gemini\s*may display inaccurate info.*$",
    r"^打开新对话$",
    r"^近期对话$",
    r"^显示思路$",
    r"^隐藏思路$",
    r"^导出到\s*Google\s*文档$",
    r"^双击即可编辑$",
]

AVATAR_OR_ICON_HINTS = (
    "avatar",
    "favicon",
    "profile-pic",
    "user-icon",
    "brand-logo",
    "googleusercontent.com/a/",
    "gstatic.com/lamda/",
    "gstatic.com/images/branding/",
)

STRIP_TAGS = {
    "script",
    "style",
    "noscript",
    "template",
    "iframe",
    "nav",
    "aside",
    "footer",
    "button",
    "svg",
    "canvas",
    "form",
    "input",
    "textarea",
    "select",
    "user-query",
    "user-query-content",
    "model-thoughts",
    "sources-carousel",
    "source-footnote",
    "bard-sidenav",
    "side-navigation",
}


def _decode_html_bytes(raw_bytes: bytes) -> str:
    head_ascii = raw_bytes[:2048].decode("ascii", errors="ignore")
    m = re.search(r"charset=[\"']?([a-zA-Z0-9_\-]+)", head_ascii, re.I)
    encodings = []
    if m:
        encodings.append(m.group(1))
    encodings.extend(["utf-8-sig", "utf-8", "gb18030", "latin-1"])
    for enc in encodings:
        try:
            return raw_bytes.decode(enc)
        except Exception:
            continue
    return raw_bytes.decode("utf-8", errors="replace")


def unpack_mhtml_bytes(raw_bytes: bytes) -> Tuple[str, Dict[str, bytes]]:
    """解析 Chrome/Edge 另存为的 .mhtml / .mht 单文件网页，提取主 HTML 与内嵌图片字典。"""
    msg = email.message_from_bytes(raw_bytes)
    html_candidates: List[str] = []
    asset_map: Dict[str, bytes] = {}

    for part in msg.walk():
        ctype = (part.get_content_type() or "").lower()
        loc = (part.get("Content-Location") or "").strip()
        cid = (part.get("Content-ID") or "").strip().strip("<>")

        payload = part.get_payload(decode=True)
        if not payload:
            continue

        if ctype == "text/html":
            charset = part.get_content_charset() or "utf-8"
            try:
                html_str = payload.decode(charset, errors="replace")
            except Exception:
                html_str = _decode_html_bytes(payload)
            html_candidates.append(html_str)
        elif ctype.startswith("image/") or any(
            loc.lower().endswith(ext) for ext in (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")
        ):
            if loc:
                asset_map[loc] = payload
                unquoted_loc = urllib.parse.unquote(loc)
                asset_map[unquoted_loc] = payload
                base_name = Path(urllib.parse.urlparse(unquoted_loc).path).name
                if base_name:
                    asset_map[base_name] = payload
            if cid:
                asset_map[f"cid:{cid}"] = payload
                asset_map[cid] = payload

    main_html = max(html_candidates, key=len) if html_candidates else _decode_html_bytes(raw_bytes)
    return main_html, asset_map


def _is_ui_noise_line(text: str) -> bool:
    t = text.strip()
    if not t:
        return True
    for pat in UI_NOISE_PATTERNS:
        if re.match(pat, t, re.I):
            return True
    return False


def _clean_dom_tree(root: Any) -> None:
    to_remove = []
    for el in list(root.iter()):
        if not isinstance(el.tag, str):
            to_remove.append(el)
            continue
        tag_low = el.tag.lower()
        if tag_low in STRIP_TAGS:
            to_remove.append(el)
            continue
        role = (el.get("role") or "").lower()
        aria_hidden = (el.get("aria-hidden") or "").lower()
        cls_str = (el.get("class") or "").lower()
        id_str = (el.get("id") or "").lower()

        if aria_hidden == "true" or role in ("navigation", "banner", "search", "menubar", "toolbar"):
            to_remove.append(el)
            continue

        noise_tokens = (
            "thought-",
            "model-thought",
            "user-query",
            "sidenav",
            "sidebar",
            "input-area",
            "bottom-container",
            "hallucination-disclaimer",
            "sources-carousel",
            "citation-",
            "response-footer",
            "action-buttons",
        )
        if any(tok in cls_str or tok in id_str for tok in noise_tokens):
            to_remove.append(el)

    for el in to_remove:
        parent = el.getparent()
        if parent is not None:
            parent.remove(el)


def _pick_richest_element(elements: List[Any], min_chars: int = 60) -> Optional[Any]:
    best_el = None
    best_len = 0
    for el in elements:
        txt = re.sub(r"\s+", " ", (el.text_content() or "")).strip()
        if len(txt) >= min_chars and len(txt) >= best_len:
            best_len = len(txt)
            best_el = el
    return best_el


def _select_main_report_container(doc: Any) -> Any:
    """智能定位 Gemini Deep Research 报告主体面板或网页正文区域，剔除聊天侧栏干扰。"""
    immersive_xpaths = [
        "//immersive-panel",
        "//deep-research-panel",
        "//*[contains(@class, 'immersive-panel')]",
        "//*[contains(@class, 'deep-research')]",
        "//*[contains(@class, 'canvas-container')]",
    ]
    for xp in immersive_xpaths:
        matches = doc.xpath(xp)
        best = _pick_richest_element(matches, min_chars=60)
        if best is not None:
            return best

    gemini_xpaths = [
        "//message-content",
        "//*[contains(@class, 'model-response-text')]",
        "//model-response",
        "//*[contains(@class, 'markdown')]",
    ]
    all_msg_nodes = []
    for xp in gemini_xpaths:
        all_msg_nodes.extend(doc.xpath(xp))
    best_msg = _pick_richest_element(all_msg_nodes, min_chars=60)
    if best_msg is not None:
        return best_msg

    semantic_nodes = doc.xpath("//article | //main | //*[@role='main']")
    best_sem = _pick_richest_element(semantic_nodes, min_chars=60)
    if best_sem is not None:
        return best_sem

    body_nodes = doc.xpath("//body")
    return body_nodes[0] if body_nodes else doc


def _has_icon_hint(img_el: Any) -> bool:
    src_raw = (img_el.get("src") or img_el.get("data-src") or "").strip().lower()
    # Avoid scanning massive base64 payloads for substring matches
    src_head = "" if src_raw.startswith("data:") else src_raw
    cls = (img_el.get("class") or "").lower()
    alt = (img_el.get("alt") or "").lower()
    combined = f"{src_head} {cls} {alt}"
    return any(h in combined for h in AVATAR_OR_ICON_HINTS)


def _is_valid_content_image(img_el: Any, raw_bytes: bytes) -> bool:
    if _has_icon_hint(img_el):
        return False
    try:
        im = Image.open(io.BytesIO(raw_bytes))
        if im.width < 120 or im.height < 80:
            return False
        aspect = im.width / float(max(1, im.height))
        if aspect > 8.0 or aspect < 0.12:
            return False
        return True
    except Exception:
        return False


def _find_local_companion_file(
    src_raw: str,
    html_filename: str,
    companion_dir: Optional[Path],
) -> Optional[bytes]:
    unquoted = urllib.parse.unquote(src_raw).strip()
    if unquoted.startswith("file:///"):
        local_p = Path(unquoted.replace("file:///", ""))
        if local_p.exists() and local_p.is_file():
            return local_p.read_bytes()

    rel_clean = unquoted.lstrip("./\\")
    base_name = Path(rel_clean).name
    if not base_name:
        return None

    if companion_dir and companion_dir.exists():
        direct_cand = companion_dir / rel_clean
        if direct_cand.exists() and direct_cand.is_file():
            return direct_cand.read_bytes()
        for match in companion_dir.rglob(base_name):
            if match.is_file():
                return match.read_bytes()

    html_stem = Path(html_filename).stem
    home = Path.home()
    proj_parent = Path(__file__).resolve().parent.parent.parent
    search_roots = [
        proj_parent,
        home / "Downloads",
        home / "Desktop",
        home / "Documents",
    ]
    possible_folder_names = [
        f"{html_stem}_files",
        f"{html_stem}.files",
        f"{html_stem}_文件",
    ]

    for root in search_roots:
        if not root.exists():
            continue
        cand_rel = root / rel_clean
        if cand_rel.exists() and cand_rel.is_file():
            return cand_rel.read_bytes()
        for folder_name in possible_folder_names:
            cand_in_files = root / folder_name / base_name
            if cand_in_files.exists() and cand_in_files.is_file():
                return cand_in_files.read_bytes()

    return None


def _resolve_img_bytes_sync_or_local(
    img_el: Any,
    asset_map: Dict[str, bytes],
    html_filename: str,
    companion_dir: Optional[Path],
) -> Tuple[Optional[bytes], Optional[str]]:
    src = (img_el.get("src") or img_el.get("data-src") or "").strip()
    if not src:
        return None, None

    if src.startswith("data:image/"):
        m = re.match(r"^data:image/[^;]+;base64,(.+)$", src, re.I | re.S)
        if m:
            try:
                return base64.b64decode(m.group(1)), None
            except Exception:
                return None, None
        return None, None

    if src in asset_map:
        return asset_map[src], None
    unquoted = urllib.parse.unquote(src)
    if unquoted in asset_map:
        return asset_map[unquoted], None
    bname = Path(urllib.parse.urlparse(unquoted).path).name
    if bname and bname in asset_map:
        return asset_map[bname], None

    if src.startswith("http://") or src.startswith("https://"):
        local_hit = _find_local_companion_file(bname, html_filename, companion_dir) if bname else None
        if local_hit:
            return local_hit, None
        return None, src

    local_bytes = _find_local_companion_file(src, html_filename, companion_dir)
    return local_bytes, None


async def _download_remote_image(url: str, settings: Dict[str, Any]) -> Optional[bytes]:
    kwargs: Dict[str, Any] = {
        "timeout": httpx.Timeout(20.0, connect=8.0),
        "follow_redirects": True,
        "headers": {"User-Agent": USER_AGENT},
    }
    proxy_url = (settings.get("proxy_url") or "").strip()
    if proxy_url:
        kwargs["proxy"] = proxy_url
    try:
        async with httpx.AsyncClient(**kwargs) as client:
            resp = await client.get(url)
            if resp.status_code == 200 and len(resp.content) > 2500:
                return resp.content
    except Exception:
        if proxy_url:
            try:
                kwargs.pop("proxy", None)
                async with httpx.AsyncClient(**kwargs) as client:
                    resp = await client.get(url)
                    if resp.status_code == 200 and len(resp.content) > 2500:
                        return resp.content
            except Exception:
                pass
    return None


def _inline_text_with_bold(el: Any) -> str:
    parts: List[str] = []

    def walk_inline(node: Any, in_bold: bool = False) -> None:
        tag = node.tag.lower() if isinstance(node.tag, str) else ""
        if tag in ("sup", "script", "style", "button", "svg"):
            return
        now_bold = in_bold or (tag in ("strong", "b"))
        if node.text:
            t = node.text
            if now_bold and t.strip():
                parts.append(f"**{t.strip()}**")
            else:
                parts.append(t)
        for child in node:
            walk_inline(child, now_bold)
            if child.tail:
                if in_bold and child.tail.strip():
                    parts.append(f"**{child.tail.strip()}**")
                else:
                    parts.append(child.tail)

    walk_inline(el, False)
    joined = re.sub(r"\s+", " ", "".join(parts)).strip()
    joined = re.sub(r"\*\*\s*\*\*", "", joined)
    return clean_toutiao_line(joined)


def _extract_html_table_matrix(table_el: Any) -> Tuple[List[str], List[List[str]]]:
    headers: List[str] = []
    rows: List[List[str]] = []
    for tr in table_el.xpath(".//tr"):
        cells = [
            re.sub(r"\s+", " ", (c.text_content() or "").strip())
            for c in tr.xpath("./th | ./td")
        ]
        if not any(cells):
            continue
        if not headers:
            headers = cells
        else:
            rows.append(cells)
    return headers, rows


def _html_table_to_lines(table_el: Any) -> List[str]:
    headers: List[str] = []
    out: List[str] = []
    rows = table_el.xpath(".//tr")
    for r_idx, tr in enumerate(rows):
        cells = [
            re.sub(r"\s+", " ", (c.text_content() or "").strip())
            for c in tr.xpath("./th | ./td")
        ]
        if not any(cells):
            continue
        if r_idx == 0:
            headers = cells
        else:
            if headers and len(headers) == len(cells):
                row_txt = "• " + " ｜ ".join(f"{headers[i]}：{cells[i]}" for i in range(len(cells)) if cells[i])
            else:
                row_txt = "• " + " ｜ ".join(c for c in cells if c)
            cleaned = clean_toutiao_line(row_txt)
            if cleaned:
                out.append(cleaned)
    return out


def preview_html_document(
    filename: str,
    raw_bytes: bytes,
    companion_dir: Optional[Path] = None,
) -> Tuple[str, Dict[str, Any]]:
    suffix = Path(filename).suffix.lower()
    if suffix in (".mhtml", ".mht"):
        html_str, asset_map = unpack_mhtml_bytes(raw_bytes)
        doc_type = "单文件网页 (.mhtml)"
    else:
        html_str = _decode_html_bytes(raw_bytes)
        asset_map = {}
        doc_type = "HTML 网页文档 (.html)"

    doc = lxml_html.fromstring(html_str)
    page_title_nodes = doc.xpath("//title")
    raw_page_title = (page_title_nodes[0].text_content() or "").strip() if page_title_nodes else ""

    _clean_dom_tree(doc)
    container = _select_main_report_container(doc)

    blocks: List[str] = []
    img_resolved_count = 0
    table_count = 0
    remote_img_urls: List[str] = []
    missing_local_imgs = 0
    skip_refs = False

    BLOCK_TAGS = {"h1", "h2", "h3", "h4", "p", "li", "blockquote", "table", "img"}

    for el in container.iter():
        if not isinstance(el.tag, str):
            continue
        tag = el.tag.lower()
        if tag not in BLOCK_TAGS:
            continue
        if tag != "img":
            anc = el.getparent()
            nested_block = False
            while anc is not None and anc is not container:
                if isinstance(anc.tag, str) and anc.tag.lower() in ("p", "li", "table", "blockquote", "h1", "h2", "h3", "h4"):
                    nested_block = True
                    break
                anc = anc.getparent()
            if nested_block:
                continue

        if tag in ("h1", "h2", "h3", "h4"):
            htxt = clean_toutiao_line(re.sub(r"\s+", " ", (el.text_content() or "")))
            if not htxt or _is_ui_noise_line(htxt):
                continue
            if re.match(r"^(references|sources|bibliography|参考资料|参考文献|引用来源)$", htxt, re.I):
                skip_refs = True
                continue
            skip_refs = False
            prefix = "#" if tag == "h1" else ("##" if tag == "h2" else "###")
            blocks.append(f"{prefix} {htxt}")
        elif tag in ("p", "li", "blockquote") and not skip_refs:
            ptxt = _inline_text_with_bold(el)
            if ptxt and not _is_ui_noise_line(ptxt):
                blocks.append(f"• {ptxt}" if tag == "li" and not ptxt.startswith("•") else ptxt)
        elif tag == "table" and not skip_refs:
            th, trs = _extract_html_table_matrix(el)
            if len(th) >= 2 and len(trs) >= 1:
                table_count += 1
            t_lines = _html_table_to_lines(el)
            if t_lines:
                blocks.append("\n".join(t_lines))
        elif tag == "img" and not skip_refs:
            if _has_icon_hint(el):
                continue
            blob, remote_url = _resolve_img_bytes_sync_or_local(el, asset_map, filename, companion_dir)
            if blob is not None:
                if _is_valid_content_image(el, blob):
                    img_resolved_count += 1
                    blocks.append(f"[网页内嵌图片 {img_resolved_count}]")
            elif remote_url:
                remote_img_urls.append(remote_url)
                blocks.append(f"[网页远程配图 {len(remote_img_urls)}]")
            else:
                missing_local_imgs += 1

    if not blocks and raw_page_title:
        blocks.append(f"# {raw_page_title}")

    preview_text = "\n\n".join(blocks).strip()
    total_detected_imgs = img_resolved_count + len(remote_img_urls)
    stats = {
        "filename": filename,
        "doc_type": doc_type,
        "char_count": len(preview_text),
        "line_count": len([ln for ln in preview_text.splitlines() if ln.strip()]),
        "embedded_images": total_detected_imgs,
        "table_count": table_count,
        "missing_companion_images": missing_local_imgs,
    }
    return preview_text, stats


async def parse_html_direct_to_article(
    filename: str,
    raw_bytes: bytes,
    job_id: str,
    images_dir: Path,
    settings: Dict[str, Any],
    companion_dir: Optional[Path] = None,
    render_tables_as_images: bool = True,
    watermark_text: str = "",
) -> Dict[str, Any]:
    from core.image_provider import _normalize_to_16x9_jpeg

    images_dir.mkdir(parents=True, exist_ok=True)
    suffix = Path(filename).suffix.lower()
    if suffix in (".mhtml", ".mht"):
        html_str, asset_map = unpack_mhtml_bytes(raw_bytes)
    else:
        html_str = _decode_html_bytes(raw_bytes)
        asset_map = {}

    doc = lxml_html.fromstring(html_str)
    title_nodes = doc.xpath("//title")
    html_doc_title = clean_toutiao_line(title_nodes[0].text_content()) if title_nodes else ""
    if html_doc_title.lower() in ("gemini", "google gemini", "new chat"):
        html_doc_title = ""

    _clean_dom_tree(doc)
    container = _select_main_report_container(doc)

    article_title = ""
    backup_titles: List[str] = []
    sections: List[Dict[str, Any]] = []
    current_sec: Dict[str, Any] = {
        "heading": "",
        "paragraphs": [],
        "need_image": False,
        "image_prompt_en": "Clean editorial illustration matching section topic, 16:9, text-free",
        "image_caption_zh": "",
        "image_url": "",
        "image_local_path": "",
    }

    first_valid_blob: Optional[bytes] = None
    extracted_count = 0
    rendered_table_count = 0
    skip_refs = False
    BLOCK_TAGS = {"h1", "h2", "h3", "h4", "p", "li", "blockquote", "table", "img"}

    def flush_section() -> None:
        nonlocal current_sec
        if current_sec["heading"] or current_sec["paragraphs"] or current_sec["need_image"]:
            sections.append(current_sec)
            current_sec = {
                "heading": "",
                "paragraphs": [],
                "need_image": False,
                "image_prompt_en": "Clean editorial illustration matching section topic, 16:9, text-free",
                "image_caption_zh": "",
                "image_url": "",
                "image_local_path": "",
            }

    for el in container.iter():
        if not isinstance(el.tag, str):
            continue
        tag = el.tag.lower()
        if tag not in BLOCK_TAGS:
            continue

        if tag != "img":
            anc = el.getparent()
            nested_block = False
            while anc is not None and anc is not container:
                if isinstance(anc.tag, str) and anc.tag.lower() in ("p", "li", "table", "blockquote", "h1", "h2", "h3", "h4"):
                    nested_block = True
                    break
                anc = anc.getparent()
            if nested_block:
                continue

        if tag in ("h1", "h2", "h3", "h4"):
            htxt = clean_toutiao_line(re.sub(r"\s+", " ", (el.text_content() or "")))
            if not htxt or _is_ui_noise_line(htxt):
                continue
            if re.match(r"^(references|sources|bibliography|参考资料|参考文献|引用来源)$", htxt, re.I):
                skip_refs = True
                continue
            skip_refs = False

            if tag == "h1" and not article_title:
                article_title = htxt[:30]
                if len(htxt) > 30:
                    backup_titles.append(htxt[-28:])
                continue

            flush_section()
            current_sec["heading"] = htxt
            current_sec["image_caption_zh"] = htxt

        elif tag in ("p", "li", "blockquote") and not skip_refs:
            ptxt = _inline_text_with_bold(el)
            if not ptxt or _is_ui_noise_line(ptxt):
                continue
            if not article_title and not sections and not current_sec["paragraphs"] and len(ptxt) <= 42 and tag == "p":
                plain_t = re.sub(r"\*\*", "", ptxt)
                article_title = plain_t[:30]
                continue
            line_out = f"• {ptxt}" if tag == "li" and not ptxt.startswith("•") else ptxt
            current_sec["paragraphs"].append(line_out)

        elif tag == "table" and not skip_refs:
            th, trs = _extract_html_table_matrix(el)
            if render_tables_as_images and len(th) >= 2 and len(trs) >= 1:
                if current_sec["need_image"]:
                    flush_section()
                sec_idx_preview = len(sections)
                std_name = f"section_{sec_idx_preview}.jpg"
                dest_file = images_dir / std_name
                cap = current_sec["heading"] or f"核心数据对比表 {rendered_table_count + 1}"
                if render_table_to_image(th, trs, dest_file, caption=cap, watermark_text=watermark_text):
                    rendered_table_count += 1
                    current_sec["need_image"] = True
                    current_sec["is_table_image"] = True
                    current_sec["image_local_path"] = str(dest_file.resolve())
                    current_sec["image_url"] = f"/api/jobs/{job_id}/images/{std_name}?v=1"
                    current_sec["image_caption_zh"] = f"数据表格渲染图 {rendered_table_count}"
                    flush_section()
                    continue
            for r_line in _html_table_to_lines(el):
                current_sec["paragraphs"].append(r_line)

        elif tag == "img" and not skip_refs:
            if _has_icon_hint(el):
                continue
            blob, remote_url = _resolve_img_bytes_sync_or_local(el, asset_map, filename, companion_dir)
            if blob is None and remote_url:
                blob = await _download_remote_image(remote_url, settings)
            if blob is None or not _is_valid_content_image(el, blob):
                continue

            if current_sec["need_image"]:
                flush_section()

            sec_idx_preview = len(sections)
            std_name = f"section_{sec_idx_preview}.jpg"
            dest_file = images_dir / std_name
            if _save_image_blob_preserving_ratio(blob, dest_file):
                if first_valid_blob is None:
                    first_valid_blob = blob
                extracted_count += 1
                alt_txt = clean_toutiao_line(el.get("alt") or "")
                current_sec["need_image"] = True
                current_sec["image_local_path"] = str(dest_file.resolve())
                current_sec["image_url"] = f"/api/jobs/{job_id}/images/{std_name}?v=1"
                current_sec["is_table_image"] = False
                current_sec["image_caption_zh"] = alt_txt or current_sec["heading"] or f"网页原图 {extracted_count}"
                flush_section()

    flush_section()

    if not article_title:
        fallback = html_doc_title or (sections[0]["paragraphs"][0] if (sections and sections[0]["paragraphs"]) else Path(filename).stem)
        article_title = re.sub(r"\*\*", "", fallback)[:30]

    for idx, s in enumerate(sections):
        s["index"] = idx

    cover_url = ""
    cover_local = ""
    if first_valid_blob is not None:
        cover_path = images_dir / "cover.jpg"
        try:
            im = Image.open(io.BytesIO(first_valid_blob))
            if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
                rgba = im.convert("RGBA")
                bg = Image.new("RGB", rgba.size, (255, 255, 255))
                bg.paste(rgba, mask=rgba.split()[3])
                buf = io.BytesIO()
                bg.save(buf, format="JPEG", quality=92)
                _normalize_to_16x9_jpeg(buf.getvalue(), cover_path)
            else:
                _normalize_to_16x9_jpeg(first_valid_blob, cover_path)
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
        "cover_caption_zh": "网页原图封面" if cover_url else "封面主图",
        "cover_image_url": cover_url,
        "cover_local_path": cover_local,
        "sections": sections,
        "word_count": total_chars,
        "extracted_doc_images": extracted_count,
        "rendered_table_images": rendered_table_count,
    }
