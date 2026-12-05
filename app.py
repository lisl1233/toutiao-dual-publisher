import asyncio
import json
import os
import sys
import threading
import time
import uuid
import webbrowser
from pathlib import Path
from typing import Any, Dict, List

if sys.platform == "win32":
    asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
import uvicorn

from core.ai_rewriter import rewrite_research_for_account
from core.config import JOBS_DIR, ensure_dirs, load_settings, save_settings
from core.doc_parser import clean_research_noise, parse_uploaded_document
from core.image_provider import (
    _normalize_to_16x9_jpeg,
    generate_single_image,
    populate_article_images,
)
import subprocess
from core.toutiao_publisher import (
    deliver_to_toutiao,
    get_saved_session_info,
    has_saved_session,
    open_account_login_browser,
)

BASE_DIR = Path(__file__).resolve().parent
STATIC_DIR = BASE_DIR / "static"

app = FastAPI(title="今日头条双号 Deep Research 投递工作台", version="1.0.0")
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
    word_range: str = "1600-2400"
    auto_images: bool = True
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
    acc_status = {
        acc_id: has_saved_session(acc_id)
        for acc_id in ("account_1", "account_2")
    }
    return {
        "settings": settings,
        "account_sessions": acc_status,
        "account_session_details": {
            acc_id: get_saved_session_info(acc_id)
            for acc_id in ("account_1", "account_2")
        },
    }


@app.post("/api/settings")
async def update_settings(payload: Dict[str, Any]) -> Dict[str, Any]:
    updated = save_settings(payload)
    push_log("已保存全局配置与双账号赛道设置。")
    return {
        "settings": updated,
        "account_sessions": {
            acc_id: has_saved_session(acc_id)
            for acc_id in ("account_1", "account_2")
        },
    }


@app.get("/api/logs")
async def get_logs(since: int = 0) -> Dict[str, Any]:
    return {
        "logs": LIVE_LOGS[since:],
        "next_index": len(LIVE_LOGS),
    }


@app.post("/api/parse-file")
async def api_parse_file(file: UploadFile = File(...)) -> Dict[str, Any]:
    raw_bytes = await file.read()
    if not raw_bytes:
        raise HTTPException(status_code=400, detail="上传的文件为空")
    try:
        text, stats = parse_uploaded_document(file.filename or "document.txt", raw_bytes)
        push_log(f"成功解析文档《{stats['filename']}》（{stats['doc_type']}，共 {stats['char_count']} 字）")
        return {"text": text, "stats": stats}
    except Exception as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@app.post("/api/accounts/{account_id}/login")
async def api_account_login(account_id: str) -> Dict[str, Any]:
    if account_id not in ("account_1", "account_2"):
        raise HTTPException(status_code=400, detail="无效账号标识")
    settings = load_settings()
    try:
        result = await open_account_login_browser(account_id, settings, log_fn=push_log)
        return result
    except Exception as exc:
        push_log(f"启动登录窗口出错: {exc}")
        raise HTTPException(status_code=500, detail=str(exc))


@app.post("/api/rewrite")
async def api_rewrite(req: RewriteRequest) -> Dict[str, Any]:
    ensure_dirs()
    settings = load_settings()
    account = settings.get("accounts", {}).get(req.account_id)
    if not account:
        raise HTTPException(status_code=400, detail="未找到指定头条号配置")

    cleaned_doc = clean_research_noise(req.raw_text)
    job_id = time.strftime("%Y%m%d_%H%M%S_") + uuid.uuid4().hex[:6]
    job_dir = JOBS_DIR / job_id
    images_dir = job_dir / "images"
    job_dir.mkdir(parents=True, exist_ok=True)

    push_log(f"开始为【{account['name']}（{account['niche']}）】改写 Deep Research 报告（原文 {len(cleaned_doc)} 字）...")
    try:
        img_cnt = req.image_count if req.auto_images else 0
        article = await rewrite_research_for_account(
            raw_document=cleaned_doc,
            account=account,
            settings=settings,
            word_range=req.word_range,
            image_count=img_cnt,
            extra_note=req.extra_note,
        )
        push_log(f"正文改写完成：《{article['title']}》（约 {article['word_count']} 字，共 {len(article['sections'])} 小节）")

        if req.auto_images and img_cnt > 0:
            push_log(f"正在自动生成 16:9 封面主图与正文插图（共 {img_cnt} 张）...")
            article = await populate_article_images(job_id, article, images_dir, settings)
            push_log("封面图与正文插图已全部就绪！你可以在下方预览、修改文字或随时换图。")

        (job_dir / "article.json").write_text(
            json.dumps(article, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return {"job_id": job_id, "account_id": req.account_id, "article": article}
    except Exception as exc:
        push_log(f"改写或配图失败: {exc}")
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
        result = await deliver_to_toutiao(
            account_id=req.account_id,
            article=req.article,
            settings=settings,
            mode=req.mode,
            cover_style=req.cover_style,
            ai_declaration=req.ai_declaration,
            keep_browser_open=req.keep_browser_open,
            log_fn=push_log,
        )
        return result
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
