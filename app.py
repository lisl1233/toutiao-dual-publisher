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
from typing import Any, Dict, List, Optional

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import uvicorn

from core.ai_rewriter import rewrite_research_for_account
from core.config import DATA_DIR, JOBS_DIR, ensure_dirs, load_settings, save_settings
from core.doc_parser import (
    clean_research_noise,
    parse_docx_direct_to_article,
    parse_text_direct_to_article,
    parse_uploaded_document,
)
from core.image_provider import (
    _normalize_to_16x9_jpeg,
    generate_single_image,
    populate_article_images,
)
from core.toutiao_publisher import (
    deliver_to_toutiao,
    get_saved_session_info,
    has_saved_session,
    open_account_login_browser,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"
UPLOADS_CACHE_DIR = DATA_DIR / "uploads_cache"

app = FastAPI(title="今日头条双号 Deep Research 投递工作台", version="1.2.0")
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
    process_mode: str = "direct"  # "direct" (免API直解) or "api_rewrite" (调API改写)
    upload_token: str = ""        # 若刚上传过 .docx，用于提取文档内嵌图片
    use_doc_images: bool = True   # 优先提取并使用文档自带图片
    auto_fill_missing_images: bool = True  # 当文档无图时自动免Key生成封面与插图
    word_range: str = "1600-2400"
    image_count: int = 3
    extra_note: str = ""


class RedrawImageRequest(BaseModel):
    job_id: str
    slot_type: str  # "cover" or "section"
    section_index: int = 0
    prompt_en: str
    caption_zh: str = ""
    article_title: str = ""


class DeliverRequest(BaseModel):
    job_id: str
    account_id: str
    mode: str = "draft"  # "draft" or "publish"
    cover_style: str = "triple"
    ai_declaration: bool = False
    keep_browser_open: bool = True
    article: Dict[str, Any]


@app.get("/", response_class=HTMLResponse)
async def serve_index() -> HTMLResponse:
    index_file = STATIC_DIR / "index.html"
    return HTMLResponse(index_file.read_text(encoding="utf-8"))


@app.get("/api/state")
async def get_state() -> Dict[str, Any]:
    settings = load_settings()
    acc_status = {acc_id: has_saved_session(acc_id) for acc_id in ("account_1", "account_2")}
    return {
        "settings": settings,
        "account_sessions": acc_status,
        "account_session_details": {
            acc_id: get_saved_session_info(acc_id) for acc_id in ("account_1", "account_2")
        },
    }


@app.post("/api/settings")
async def update_settings(payload: Dict[str, Any]) -> Dict[str, Any]:
    updated = save_settings(payload)
    push_log("已保存全局配置与双账号赛道设置。")
    return {
        "settings": updated,
        "account_sessions": {acc_id: has_saved_session(acc_id) for acc_id in ("account_1", "account_2")},
        "account_session_details": {
            acc_id: get_saved_session_info(acc_id) for acc_id in ("account_1", "account_2")
        },
    }


@app.get("/api/logs")
async def get_logs(since: int = 0) -> Dict[str, Any]:
    return {"logs": LIVE_LOGS[since:], "next_index": len(LIVE_LOGS)}


@app.post("/api/parse-file")
async def api_parse_file(file: UploadFile = File(...)) -> Dict[str, Any]:
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="上传的文件为空")
    fname = file.filename or "document.txt"
    try:
        text, stats = parse_uploaded_document(fname, raw_bytes)
        upload_token = ""
        if Path(fname).suffix.lower() == ".docx":
            UPLOADS_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            upload_token = f"{int(time.time())}_{uuid.uuid4().hex[:8]}.docx"
            (UPLOADS_CACHE_DIR / upload_token).write_bytes(raw_bytes)

        img_note = f"，检测到文档内嵌 {stats['embedded_images']} 张图片" if stats.get("embedded_images") else ""
        push_log(f"成功加载《{stats['filename']}》（{stats['doc_type']}，共 {stats['char_count']} 字{img_note}）")
        return {"text": text, "stats": stats, "upload_token": upload_token}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/accounts/{account_id}/login")
async def api_account_login(account_id: str) -> Dict[str, Any]:
    if account_id not in ("account_1", "account_2"):
        raise HTTPException(status_code=400, detail="无效账号标识")
    settings = load_settings()
    try:
        return await open_account_login_browser(account_id, settings, log_fn=push_log)
    except Exception as exc:
        push_log(f"启动登录窗口出错: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


def _attach_docx_images_onto_rewritten_article(
    docx_bytes: bytes,
    job_id: str,
    images_dir: Path,
    article: Dict[str, Any],
) -> int:
    """当使用 API 改写但用户又想复用原 .docx 文档里的图片时，提取原图依次挂载到改写后的封面与小节上。"""
    direct_parsed = parse_docx_direct_to_article(docx_bytes, job_id, images_dir, fallback_title=article.get("title", ""))
    doc_img_sections = [s for s in direct_parsed["sections"] if s.get("need_image") and s.get("image_local_path")]
    if not doc_img_sections:
        return 0

    if direct_parsed.get("cover_local_path"):
        article["cover_local_path"] = direct_parsed["cover_local_path"]
        article["cover_image_url"] = direct_parsed["cover_image_url"]

    sections = article.get("sections") or []
    for s in sections:
        s["need_image"] = False
        s["image_url"] = ""
        s["image_local_path"] = ""

    for idx, img_sec in enumerate(doc_img_sections):
        target_idx = min(idx, len(sections) - 1) if sections else -1
        if target_idx >= 0 and not sections[target_idx]["need_image"]:
            sections[target_idx]["need_image"] = True
            sections[target_idx]["image_local_path"] = img_sec["image_local_path"]
            sections[target_idx]["image_url"] = img_sec["image_url"]
        elif sections:
            # Find next section without an image, or append continuation section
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
                        "image_caption_zh": f"文档原图 {idx + 1}",
                        "image_local_path": img_sec["image_local_path"],
                        "image_url": img_sec["image_url"],
                    }
                )
    return len(doc_img_sections)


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

    cached_docx: Optional[Path] = None
    if req.upload_token:
        candidate = UPLOADS_CACHE_DIR / Path(req.upload_token).name
        if candidate.exists() and candidate.suffix.lower() == ".docx":
            cached_docx = candidate

    try:
        # 分支 A：免 API 本地直解模式（默认）
        if req.process_mode == "direct":
            if cached_docx is not None and req.use_doc_images:
                push_log(f"正在免 API 解析 Word 文档结构并提取原文档内嵌图片...")
                article = parse_docx_direct_to_article(
                    raw_bytes=cached_docx.read_bytes(),
                    job_id=job_id,
                    images_dir=images_dir,
                    fallback_title=cached_docx.stem,
                )
                ext_cnt = article.get("extracted_doc_images", 0)
                if ext_cnt > 0:
                    push_log(f"已从 Word 文档原样提取出 {ext_cnt} 张内嵌图片（保留原始比例）并自动挂载封面与正文！")
                else:
                    push_log("该 Word 文档内未检测到内嵌图片。")
            else:
                push_log("正在免 API 解析文本标题、小节排版并清理外链引用角标...")
                article = parse_text_direct_to_article(req.raw_text)

            has_any_doc_img = bool(article.get("extracted_doc_images", 0) > 0)
            if not has_any_doc_img and req.auto_fill_missing_images and req.image_count > 0:
                desired_inline = max(1, req.image_count - 1) if req.image_count >= 2 else 1
                for i, sec in enumerate(article["sections"]):
                    sec["need_image"] = i < desired_inline
                push_log(f"原文档无内嵌图片，正在使用免 Key 生图通道自动补充 {req.image_count} 张配图...")
                article = await populate_article_images(job_id, article, images_dir, settings)
                push_log("免 Key 封面与插图补充完成！")

        # 分支 B：调用大模型 API 深度改写模式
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
            if cached_docx is not None and req.use_doc_images:
                reused_cnt = _attach_docx_images_onto_rewritten_article(
                    cached_docx.read_bytes(), job_id, images_dir, article
                )
                if reused_cnt > 0:
                    push_log(f"已将原 Word 文档中的 {reused_cnt} 张内嵌图片挂载至改写后的正文中！")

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
    if req.account_id not in ("account_1", "account_2"):
        raise HTTPException(status_code=400, detail="无效账号标识")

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
    push_log(f"双号发布工作台服务启动中，请在浏览器访问：{url}")
    if os.environ.get("NO_AUTO_BROWSER") != "1":
        threading.Timer(1.2, lambda: webbrowser.open(url)).start()
    uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main()
