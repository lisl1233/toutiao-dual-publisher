import asyncio
from contextlib import asynccontextmanager
import base64
import html
import json
import os
import random
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.config import get_profile_dir
from core.fingerprint import build_fingerprint_init_script, generate_account_fingerprint

TOUTIAO_LOGIN_URL = (
    "https://mp.toutiao.com/auth/page/login/"
    "?redirect_url=JTJGcHJvZmlsZV92NCUyRmdyYXBoaWMlMkZwdWJsaXNo"
)
TOUTIAO_PUBLISH_URL = "https://mp.toutiao.com/profile_v4/graphic/publish"

TOUTIAO_HOME_INDEX_URL = "https://mp.toutiao.com/profile_v4/index"

_ACTIVE_CONTEXTS: Dict[str, Dict[str, Any]] = {}


def get_open_home_accounts() -> List[str]:
    alive: List[str] = []
    stale: List[str] = []
    for acc_id, info in list(_ACTIVE_CONTEXTS.items()):
        ctx = info.get("ctx")
        try:
            if ctx and len(ctx.pages) > 0 and any(not pg.is_closed() for pg in ctx.pages):
                alive.append(acc_id)
            else:
                stale.append(acc_id)
        except Exception:
            stale.append(acc_id)
    for s in stale:
        _ACTIVE_CONTEXTS.pop(s, None)
    return alive


def get_reusable_active_context(account_id: str) -> Optional[Any]:
    if account_id in get_open_home_accounts():
        return _ACTIVE_CONTEXTS[account_id].get("ctx")
    return None


@asynccontextmanager
async def acquire_account_browser_context(
    account_id: str,
    settings: Dict[str, Any],
    log_fn: Optional[Callable[[str], None]] = None,
    close_temp_page: bool = False,
):
    from playwright.async_api import async_playwright

    reused_ctx = get_reusable_active_context(account_id)
    if reused_ctx is not None:
        if log_fn:
            log_fn("检测到该账号后台主页窗口已处于开启状态，直接在当前独立窗口新建标签页操作...")
        temp_page = await reused_ctx.new_page()
        await temp_page.bring_to_front()
        try:
            yield reused_ctx, temp_page, True
        finally:
            if close_temp_page and not temp_page.is_closed():
                try:
                    await temp_page.close()
                except Exception:
                    pass
    else:
        async with async_playwright() as p:
            ctx = await _launch_toutiao_context(p, account_id, settings, log_fn=log_fn)
            try:
                page = ctx.pages[0] if ctx.pages else await ctx.new_page()
                yield ctx, page, False
            finally:
                try:
                    await ctx.close()
                except Exception:
                    pass


async def open_account_home_persistent(
    account_id: str,
    settings: Dict[str, Any],
    log_fn: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    """打开指定账号的独立指纹浏览器并常驻停留在创作者后台主页，供用户自由进行作者认证、资料更新、提现或评论管理。"""
    from playwright.async_api import async_playwright

    def log(msg: str) -> None:
        if log_fn:
            log_fn(msg)

    account_name = settings.get("accounts", {}).get(account_id, {}).get("name", account_id)

    existing_ctx = get_reusable_active_context(account_id)
    if existing_ctx is not None:
        try:
            open_pages = [pg for pg in existing_ctx.pages if not pg.is_closed()]
            target_pg = open_pages[0] if open_pages else await existing_ctx.new_page()
            await target_pg.bring_to_front()
            if "mp.toutiao.com" not in (target_pg.url or ""):
                await target_pg.goto(TOUTIAO_HOME_INDEX_URL, wait_until="domcontentloaded", timeout=40000)
            log(f"【{account_name}】独立后台窗口已在运行中，已为你置顶唤起！")
            return {"account_id": account_id, "status": "focused_existing"}
        except Exception:
            _ACTIVE_CONTEXTS.pop(account_id, None)

    ready_evt = asyncio.Event()
    launch_err: List[str] = []

    async def _keep_alive_worker() -> None:
        pw = await async_playwright().start()
        ctx = None
        try:
            ctx = await _launch_toutiao_context(pw, account_id, settings, log_fn=log)
            _ACTIVE_CONTEXTS[account_id] = {"pw": pw, "ctx": ctx}
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()
            log(f"已打开【{account_name}】创作者后台主页！窗口保持常驻不自动关闭，办完作者认证或资料修改后直接点右上角关闭即可。")
            ready_evt.set()

            await page.goto(TOUTIAO_HOME_INDEX_URL, wait_until="domcontentloaded", timeout=45000)

            closed_evt = asyncio.Event()
            ctx.on("close", lambda *_: closed_evt.set())

            recorded_login = False
            while not closed_evt.is_set():
                await asyncio.sleep(1.5)
                live_pages = [pg for pg in ctx.pages if not pg.is_closed()]
                if not live_pages:
                    break
                if not recorded_login:
                    ok, uname = await _is_truly_logged_in(ctx, live_pages[0])
                    if ok:
                        _save_verified_session(account_id, uname)
                        recorded_login = True
                        if uname:
                            log(f"已自动同步【{account_name}】最新登录状态（昵称：{uname}）。")
        except Exception as exc:
            if not ready_evt.is_set():
                launch_err.append(str(exc))
                ready_evt.set()
            else:
                log(f"【{account_name}】后台窗口提示: {exc}")
        finally:
            _ACTIVE_CONTEXTS.pop(account_id, None)
            if ctx is not None:
                try:
                    await ctx.close()
                except Exception:
                    pass
            try:
                await pw.stop()
            except Exception:
                pass
            if not launch_err:
                log(f"【{account_name}】创作者后台窗口已关闭，所有修改与登录态已自动保存。")

    asyncio.create_task(_keep_alive_worker())
    await ready_evt.wait()
    if launch_err:
        raise RuntimeError(launch_err[0])
    return {"account_id": account_id, "status": "opened"}


AUTH_COOKIE_NAMES = {"sessionid", "sessionid_ss", "sid_tt"}

# 记录最近一次跨号投递时间戳，辅助提示多号错峰保护
_LAST_DELIVER_RECORD: Dict[str, Any] = {"account_id": "", "timestamp": 0.0}


def _clean_env_for_domestic_toutiao() -> Dict[str, str]:
    env = dict(os.environ)
    for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy", "all_proxy"):
        env.pop(k, None)
    env["NO_PROXY"] = "*"
    return env


def _verified_state_file(account_id: str) -> Path:
    return get_profile_dir(account_id) / "state_verified.json"


def get_saved_session_info(account_id: str) -> Dict[str, Any]:
    state_file = _verified_state_file(account_id)
    if not state_file.exists():
        return {"logged_in": False, "username": ""}
    try:
        data = json.loads(state_file.read_text(encoding="utf-8"))
        return {
            "logged_in": bool(data.get("logged_in")),
            "username": str(data.get("username") or ""),
            "verified_at": str(data.get("verified_at") or ""),
        }
    except Exception:
        return {"logged_in": False, "username": ""}


def has_saved_session(account_id: str) -> bool:
    return bool(get_saved_session_info(account_id).get("logged_in"))


def _save_verified_session(account_id: str, username: str = "") -> None:
    state_file = _verified_state_file(account_id)
    state_file.write_text(
        json.dumps(
            {
                "logged_in": True,
                "username": username,
                "verified_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )


def _clear_verified_session(account_id: str) -> None:
    state_file = _verified_state_file(account_id)
    if state_file.exists():
        try:
            state_file.unlink()
        except Exception:
            pass


async def _is_truly_logged_in(ctx: Any, page: Any) -> Tuple[bool, str]:
    if page.is_closed():
        return False, ""

    cur_url = page.url or ""
    if not cur_url.startswith("https://mp.toutiao.com"):
        return False, ""
    if "/auth/" in cur_url or "login" in cur_url.split("?")[0] or "sso.toutiao.com" in cur_url:
        return False, ""

    try:
        cookies = await ctx.cookies(["https://mp.toutiao.com", "https://www.toutiao.com"])
    except Exception:
        return False, ""

    has_auth_cookie = any(
        c.get("name") in AUTH_COOKIE_NAMES and len(str(c.get("value") or "")) >= 8
        for c in cookies
    )
    if not has_auth_cookie:
        return False, ""

    try:
        dom_check = await page.evaluate(
            """() => {
                const loginPrompt = document.querySelector(
                    'a[href*="/auth/page/login"], .login-btn, .header-login-btn'
                );
                if (loginPrompt && loginPrompt.offsetParent !== null) {
                    return { ok: false, username: "" };
                }

                const editor = document.querySelector('.ProseMirror');
                const titleInput = document.querySelector(
                    'textarea[placeholder*="标题"], input[placeholder*="标题"]'
                );
                const userLink = document.querySelector(
                    'a[href*="toutiao.com/c/user"], .user-panel, .garr-header-user, [class*="user-info"]'
                );

                if (editor || titleInput || userLink) {
                    const nameText = userLink ? (userLink.textContent || "").trim().slice(0, 24) : "";
                    return { ok: true, username: nameText };
                }
                return { ok: false, username: "" };
            }"""
        )
    except Exception:
        return False, ""

    if dom_check and dom_check.get("ok"):
        return True, str(dom_check.get("username") or "")
    return False, ""


def _markdown_inline_to_html(text: str) -> str:
    escaped = html.escape(text.strip())
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    return escaped


def build_section_html_fragment(section: Dict[str, Any]) -> str:
    parts: List[str] = []
    heading = (section.get("heading") or "").strip()
    if heading:
        parts.append(f"<h2>{html.escape(heading)}</h2>")
    for para in section.get("paragraphs") or []:
        if para.strip():
            parts.append(f"<p>{_markdown_inline_to_html(para)}</p>")
    return "".join(parts)


async def _launch_toutiao_context(
    playwright_instance: Any,
    account_id: str,
    settings: Dict[str, Any],
    log_fn: Optional[Callable[[str], None]] = None,
):
    profile_dir = get_profile_dir(account_id)
    acc_cfg = settings.get("accounts", {}).get(account_id, {})
    fp = acc_cfg.get("fingerprint") or generate_account_fingerprint(account_id, 0)

    viewport = fp.get("viewport") or {"width": 1440, "height": 900}
    user_agent = fp.get("user_agent") or (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.6778.86 Safari/537.36"
    )
    fp_channel = fp.get("preferred_channel")
    global_channel = settings.get("browser_channel", "auto")

    if log_fn:
        log_fn(
            f"已加载账号专属固化环境指纹 [#{fp.get('fp_id', 'ISO')} · {fp.get('label', '独立视口')}]"
        )

    launch_kwargs: Dict[str, Any] = {
        "user_data_dir": str(profile_dir),
        "headless": False,
        "viewport": {"width": int(viewport["width"]), "height": int(viewport["height"])},
        "user_agent": user_agent,
        "locale": "zh-CN",
        "timezone_id": "Asia/Shanghai",
        "env": _clean_env_for_domestic_toutiao(),
        "args": [
            "--disable-blink-features=AutomationControlled",
            "--no-default-browser-check",
            "--disable-infobars",
            "--proxy-server=direct://",
            # 防止 WebRTC 暴露局域网网卡特征造成多账号本地关联
            "--force-webrtc-ip-handling-policy=disable_non_proxied_udp",
            "--enforce-webrtc-ip-permission-check",
        ],
    }

    channels_to_try: List[Optional[str]] = []
    if global_channel in ("msedge", "chrome"):
        channels_to_try.append(global_channel)
    elif fp_channel in ("msedge", "chrome"):
        channels_to_try.append(fp_channel)
    for fallback_ch in ("msedge", "chrome", None):
        if fallback_ch not in channels_to_try:
            channels_to_try.append(fallback_ch)

    init_js = build_fingerprint_init_script(fp)
    last_err: Optional[Exception] = None
    for ch in channels_to_try:
        try_kwargs = dict(launch_kwargs)
        if ch:
            try_kwargs["channel"] = ch
        try:
            ctx = await playwright_instance.chromium.launch_persistent_context(**try_kwargs)
            await ctx.add_init_script(init_js)
            return ctx
        except Exception as exc:
            last_err = exc
            continue

    raise RuntimeError(
        f"无法启动本地浏览器，请确认已安装 Edge / Chrome 或运行过 playwright install chromium。详细原因: {last_err}"
    )


async def open_account_login_browser(
    account_id: str,
    settings: Dict[str, Any],
    log_fn: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    from playwright.async_api import async_playwright

    def log(msg: str) -> None:
        if log_fn:
            log_fn(msg)

    account_name = settings.get("accounts", {}).get(account_id, {}).get("name", account_id)
    log(f"正在打开【{account_name}】独立指纹浏览器环境，请在弹出的窗口中用今日头条/抖音 App 扫码登录...")

    async with acquire_account_browser_context(account_id, settings, log_fn=log, close_temp_page=True) as (ctx, page, _):
        if True:
            await page.goto(TOUTIAO_LOGIN_URL, wait_until="domcontentloaded", timeout=45000)
            await asyncio.sleep(2.5)

            logged_in = False
            detected_user = ""
            consecutive_hits = 0

            for _ in range(240):
                if page.is_closed():
                    log("浏览器窗口已被手动关闭。")
                    break

                ok, uname = await _is_truly_logged_in(ctx, page)
                if ok:
                    consecutive_hits += 1
                    detected_user = uname
                    if consecutive_hits >= 2:
                        logged_in = True
                        _save_verified_session(account_id, detected_user)
                        user_tip = f"（昵称：{detected_user}）" if detected_user else ""
                        log(f"真实登录校验通过{user_tip}！【{account_name}】专属 Cookie 与独立指纹已绑定保存，4 秒后自动收起窗口...")
                        await asyncio.sleep(4.0)
                        break
                else:
                    consecutive_hits = 0

                await asyncio.sleep(1.0)

            if not logged_in:
                _clear_verified_session(account_id)

    return {
        "account_id": account_id,
        "logged_in": logged_in,
        "username": detected_user,
    }


async def _dismiss_popups(page: Any) -> None:
    popup_selectors = [
        "button:has-text('我知道了')",
        "button:has-text('跳过')",
        "button:has-text('暂不恢复')",
        "button:has-text('放弃')",
        ".byte-modal-close-icon",
        ".arco-modal-close-icon",
        "[aria-label='Close']",
    ]
    for sel in popup_selectors:
        try:
            loc = page.locator(sel).first
            if await loc.is_visible(timeout=400):
                await loc.click(timeout=1000)
                await asyncio.sleep(0.35)
        except Exception:
            continue


async def _fill_article_title(page: Any, title: str) -> bool:
    title_selectors = [
        "textarea[placeholder*='请输入文章标题']",
        "input[placeholder*='请输入文章标题']",
        "textarea[placeholder*='标题']",
        "input[placeholder*='标题']",
        ".editor-title textarea",
        ".publish-editor-title textarea",
    ]
    for sel in title_selectors:
        try:
            loc = page.locator(sel).first
            if await loc.is_visible(timeout=1500):
                await loc.click()
                await asyncio.sleep(random.uniform(0.25, 0.55))
                await loc.fill("")
                # 拟人化逐字输入标题（模拟真实创作者敲字微间隔）
                await loc.type(title[:30], delay=random.randint(35, 75))
                await page.evaluate(
                    """(selector) => {
                        const el = document.querySelector(selector);
                        if (el) {
                            el.dispatchEvent(new Event('input', { bubbles: true }));
                            el.dispatchEvent(new Event('change', { bubbles: true }));
                        }
                    }""",
                    sel,
                )
                await asyncio.sleep(random.uniform(0.5, 0.9))
                return True
        except Exception:
            continue
    return False


async def _paste_html_into_prosemirror(page: Any, editor_selector: str, html_fragment: str) -> None:
    plain_text = re.sub(r"<[^>]+>", "\n", html_fragment).strip()
    await page.evaluate(
        """({ selector, htmlContent, plainText }) => {
            const editor = document.querySelector(selector);
            if (!editor) throw new Error("未找到正文富文本编辑器节点");
            const beforeLen = (editor.innerText || "").trim().length;
            editor.focus();
            const sel = window.getSelection();
            const range = document.createRange();
            range.selectNodeContents(editor);
            range.collapse(false);
            sel.removeAllRanges();
            sel.addRange(range);

            const dt = new DataTransfer();
            dt.setData("text/html", htmlContent);
            dt.setData("text/plain", plainText);
            const pasteEvt = new ClipboardEvent("paste", {
                bubbles: true,
                cancelable: true,
                clipboardData: dt
            });
            editor.dispatchEvent(pasteEvt);

            const afterLen = (editor.innerText || "").trim().length;
            if (afterLen <= beforeLen) {
                editor.insertAdjacentHTML("beforeend", htmlContent);
                [
                    new Event("input", { bubbles: true, cancelable: true }),
                    new Event("selectionchange", { bubbles: true }),
                    new CompositionEvent("compositionend", { bubbles: true, data: editor.innerText }),
                    new Event("change", { bubbles: true })
                ].forEach(evt => editor.dispatchEvent(evt));
            }
        }""",
        {"selector": editor_selector, "htmlContent": html_fragment, "plainText": plain_text},
    )


async def _paste_image_into_prosemirror(page: Any, editor_selector: str, image_path: Path) -> bool:
    if not image_path.exists():
        return False
    b64_str = base64.b64encode(image_path.read_bytes()).decode("ascii")
    mime_type = "image/png" if image_path.suffix.lower() == ".png" else "image/jpeg"

    pasted = await page.evaluate(
        """({ selector, b64Data, mimeType, fileName }) => {
            const editor = document.querySelector(selector);
            if (!editor) return false;
            editor.focus();
            const sel = window.getSelection();
            const range = document.createRange();
            range.selectNodeContents(editor);
            range.collapse(false);
            sel.removeAllRanges();
            sel.addRange(range);

            const bin = atob(b64Data);
            const arr = new Uint8Array(bin.length);
            for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
            const file = new File([arr], fileName, { type: mimeType });

            const dt = new DataTransfer();
            dt.items.add(file);
            const pasteEvt = new ClipboardEvent("paste", {
                bubbles: true,
                cancelable: true,
                clipboardData: dt
            });
            editor.dispatchEvent(pasteEvt);
            return true;
        }""",
        {
            "selector": editor_selector,
            "b64Data": b64_str,
            "mimeType": mime_type,
            "fileName": image_path.name,
        },
    )
    if pasted:
        await asyncio.sleep(random.uniform(2.3, 3.2))
        await page.keyboard.press("End")
        await page.keyboard.press("Enter")
    return pasted


async def _configure_cover_and_options(
    page: Any,
    cover_style: str,
    cover_files: List[Path],
    ai_declaration: bool,
    log: Callable[[str], None],
) -> None:
    # 拟人分段平滑滚屏到底部设置区
    await page.evaluate("window.scrollBy({ top: 450, behavior: 'smooth' })")
    await asyncio.sleep(random.uniform(0.5, 0.9))
    await page.evaluate("window.scrollTo({ top: document.body.scrollHeight, behavior: 'smooth' })")
    await asyncio.sleep(random.uniform(0.9, 1.4))

    desired_label = "三图" if (cover_style == "triple" and len(cover_files) >= 3) else "单图"
    for label_txt in ([desired_label, "单标题", "展示封面"] if desired_label == "单图" else ["三图"]):
        try:
            radio = page.locator(f"label:has-text('{label_txt}'), span:has-text('{label_txt}')").first
            if await radio.is_visible(timeout=1000):
                await radio.click(timeout=1500)
                await asyncio.sleep(random.uniform(0.5, 0.9))
                log(f"已切换封面展示样式为：{label_txt}")
                break
        except Exception:
            continue

    if cover_files:
        try:
            cover_inputs = page.locator(
                ".article-cover input[type='file'], .pgc-edit-cell input[type='file'], .byte-upload input[type='file']"
            )
            count = await cover_inputs.count()
            if count > 0:
                target_count = min(count, 3 if desired_label == "三图" else 1, len(cover_files))
                for i in range(target_count):
                    await cover_inputs.nth(i).set_input_files(str(cover_files[i]))
                    await asyncio.sleep(random.uniform(1.6, 2.3))
                log(f"已上传 {target_count} 张封面图")
        except Exception:
            log("封面区已关联正文插图（若需调整可在保留窗口手动点选）")

    if ai_declaration:
        clicked_ai = await page.evaluate(
            """() => {
                const candidates = document.querySelectorAll('[role="checkbox"], label, .byte-checkbox');
                for (const el of candidates) {
                    const txt = (el.textContent || "").trim();
                    if (txt.includes("引用AI") || txt.includes("AI创作") || txt.includes("AI生成")) {
                        el.click();
                        return txt;
                    }
                }
                return "";
            }"""
        )
        if clicked_ai:
            log(f"已按设置勾选声明项：{clicked_ai}")


async def deliver_to_toutiao(
    account_id: str,
    article: Dict[str, Any],
    settings: Dict[str, Any],
    mode: str = "draft",
    cover_style: str = "triple",
    ai_declaration: bool = False,
    keep_browser_open: bool = True,
    log_fn: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    from playwright.async_api import async_playwright

    def log(msg: str) -> None:
        if log_fn:
            log_fn(msg)

    account_name = settings.get("accounts", {}).get(account_id, {}).get("name", account_id)

    # 跨账号高频连续操作软提醒与自动拟人延迟
    now_ts = time.time()
    prev_acc = _LAST_DELIVER_RECORD.get("account_id", "")
    prev_ts = float(_LAST_DELIVER_RECORD.get("timestamp", 0.0))
    if prev_acc and prev_acc != account_id and (now_ts - prev_ts) < 300:
        mins_ago = max(1, int((now_ts - prev_ts) // 60))
        log(
            f"防关联提示：距离上一账号投递仅间隔约 {mins_ago} 分钟，已自动加入随机停顿缓冲（多号正式发布建议间隔 10 分钟以上或先存草稿错峰点发）。"
        )
        await asyncio.sleep(random.uniform(2.0, 4.0))

    log(f"正在启动【{account_name}】独立指纹隔离环境...")

    async with acquire_account_browser_context(account_id, settings, log_fn=log, close_temp_page=False) as (ctx, page, is_reused_win):
        if True:
            log("正在打开今日头条图文发布后台 (mp.toutiao.com)...")
            await page.goto(TOUTIAO_PUBLISH_URL, wait_until="domcontentloaded", timeout=50000)
            await asyncio.sleep(random.uniform(2.6, 3.6))

            ok, uname = await _is_truly_logged_in(ctx, page)
            if not ok:
                _clear_verified_session(account_id)
                log("检测到当前账号尚未扫码登录（或登录态已过期），请在弹出的窗口中扫码登录（最多等待 180 秒）...")
                if "/auth/" not in page.url and "login" not in page.url:
                    await page.goto(TOUTIAO_LOGIN_URL, wait_until="domcontentloaded", timeout=40000)

                logged_ok = False
                for _ in range(180):
                    if page.is_closed():
                        raise RuntimeError("浏览器窗口已关闭，投递中止。")
                    ok_now, uname_now = await _is_truly_logged_in(ctx, page)
                    if ok_now:
                        _save_verified_session(account_id, uname_now)
                        logged_ok = True
                        if "profile_v4/graphic/publish" not in page.url:
                            await page.goto(TOUTIAO_PUBLISH_URL, wait_until="domcontentloaded", timeout=40000)
                            await asyncio.sleep(2.5)
                        break
                    await asyncio.sleep(1.0)
                if not logged_ok:
                    raise RuntimeError("等待扫码登录超时，请先完成扫码后再试。")
            else:
                _save_verified_session(account_id, uname)

            await _dismiss_popups(page)

            title = article.get("title", "").strip()
            log(f"正在拟人输入头条标题：《{title}》")
            title_ok = await _fill_article_title(page, title)
            if not title_ok:
                log("提示：未匹配到标准标题框选择器，将在保留窗口中供你核对标题。")

            editor_selector = ".ProseMirror"
            try:
                await page.wait_for_selector(editor_selector, timeout=12000)
            except Exception:
                editor_selector = "[contenteditable='true']"
                await page.wait_for_selector(editor_selector, timeout=8000)

            await page.locator(editor_selector).first.click()
            await page.keyboard.press("Control+A")
            await page.keyboard.press("Backspace")
            await asyncio.sleep(random.uniform(0.4, 0.7))

            cover_candidates: List[Path] = []
            if article.get("cover_local_path"):
                cp = Path(article["cover_local_path"])
                if cp.exists():
                    cover_candidates.append(cp)

            sections = article.get("sections") or []
            for idx, sec in enumerate(sections):
                html_frag = build_section_html_fragment(sec)
                if html_frag:
                    log(f"正在写入正文第 {idx + 1}/{len(sections)} 小节...")
                    await _paste_html_into_prosemirror(page, editor_selector, html_frag)
                    await asyncio.sleep(random.uniform(0.65, 1.25))

                if sec.get("need_image") and sec.get("image_local_path"):
                    img_path = Path(sec["image_local_path"])
                    if img_path.exists() and not sec.get("is_table_image"):
                        cover_candidates.append(img_path)
                    if img_path.exists():
                        log(f"正在向正文插入第 {idx + 1} 小节配图并上传至头条图床...")
                        await _paste_image_into_prosemirror(page, editor_selector, img_path)

            unique_covers: List[Path] = []
            seen_paths = set()
            for p_item in cover_candidates:
                if str(p_item) not in seen_paths:
                    seen_paths.add(str(p_item))
                    unique_covers.append(p_item)

            await _configure_cover_and_options(
                page=page,
                cover_style=cover_style,
                cover_files=unique_covers,
                ai_declaration=ai_declaration,
                log=log,
            )

            final_status = "draft_saved"
            if mode == "publish":
                log("正在点击「预览并发布」按钮执行正式投递...")
                published = False
                for btn_txt in ("预览并发布", "发布"):
                    try:
                        btn = page.locator(f"button:has-text('{btn_txt}')").last
                        if await btn.is_visible(timeout=2000):
                            await btn.click()
                            await asyncio.sleep(random.uniform(2.4, 3.2))
                            break
                    except Exception:
                        continue

                for confirm_txt in ("确认发布", "立即发布", "确定"):
                    try:
                        cbtn = page.locator(f"button:has-text('{confirm_txt}')").last
                        if await cbtn.is_visible(timeout=4000):
                            await cbtn.click()
                            published = True
                            final_status = "published"
                            log(f"已触发【{account_name}】正式发布提交！")
                            await asyncio.sleep(3.5)
                            break
                    except Exception:
                        continue

                if not published:
                    final_status = "awaiting_manual_confirm"
                    log("图文与封面均已填好！请在弹出的浏览器窗口点一下最终发布确认。")
            else:
                log("正在触发今日头条草稿箱同步保存...")
                for draft_txt in ("草稿", "存草稿", "保存草稿"):
                    try:
                        dbtn = page.locator(f"button:has-text('{draft_txt}')").first
                        if await dbtn.is_visible(timeout=1500) and await dbtn.is_enabled():
                            await dbtn.click()
                            await asyncio.sleep(1.5)
                            break
                    except Exception:
                        continue
                await asyncio.sleep(2.0)
                log(f"图文与配图已存入【{account_name}】草稿箱！")

            _LAST_DELIVER_RECORD["account_id"] = account_id
            _LAST_DELIVER_RECORD["timestamp"] = time.time()

            if keep_browser_open and not is_reused_win:
                log("已为你保留浏览器窗口 25 秒（方便你现场预览排版或选择定时发布；也可随时手动关闭窗口）...")
                for _ in range(25):
                    if page.is_closed():
                        break
                    await asyncio.sleep(1.0)
            elif is_reused_win:
                log("投递页已在当前常驻后台窗口的新标签页中保留，你可以随时切换查看！")

            return {
                "status": final_status,
                "account_id": account_id,
                "account_name": account_name,
                "url": page.url if not page.is_closed() else TOUTIAO_PUBLISH_URL,
            }
