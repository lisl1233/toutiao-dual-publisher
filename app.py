import re
import asyncio
import json
import os
import subprocess
import sys
import threading
import time
import uuid
import webbrowser
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import uvicorn

from core.ai_rewriter import rewrite_research_for_account
from core.config import (
    DATA_DIR,
    JOBS_DIR,
    add_new_account,
    ensure_dirs,
    load_settings,
    regenerate_account_fingerprint,
    remove_account,
    save_settings,
    validate_account_id,
)
from core.doc_parser import (
    clean_research_noise,
    parse_docx_direct_to_article,
    parse_text_direct_to_article,
    parse_uploaded_document,
)
from core.html_parser import parse_html_direct_to_article, preview_html_document
from core.image_provider import (
    _normalize_to_16x9_jpeg,
    generate_single_image,
    populate_article_images,
)
from core.toutiao_analytics import fetch_account_analytics, load_analytics_store
from core.toutiao_publisher import (
    deliver_to_toutiao,
    get_open_home_accounts,
    get_saved_session_info,
    has_saved_session,
    open_account_home_persistent,
    open_account_login_browser,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
UPLOADS_CACHE_DIR = DATA_DIR / "uploads_cache"

HTML_EXTENSIONS = {".html", ".htm", ".mhtml", ".mht"}

app = FastAPI(title="今日头条多号防关联 Deep Research 投递工作台", version="2.0.0")
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

LIVE_LOGS: List[str] = []


def push_log(msg: str) -> None:
    ts = time.strftime("%H:%M:%S")
    entry = f"[{ts}] {msg}"
    LIVE_LOGS.append(entry)
    if len(LIVE_LOGS) > 250:
        del LIVE_LOGS[:50]
    print(entry, flush=True)


class RewriteRequest(BaseModel):
    account_id: str
    raw_text: str
    process_mode: str = "direct"
    upload_token: str = ""
    use_doc_images: bool = True
    render_tables_as_images: bool = True
    auto_fill_missing_images: bool = True
    word_range: str = "1600-2400"
    image_count: int = 3
    extra_note: str = ""


class RedrawImageRequest(BaseModel):
    job_id: str
    slot_type: str
    section_index: int = 0
    prompt_en: str
    caption_zh: str = ""
    article_title: str = ""


class DeliverRequest(BaseModel):
    job_id: str
    account_id: str
    mode: str = "draft"
    cover_style: str = "triple"
    ai_declaration: bool = False
    keep_browser_open: bool = True
    article: Dict[str, Any]


@app.get("/", response_class=HTMLResponse)
async def serve_index() -> HTMLResponse:
    index_file = STATIC_DIR / "index.html"
    return HTMLResponse(index_file.read_text(encoding="utf-8"))


def _build_state_response(settings: Dict[str, Any]) -> Dict[str, Any]:
    acc_ids = list(settings.get("accounts", {}).keys())
    analytics_store = load_analytics_store()
    return {
        "settings": settings,
        "account_sessions": {acc_id: has_saved_session(acc_id) for acc_id in acc_ids},
        "account_session_details": {acc_id: get_saved_session_info(acc_id) for acc_id in acc_ids},
        "analytics": analytics_store.get("accounts", {}),
        "open_home_accounts": get_open_home_accounts(),
    }


class CreateAccountRequest(BaseModel):
    name: str = ""
    niche: str = ""
    persona_prompt: str = ""
    watermark: str = ""


@app.get("/api/state")
async def get_state() -> Dict[str, Any]:
    return _build_state_response(load_settings())


@app.post("/api/settings")
async def update_settings(payload: Dict[str, Any]) -> Dict[str, Any]:
    updated = save_settings(payload)
    push_log("已保存全局与多账号配置。")
    return _build_state_response(updated)


@app.post("/api/accounts")
async def api_create_account(req: CreateAccountRequest) -> Dict[str, Any]:
    entry = add_new_account(
        name=req.name,
        niche=req.niche,
        persona_prompt=req.persona_prompt,
        watermark=req.watermark,
    )
    fp_label = entry.get("fingerprint", {}).get("label", "")
    push_log(f"已新增【{entry['name']}】，自动分配独立浏览器指纹：{fp_label}")
    return {"created": entry, **_build_state_response(load_settings())}


@app.delete("/api/accounts/{account_id}")
async def api_delete_account(account_id: str) -> Dict[str, Any]:
    try:
        updated = remove_account(account_id)
        push_log(f"已移除账号配置：{account_id}")
        return _build_state_response(updated)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/accounts/{account_id}/regenerate-fingerprint")
async def api_regen_fingerprint(account_id: str) -> Dict[str, Any]:
    try:
        new_fp = regenerate_account_fingerprint(account_id)
        push_log(f"已为账号 {account_id} 重新生成独立硬件指纹 [#{new_fp['fp_id']} · {new_fp['label']}]")
        return {"fingerprint": new_fp, **_build_state_response(load_settings())}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.get("/api/logs")
async def get_logs(since: int = 0) -> Dict[str, Any]:
    return {"logs": LIVE_LOGS[since:], "next_index": len(LIVE_LOGS)}


@app.post("/api/parse-file")
async def api_parse_file(
    file: Optional[UploadFile] = File(None),
    files: Optional[List[UploadFile]] = File(None),
) -> Dict[str, Any]:
    """支持单文件上传 (.html / .mhtml / .docx / .md / .txt)，也支持将 xxx.html 与 xxx_files 文件夹一并拖入上传。"""
    upload_list: List[UploadFile] = []
    if files:
        upload_list.extend(files)
    if file:
        upload_list.append(file)
    if not upload_list:
        raise HTTPException(status_code=400, detail="未收到上传文件")

    # Identify primary document among uploaded files
    primary_item: Optional[UploadFile] = None
    companion_items: List[UploadFile] = []
    doc_exts = {".html", ".htm", ".mhtml", ".mht", ".docx", ".md", ".markdown", ".txt"}

    for item in upload_list:
        ext = Path(item.filename or "").suffix.lower()
        if primary_item is None and ext in doc_exts:
            primary_item = item
        else:
            companion_items.append(item)

    if primary_item is None:
        primary_item = upload_list[0]

    raw_bytes = await primary_item.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="主文档文件为空")

    orig_name = Path(primary_item.filename or "document.txt").name
    suffix = Path(orig_name).suffix.lower()

    bundle_id = f"{int(time.time())}_{uuid.uuid4().hex[:8]}"
    bundle_dir = UPLOADS_CACHE_DIR / bundle_id

    try:
        if suffix in HTML_EXTENSIONS:
            bundle_dir.mkdir(parents=True, exist_ok=True)
            (bundle_dir / orig_name).write_bytes(raw_bytes)
            companion_dir = bundle_dir / "companions"
            for comp in companion_items:
                c_bytes = await comp.read()
                if not c_bytes:
                    continue
                rel_name = (comp.filename or "img.jpg").lstrip("/\\")
                safe_parts = [p for p in Path(rel_name).parts if p not in ("..", ".", "")]
                dest = companion_dir.joinpath(*safe_parts) if safe_parts else (companion_dir / "img.jpg")
                dest.parent.mkdir(parents=True, exist_ok=True)
                dest.write_bytes(c_bytes)

            meta = {"filename": orig_name, "type": "html"}
            (bundle_dir / "_meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")

            text, stats = preview_html_document(orig_name, raw_bytes, companion_dir=companion_dir)
            img_note = f"，检测到网页内含 {stats['embedded_images']} 张配图" if stats.get("embedded_images") else ""
            if stats.get("table_count"):
                img_note += f"、{stats['table_count']} 张数据表格"
            if stats.get("missing_companion_images") and not stats.get("embedded_images"):
                img_note += (
                    f"（另有 {stats['missing_companion_images']} 张本地相对路径图未找到伴生文件夹，"
                    "可把同名 _files 文件夹一并拖入，或另存为 .mhtml 单文件网页）"
                )
            push_log(f"成功解析网页《{orig_name}》（{stats['doc_type']}，提取正文 {stats['char_count']} 字{img_note}）")
            return {"text": text, "stats": stats, "upload_token": bundle_id}

        elif suffix == ".docx":
            bundle_dir.mkdir(parents=True, exist_ok=True)
            (bundle_dir / orig_name).write_bytes(raw_bytes)
            meta = {"filename": orig_name, "type": "docx"}
            (bundle_dir / "_meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")

            text, stats = parse_uploaded_document(orig_name, raw_bytes)
            img_note = f"，检测到文档内嵌 {stats['embedded_images']} 张图片" if stats.get("embedded_images") else ""
            if stats.get("table_count"):
                img_note += f"、{stats['table_count']} 张数据表格"
            push_log(f"成功加载《{orig_name}》（{stats['doc_type']}，共 {stats['char_count']} 字{img_note}）")
            return {"text": text, "stats": stats, "upload_token": bundle_id}

        else:
            text, stats = parse_uploaded_document(orig_name, raw_bytes)
            push_log(f"成功加载《{orig_name}》（{stats['doc_type']}，共 {stats['char_count']} 字）")
            return {"text": text, "stats": stats, "upload_token": ""}

    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))




@app.post("/api/accounts/{account_id}/open-home")
async def api_open_account_home(account_id: str) -> Dict[str, Any]:
    settings = load_settings()
    if account_id not in settings.get("accounts", {}):
        raise HTTPException(status_code=400, detail="未找到该账号配置")
    try:
        res = await open_account_home_persistent(account_id, settings, log_fn=push_log)
        return {**res, **_build_state_response(load_settings())}
    except Exception as exc:
        push_log(f"打开账号后台主页失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/accounts/{account_id}/login")
async def api_account_login(account_id: str) -> Dict[str, Any]:
    settings = load_settings()
    if account_id not in settings.get("accounts", {}):
        raise HTTPException(status_code=400, detail="未找到该账号配置")
    try:
        return await open_account_login_browser(account_id, settings, log_fn=push_log)
    except Exception as exc:
        push_log(f"启动登录窗口出错: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


def _merge_extracted_images_onto_article(
    source_article: Dict[str, Any],
    target_article: Dict[str, Any],
) -> int:
    img_sections = [s for s in source_article.get("sections", []) if s.get("need_image") and s.get("image_local_path")]
    if not img_sections:
        return 0

    if source_article.get("cover_local_path"):
        target_article["cover_local_path"] = source_article["cover_local_path"]
        target_article["cover_image_url"] = source_article["cover_image_url"]

    sections = target_article.get("sections") or []
    for s in sections:
        s["need_image"] = False
        s["image_url"] = ""
        s["image_local_path"] = ""

    for idx, img_sec in enumerate(img_sections):
        placed = False
        for s in sections:
            if not s["need_image"]:
                s["need_image"] = True
                s["image_local_path"] = img_sec["image_local_path"]
                s["image_url"] = img_sec["image_url"]
                placed = True
                break
        if not placed:
            sections.append(
                {
                    "index": len(sections),
                    "heading": "",
                    "paragraphs": [],
                    "need_image": True,
                    "image_prompt_en": img_sec["image_prompt_en"],
                    "image_caption_zh": f"原文档配图 {idx + 1}",
                    "image_local_path": img_sec["image_local_path"],
                    "image_url": img_sec["image_url"],
                }
            )
    target_article["extracted_doc_images"] = len(img_sections)
    return len(img_sections)


def _resolve_account_watermark(account_id: str, account: Dict[str, Any]) -> str:
    """优先使用账号自定义防盗图署名；若留空则优先取扫码登录的真实头条昵称，其次取账号备注名。"""
    custom_wm = (account.get("watermark") or "").strip()
    if custom_wm:
        return custom_wm
    acc_name = (account.get("name") or "").strip()
    sess_uname = (get_saved_session_info(account_id).get("username") or "").strip()
    if acc_name and not re.match(r"^头条\s*\d+\s*号$", acc_name):
        return acc_name
    if sess_uname:
        return sess_uname
    return acc_name or account_id


def _load_cached_upload(
    upload_token: str,
) -> Tuple[Optional[str], Optional[str], Optional[bytes], Optional[Path], Optional[Path]]:
    if not upload_token:
        return None, None, None, None, None
    safe_id = Path(upload_token).name
    bdir = UPLOADS_CACHE_DIR / safe_id
    meta_file = bdir / "_meta.json"
    if meta_file.exists():
        meta = json.loads(meta_file.read_text(encoding="utf-8"))
        fname = meta.get("filename", "")
        ftype = meta.get("type", "")
        src_dir_str = meta.get("source_dir", "")
        src_dir = Path(src_dir_str) if src_dir_str and Path(src_dir_str).exists() else None
        fpath = bdir / fname
        if fpath.exists():
            return ftype, fname, fpath.read_bytes(), (bdir / "companions"), src_dir
    return None, None, None, None, None


def _open_native_file_dialog_sync() -> str:
    import tkinter as tk
    from tkinter import filedialog

    root = tk.Tk()
    root.withdraw()
    root.attributes("-topmost", True)
    try:
        chosen = filedialog.askopenfilename(
            title="选择 Gemini 另存为的 HTML/MHTML 网页或 Word/MD 文档",
            filetypes=[
                ("支持的所有文档", "*.html *.htm *.mhtml *.mht *.docx *.md *.markdown *.txt"),
                ("网页文件 (HTML / MHTML)", "*.html *.htm *.mhtml *.mht"),
                ("Word 与文本", "*.docx *.md *.txt"),
            ],
        )
        return chosen or ""
    finally:
        root.destroy()


@app.post("/api/pick-local-file")
async def api_pick_local_file() -> Dict[str, Any]:
    """调用 Windows 原生文件选择框获取真实磁盘路径，100% 自动定位同目录下的 `Gemini - ..._files` 原图文件夹。"""
    try:
        chosen_str = await asyncio.to_thread(_open_native_file_dialog_sync)
    except Exception as exc:
        raise HTTPException(status_code=500, detail=f"无法唤起本地文件选择框: {exc}")

    if not chosen_str:
        return {"cancelled": True}

    chosen_path = Path(chosen_str)
    if not chosen_path.exists() or not chosen_path.is_file():
        raise HTTPException(status_code=400, detail="所选文件不存在")

    raw_bytes = chosen_path.read_bytes()
    orig_name = chosen_path.name
    suffix = chosen_path.suffix.lower()
    source_dir = chosen_path.parent

    bundle_id = f"{int(time.time())}_{uuid.uuid4().hex[:8]}"
    bundle_dir = UPLOADS_CACHE_DIR / bundle_id

    if suffix in HTML_EXTENSIONS:
        bundle_dir.mkdir(parents=True, exist_ok=True)
        (bundle_dir / orig_name).write_bytes(raw_bytes)
        meta = {"filename": orig_name, "type": "html", "source_dir": str(source_dir)}
        (bundle_dir / "_meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")

        text, stats = preview_html_document(orig_name, raw_bytes, companion_dir=None, source_dir=source_dir)
        img_note = f"，成功定位同目录 {stats['embedded_images']} 张网页原图" if stats.get("embedded_images") else ""
        if stats.get("table_count"):
            img_note += f"、{stats['table_count']} 张数据表格"
        push_log(f"已从本机路径加载《{orig_name}》（提取核心正文 {stats['char_count']} 字{img_note}）")
        return {"cancelled": False, "text": text, "stats": stats, "upload_token": bundle_id}

    elif suffix == ".docx":
        bundle_dir.mkdir(parents=True, exist_ok=True)
        (bundle_dir / orig_name).write_bytes(raw_bytes)
        meta = {"filename": orig_name, "type": "docx", "source_dir": str(source_dir)}
        (bundle_dir / "_meta.json").write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
        text, stats = parse_uploaded_document(orig_name, raw_bytes)
        push_log(f"已加载《{orig_name}》（共 {stats['char_count']} 字，内含 {stats.get('embedded_images', 0)} 张原图）")
        return {"cancelled": False, "text": text, "stats": stats, "upload_token": bundle_id}

    else:
        text, stats = parse_uploaded_document(orig_name, raw_bytes)
        push_log(f"已加载《{orig_name}》（共 {stats['char_count']} 字）")
        return {"cancelled": False, "text": text, "stats": stats, "upload_token": ""}


@app.post("/api/rewrite")
async def api_rewrite(req: RewriteRequest) -> Dict[str, Any]:
    ensure_dirs()
    settings = load_settings()
    account = settings.get("accounts", {}).get(req.account_id)
    if not account:
        raise HTTPException(status_code=400, detail="未找到指定头条号配置")

    job_id = time.strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
    job_dir = JOBS_DIR / job_id
    images_dir = job_dir / "images"
    job_dir.mkdir(parents=True, exist_ok=True)

    cached_type, cached_name, cached_bytes, companion_dir, source_dir = _load_cached_upload(req.upload_token)
    wm_text = _resolve_account_watermark(req.account_id, account)

    try:
        # 分支 A：免 API 本地直解模式（默认）
        if req.process_mode == "direct":
            if cached_type == "html" and cached_bytes is not None:
                push_log(f"正在免 API 解析网页《{cached_name}》正文结构并提取网页内图片...")
                article = await parse_html_direct_to_article(
                    filename=cached_name or "report.html",
                    raw_bytes=cached_bytes,
                    job_id=job_id,
                    images_dir=images_dir,
                    settings=settings,
                    companion_dir=companion_dir,
                    source_dir=source_dir,
                    render_tables_as_images=req.render_tables_as_images,
                    watermark_text=wm_text,
                )
                if not req.use_doc_images:
                    article["cover_image_url"] = ""
                    article["cover_local_path"] = ""
                    article["extracted_doc_images"] = 0
                    for s in article["sections"]:
                        if not s.get("is_table_image"):
                            s["need_image"] = False
                            s["image_url"] = ""
                            s["image_local_path"] = ""
                else:
                    ext_cnt = article.get("extracted_doc_images", 0)
                    tbl_cnt = article.get("rendered_table_images", 0)
                    if ext_cnt > 0 or tbl_cnt > 0:
                        push_log(f"已从网页中提取 {ext_cnt} 张原图，并将 {tbl_cnt} 张数据表格渲染为高清图插入正文！")
                    else:
                        push_log("该 HTML 网页中未检测到内嵌正文大图。")

            elif cached_type == "docx" and cached_bytes is not None and (req.use_doc_images or req.render_tables_as_images):
                push_log(f"正在免 API 解析 Word《{cached_name}》并处理原图与数据表格...")
                article = parse_docx_direct_to_article(
                    raw_bytes=cached_bytes,
                    job_id=job_id,
                    images_dir=images_dir,
                    fallback_title="",
                    render_tables_as_images=req.render_tables_as_images,
                    watermark_text=wm_text,
                )
                if not req.use_doc_images:
                    article["cover_image_url"] = ""
                    article["cover_local_path"] = ""
                    article["extracted_doc_images"] = 0
                    for s in article["sections"]:
                        if not s.get("is_table_image"):
                            s["need_image"] = False
                            s["image_url"] = ""
                            s["image_local_path"] = ""
                ext_cnt = article.get("extracted_doc_images", 0)
                tbl_cnt = article.get("rendered_table_images", 0)
                if ext_cnt > 0 or tbl_cnt > 0:
                    push_log(f"已从 Word 提取 {ext_cnt} 张原图，并将 {tbl_cnt} 张数据表格渲染为高清图插入正文！")

            else:
                push_log("正在免 API 解析文本标题、小节排版与 Markdown 表格...")
                article = parse_text_direct_to_article(
                    req.raw_text,
                    job_id=job_id,
                    images_dir=images_dir,
                    render_tables_as_images=req.render_tables_as_images,
                    watermark_text=wm_text,
                )
                if article.get("rendered_table_images", 0) > 0:
                    push_log(f"已将文本中的 {article['rendered_table_images']} 张 Markdown 数据表格自动渲染为高清图！")

            has_any_photo_img = bool(article.get("extracted_doc_images", 0) > 0)
            if not has_any_photo_img and req.auto_fill_missing_images and req.image_count > 0:
                desired_inline = max(1, req.image_count - 1) if req.image_count >= 2 else 1
                existing_inline = sum(1 for s in article["sections"] if s.get("need_image"))
                need_more = max(0, desired_inline - existing_inline)
                for sec in article["sections"]:
                    if need_more <= 0:
                        break
                    if not sec.get("need_image"):
                        sec["need_image"] = True
                        need_more -= 1
                push_log("正在使用免 Key 通道自动补齐封面图与缺失插图...")
                article = await populate_article_images(job_id, article, images_dir, settings)
                push_log("封面与插图补充完成！")

        # 分支 B：调用大模型 API 二次改写模式
        else:
            cleaned_doc = clean_research_noise(req.raw_text)
            push_log(f"正在调用大模型 API 按【{account['name']}】赛道人设改写报告...")
            img_cnt = req.image_count if req.auto_fill_missing_images else 0
            article = await rewrite_research_for_account(
                raw_document=cleaned_doc,
                account=account,
                settings=settings,
                word_range=req.word_range,
                image_count=img_cnt,
                extra_note=req.extra_note,
            )
            reused_cnt = 0
            if req.use_doc_images and cached_bytes is not None:
                if cached_type == "html":
                    src_art = await parse_html_direct_to_article(
                        cached_name or "report.html",
                        cached_bytes,
                        job_id,
                        images_dir,
                        settings,
                        companion_dir,
                        source_dir=source_dir,
                        render_tables_as_images=req.render_tables_as_images,
                    watermark_text=wm_text,
                    )
                    reused_cnt = _merge_extracted_images_onto_article(src_art, article)
                elif cached_type == "docx":
                    src_art = parse_docx_direct_to_article(
                        cached_bytes,
                        job_id,
                        images_dir,
                        render_tables_as_images=req.render_tables_as_images,
                    watermark_text=wm_text,
                    )
                    reused_cnt = _merge_extracted_images_onto_article(src_art, article)
                if reused_cnt > 0:
                    push_log(f"已将原文档中的 {reused_cnt} 张内嵌图片挂载至改写后的正文中！")

            if reused_cnt == 0 and req.auto_fill_missing_images and img_cnt > 0:
                push_log(f"正在自动生成 16:9 封面与正文插图（共 {img_cnt} 张）...")
                article = await populate_article_images(job_id, article, images_dir, settings)

        (job_dir / "article.json").write_text(
            json.dumps(article, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        push_log(f"排版就绪：《{article['title']}》（正文约 {article['word_count']} 字，共 {len(article['sections'])} 小节）")
        return {"job_id": job_id, "account_id": req.account_id, "article": article}
    except Exception as exc:
        push_log(f"处理文档失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@app.get("/api/jobs/{job_id}/images/{filename}")
async def serve_job_image(job_id: str, filename: str) -> FileResponse:
    safe_job = Path(job_id).name
    safe_file = Path(filename).name
    target = JOBS_DIR / safe_job / "images" / safe_file
    if not target.exists():
        raise HTTPException(status_code=404, detail="图片不存在")
    return FileResponse(str(target), media_type="image/jpeg")


@app.post("/api/images/redraw")
async def api_redraw_image(req: RedrawImageRequest) -> Dict[str, Any]:
    settings = load_settings()
    safe_job = Path(req.job_id).name
    images_dir = JOBS_DIR / safe_job / "images"
    images_dir.mkdir(parents=True, exist_ok=True)

    filename = "cover.jpg" if req.slot_type == "cover" else f"section_{req.section_index}.jpg"
    dest_path = images_dir / filename
    seed_val = int(time.time()) % 100000

    push_log(f"正在重新生成配图 ({filename})...")
    await generate_single_image(
        prompt_en=req.prompt_en,
        caption_zh=req.caption_zh,
        article_title=req.article_title,
        dest_path=dest_path,
        settings=settings,
        slot_seed=seed_val,
    )
    push_log(f"配图 ({filename}) 重绘完成！")
    return {
        "local_path": str(dest_path.resolve()),
        "image_url": f"/api/jobs/{safe_job}/images/{filename}?v={int(time.time())}",
    }


@app.post("/api/images/upload")
async def api_upload_custom_image(
    job_id: str = Form(...),
    slot_type: str = Form(...),
    section_index: int = Form(0),
    file: UploadFile = File(...),
) -> Dict[str, Any]:
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="图片文件为空")
    safe_job = Path(job_id).name
    images_dir = JOBS_DIR / safe_job / "images"
    images_dir.mkdir(parents=True, exist_ok=True)
    filename = "cover.jpg" if slot_type == "cover" else f"section_{section_index}.jpg"
    dest_path = images_dir / filename
    try:
        if slot_type == "cover":
            _normalize_to_16x9_jpeg(raw_bytes, dest_path)
        else:
            from core.doc_parser import _save_image_blob_preserving_ratio
            if not _save_image_blob_preserving_ratio(raw_bytes, dest_path):
                _normalize_to_16x9_jpeg(raw_bytes, dest_path)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"图片解析失败: {exc}")

    push_log(f"已替换本地配图：{filename}")
    return {
        "local_path": str(dest_path.resolve()),
        "image_url": f"/api/jobs/{safe_job}/images/{filename}?v={int(time.time())}",
    }


@app.post("/api/deliver")
async def api_deliver(req: DeliverRequest) -> Dict[str, Any]:
    settings = load_settings()
    if req.account_id not in settings.get("accounts", {}):
        raise HTTPException(status_code=400, detail="未找到该账号配置")

    safe_job = Path(req.job_id).name
    job_dir = JOBS_DIR / safe_job
    job_dir.mkdir(parents=True, exist_ok=True)
    (job_dir / "article_final.json").write_text(
        json.dumps(req.article, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )

    try:
        return await deliver_to_toutiao(
            account_id=req.account_id,
            article=req.article,
            settings=settings,
            mode=req.mode,
            cover_style=req.cover_style,
            ai_declaration=req.ai_declaration,
            keep_browser_open=req.keep_browser_open,
            log_fn=push_log,
        )
    except Exception as exc:
        push_log(f"投递头条失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))




@app.get("/api/analytics")
async def api_get_analytics() -> Dict[str, Any]:
    return load_analytics_store()


@app.post("/api/accounts/{account_id}/sync-analytics")
async def api_sync_account_analytics(account_id: str) -> Dict[str, Any]:
    settings = load_settings()
    if account_id not in settings.get("accounts", {}):
        raise HTTPException(status_code=400, detail="未找到该账号配置")
    try:
        snapshot = await fetch_account_analytics(account_id, settings, log_fn=push_log)
        return {"snapshot": snapshot, **_build_state_response(load_settings())}
    except Exception as exc:
        push_log(f"同步账号数据出错: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/analytics/sync-all")
async def api_sync_all_analytics() -> Dict[str, Any]:
    settings = load_settings()
    acc_ids = [aid for aid in settings.get("accounts", {}).keys() if has_saved_session(aid)]
    if not acc_ids:
        raise HTTPException(status_code=400, detail="当前没有已扫码登录的账号，请先完成扫码绑定后再同步数据。")

    push_log(f"开始顺序巡检 {len(acc_ids)} 个已登录头条号的今日阅读、点赞与收益数据...")
    synced: List[str] = []
    errors: List[str] = []
    for idx, aid in enumerate(acc_ids):
        if idx > 0:
            push_log("防关联缓冲：等待 3 秒后切换下一个账号独立指纹环境...")
            await asyncio.sleep(3.0)
        try:
            await fetch_account_analytics(aid, settings, log_fn=push_log)
            synced.append(aid)
        except Exception as exc:
            err_msg = f"{aid}: {exc}"
            errors.append(err_msg)
            push_log(f"巡检异常 ({err_msg})")

    push_log(f"全部已登录账号数据巡检完毕（成功 {len(synced)} 个，异常 {len(errors)} 个）！")
    return {"synced": synced, "errors": errors, **_build_state_response(load_settings())}


@app.post("/api/git-pull")
async def api_git_pull() -> Dict[str, Any]:
    push_log("正在从 GitHub 仓库拉取最新代码更新 (git pull --rebase)...")
    try:
        proc = subprocess.run(
            ["git", "pull", "--rebase"],
            cwd=str(BASE_DIR),
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        output = (proc.stdout + "\n" + proc.stderr).strip()
        if proc.returncode != 0:
            push_log(f"Git 拉取返回异常: {output}")
            raise HTTPException(status_code=500, detail=output or "git pull 执行失败")
        already_latest = "Already up to date" in output or "已经是最新" in output
        summary = "当前已是最新代码版本，无需更新。" if already_latest else f"成功同步最新更新：{output.splitlines()[-1]}"
        push_log(summary)
        return {"ok": True, "already_latest": already_latest, "output": output, "summary": summary}
    except HTTPException:
        raise
    except Exception as exc:
        push_log(f"Git 同步失败: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


def main() -> None:
    ensure_dirs()
    port = 8765
    url = f"http://127.0.0.1:{port}"
    print("=" * 58, flush=True)
    print("  今日头条多号防关联 Deep Research 投递工作台已启动", flush=True)
    print(f"  本地控制台地址: {url}", flush=True)
    print("  （请保持此窗口开启，关闭窗口即停止后台服务）", flush=True)
    print("=" * 58, flush=True)
    push_log(f"发布工作台服务运行中，浏览器访问地址：{url}")
    if os.environ.get("NO_AUTO_BROWSER") != "1":
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
