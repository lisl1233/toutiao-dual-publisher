import asyncio
import json
import random
import re
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

from core.config import DATA_DIR
from core.toutiao_publisher import (
    _is_truly_logged_in,
    _launch_toutiao_context,
    _save_verified_session,
)

ANALYTICS_FILE = DATA_DIR / "analytics.json"

TOUTIAO_DASHBOARD_URL = "https://mp.toutiao.com/profile_v4/index"
TOUTIAO_CONTENT_MANAGE_URL = "https://mp.toutiao.com/profile_v4/manage/content/all"


def load_analytics_store() -> Dict[str, Any]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    if not ANALYTICS_FILE.exists():
        return {"accounts": {}}
    try:
        data = json.loads(ANALYTICS_FILE.read_text(encoding="utf-8"))
        if isinstance(data, dict) and isinstance(data.get("accounts"), dict):
            return data
    except Exception:
        pass
    return {"accounts": {}}


def save_analytics_store(store: Dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ANALYTICS_FILE.write_text(
        json.dumps(store, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def parse_cn_metric_to_float(raw_val: Any) -> Optional[float]:
    """将头条后台各种数字展示格式（如 '1,280'、'2.4万'、'¥18.56'、'0.00'、'--'）解析为浮点数。"""
    if raw_val is None:
        return None
    if isinstance(raw_val, (int, float)):
        return float(raw_val)
    s = str(raw_val).strip()
    if not s or s in ("--", "-", "暂无", "暂无数据", "未开通"):
        return 0.0
    s = s.replace(",", "").replace("，", "").replace("¥", "").replace("￥", "").replace("元", "").strip()
    m = re.match(r"^([+-]?\d+(?:\.\d+)?)\s*([万亿wWkK]?)$", s)
    if not m:
        return None
    num = float(m.group(1))
    unit = m.group(2)
    if unit in ("万", "w", "W"):
        num *= 10000.0
    elif unit == "亿":
        num *= 100000000.0
    elif unit in ("k", "K"):
        num *= 1000.0
    return num


def format_count_display(val: float) -> str:
    if val >= 100000000:
        return f"{val / 100000000:.2f}亿"
    if val >= 10000:
        return f"{val / 10000:.2f}万"
    return f"{int(round(val)):,}"


DOM_METRICS_EXTRACTOR_JS = r"""
() => {
  const pairs = {};
  const valuePattern = /^([¥￥]?\s*[+-]?\d[\d,]*(?:\.\d+)?\s*[万亿wWkK元]?|--)$/;

  const recordPair = (rawLabel, rawVal) => {
    if (!rawLabel || rawVal === null || rawVal === undefined) return;
    const cleanLabel = rawLabel.replace(/\s+/g, '').replace(/[:：]/g, '');
    const cleanVal = String(rawVal).trim();
    if (cleanLabel.length >= 2 && cleanLabel.length <= 20 && valuePattern.test(cleanVal)) {
      if (!(cleanLabel in pairs) || pairs[cleanLabel] === '--' || pairs[cleanLabel] === '0') {
        pairs[cleanLabel] = cleanVal;
      }
    }
  };

  // 1. 优先扫描字节 ArcoDesign / ByteDesign 统计数值组件
  const statBoxes = document.querySelectorAll(
    '[class*="statistic"], [class*="data-card"], [class*="overview-item"], [class*="metric-item"], [class*="income-card"], [class*="card-item"]'
  );
  for (const box of statBoxes) {
    if (!box.offsetParent) continue;
    const titleEl = box.querySelector('[class*="title"], [class*="label"], [class*="name"], dt');
    const valEl = box.querySelector('[class*="value"], [class*="num"], [class*="count"], [class*="amount"], dd');
    if (titleEl && valEl) {
      recordPair(titleEl.textContent || '', valEl.textContent || '');
    }
  }

  // 2. 通用扫描所有紧凑的 2~5 行指标卡片节点
  const nodes = document.querySelectorAll('div, li, dl, section, a');
  for (const el of nodes) {
    if (!el.offsetParent) continue;
    if (el.children.length > 8) continue;
    const rawLines = (el.innerText || '')
      .split(/\n+/)
      .map(s => s.trim())
      .filter(Boolean);
    if (rawLines.length < 2 || rawLines.length > 5) continue;

    let labelLine = null;
    let valLine = null;
    for (const ln of rawLines) {
      if (valuePattern.test(ln)) {
        if (valLine === null) valLine = ln;
      } else if (/[\u4e00-\u9fa5]{2,}/.test(ln) && ln.length <= 22 && !ln.includes('较前一日') && !ln.includes('同比')) {
        if (labelLine === null) labelLine = ln;
      }
    }
    if (labelLine && valLine !== null) {
      recordPair(labelLine, valLine);
    }
  }
  return pairs;
}
"""

DOM_RECENT_ARTICLES_JS = r"""
() => {
  const articles = [];
  const seenTitles = new Set();
  const cards = document.querySelectorAll(
    '.article-card, [class*="article-card"], [class*="content-card"], [class*="item-wrap"], tr'
  );

  for (const card of cards) {
    if (!card.offsetParent) continue;
    const text = (card.innerText || '').trim();
    if (text.length < 12 || text.length > 800) continue;

    const titleEl = card.querySelector('a[class*="title"], [class*="title"] a, .title, h3, h4');
    if (!titleEl) continue;
    const title = (titleEl.textContent || '').trim();
    if (!title || title.length < 4 || seenTitles.has(title)) continue;

    const grabMetric = (regexList) => {
      for (const rx of regexList) {
        const m = text.match(rx);
        if (m && m[1]) return m[1].trim();
      }
      return "0";
    };

    const impressions = grabMetric([
      /展现[量数]?\s*[:：]?\s*(\d[\d,.]*[万亿]?)/,
      /(\d[\d,.]*[万亿]?)\s*展现/
    ]);
    const views = grabMetric([
      /(?:阅读|播放|浏览)[量数]?\s*[:：]?\s*(\d[\d,.]*[万亿]?)/,
      /(\d[\d,.]*[万亿]?)\s*(?:阅读|播放|次阅读|次播放)/
    ]);
    const likes = grabMetric([
      /(?:点赞|赞)[量数]?\s*[:：]?\s*(\d[\d,.]*[万亿]?)/,
      /(\d[\d,.]*[万亿]?)\s*(?:赞|点赞)/
    ]);
    const comments = grabMetric([
      /评论[量数]?\s*[:：]?\s*(\d[\d,.]*[万亿]?)/,
      /(\d[\d,.]*[万亿]?)\s*评论/
    ]);

    seenTitles.add(title);
    articles.push({
      title: title.slice(0, 42),
      impressions,
      views,
      likes,
      comments
    });
    if (articles.length >= 8) break;
  }
  return articles;
}
"""


def _extract_from_xhr_payloads(payloads: List[Dict[str, Any]]) -> Dict[str, float]:
    found: Dict[str, float] = {}

    KEY_MAPPING = {
        "fans_count": "fans",
        "total_fans": "fans",
        "follower_count": "fans",
        "yesterday_read_count": "views_yesterday",
        "yesterday_play_count": "views_yesterday",
        "total_read_count": "views_total",
        "read_count": "views_recent",
        "go_detail_count": "views_recent",
        "impression_count": "impressions_recent",
        "show_count": "impressions_recent",
        "digg_count": "likes_recent",
        "like_count": "likes_recent",
        "total_digg_count": "likes_total",
        "yesterday_digg_count": "likes_yesterday",
        "yesterday_income": "income_yesterday",
        "last_day_income": "income_yesterday",
        "month_income": "income_recent",
        "recent_income": "income_recent",
        "seven_day_income": "income_recent",
        "total_income": "income_cumulative",
        "all_income": "income_cumulative",
        "sum_income": "income_cumulative",
        "balance": "withdrawable",
    }

    def walk(obj: Any, depth: int = 0) -> None:
        if depth > 6:
            return
        if isinstance(obj, dict):
            for k, v in obj.items():
                k_low = str(k).lower()
                if k_low in KEY_MAPPING and isinstance(v, (int, float, str)):
                    parsed = parse_cn_metric_to_float(v)
                    if parsed is not None and parsed >= 0:
                        dest_key = KEY_MAPPING[k_low]
                        if dest_key not in found or (found[dest_key] == 0 and parsed > 0):
                            found[dest_key] = parsed
                elif isinstance(v, (dict, list)):
                    walk(v, depth + 1)
        elif isinstance(obj, list):
            for item in obj[:25]:
                walk(item, depth + 1)

    for p in payloads:
        walk(p, 0)
    return found


def _match_dom_pair(
    dom_pairs: Dict[str, str],
    include_keywords: Tuple[str, ...],
    exclude_keywords: Tuple[str, ...] = (),
) -> Optional[Tuple[str, float]]:
    for label, raw_val in dom_pairs.items():
        if any(ex in label for ex in exclude_keywords):
            continue
        if any(inc in label for inc in include_keywords):
            num = parse_cn_metric_to_float(raw_val)
            if num is not None:
                return label, num
    return None


async def _click_menu_if_visible(page: Any, texts: List[str]) -> bool:
    for t in texts:
        try:
            loc = page.locator(f"a:has-text('{t}'), span:has-text('{t}'), li:has-text('{t}')").first
            if await loc.is_visible(timeout=700):
                await loc.click(timeout=1500)
                await asyncio.sleep(random.uniform(2.0, 2.8))
                return True
        except Exception:
            continue
    return False


async def fetch_account_analytics(
    account_id: str,
    settings: Dict[str, Any],
    log_fn: Optional[Callable[[str], None]] = None,
) -> Dict[str, Any]:
    from playwright.async_api import async_playwright

    def log(msg: str) -> None:
        if log_fn:
            log_fn(msg)

    acc_cfg = settings.get("accounts", {}).get(account_id, {})
    acc_name = acc_cfg.get("name", account_id)
    log(f"正在打开【{acc_name}】创作者后台同步阅读、点赞与收益数据...")

    xhr_json_list: List[Dict[str, Any]] = []
    merged_dom_pairs: Dict[str, str] = {}
    recent_articles: List[Dict[str, Any]] = []
    detected_username = ""

    async with async_playwright() as p:
        ctx = await _launch_toutiao_context(p, account_id, settings, log_fn=log)
        try:
            page = ctx.pages[0] if ctx.pages else await ctx.new_page()

            async def handle_response(resp: Any) -> None:
                try:
                    if "toutiao.com" not in resp.url or resp.status != 200:
                        return
                    ct = (resp.headers.get("content-type") or "").lower()
                    if "json" not in ct:
                        return
                    if any(
                        kw in resp.url.lower()
                        for kw in ("stat", "income", "profit", "overview", "data", "fans", "settlement", "wallet", "article")
                    ):
                        body = await resp.json()
                        if isinstance(body, dict):
                            xhr_json_list.append(body)
                except Exception:
                    pass

            page.on("response", handle_response)

            await page.goto(TOUTIAO_DASHBOARD_URL, wait_until="domcontentloaded", timeout=45000)
            await asyncio.sleep(random.uniform(2.8, 3.6))

            ok, uname = await _is_truly_logged_in(ctx, page)
            if not ok:
                raise RuntimeError(f"【{acc_name}】尚未登录或 Cookie 已过期，请先点击账号卡片上的「扫码登录 / 更新」。")

            detected_username = uname
            _save_verified_session(account_id, uname)

            home_pairs = await page.evaluate(DOM_METRICS_EXTRACTOR_JS)
            if isinstance(home_pairs, dict):
                merged_dom_pairs.update(home_pairs)

            await _click_menu_if_visible(page, ["数据"])
            if await _click_menu_if_visible(page, ["收益数据", "创作收益", "收益分析", "结算中心"]):
                log(f"正在读取【{acc_name}】近期收益与累计收益明细...")
                inc_pairs = await page.evaluate(DOM_METRICS_EXTRACTOR_JS)
                if isinstance(inc_pairs, dict):
                    merged_dom_pairs.update(inc_pairs)

            if await _click_menu_if_visible(page, ["核心数据", "作品数据", "账号数据"]):
                log(f"正在读取【{acc_name}】浏览量与点赞互动统计...")
                stat_pairs = await page.evaluate(DOM_METRICS_EXTRACTOR_JS)
                if isinstance(stat_pairs, dict):
                    merged_dom_pairs.update(stat_pairs)

            log(f"正在抓取【{acc_name}】近期发布文章表现列表...")
            await page.goto(TOUTIAO_CONTENT_MANAGE_URL, wait_until="domcontentloaded", timeout=40000)
            await asyncio.sleep(random.uniform(2.4, 3.2))
            arts = await page.evaluate(DOM_RECENT_ARTICLES_JS)
            if isinstance(arts, list):
                recent_articles = arts

        finally:
            try:
                await ctx.close()
            except Exception:
                pass

    xhr_metrics = _extract_from_xhr_payloads(xhr_json_list)

    sum_article_views = sum(parse_cn_metric_to_float(a.get("views")) or 0.0 for a in recent_articles)
    sum_article_likes = sum(parse_cn_metric_to_float(a.get("likes")) or 0.0 for a in recent_articles)
    sum_article_imps = sum(parse_cn_metric_to_float(a.get("impressions")) or 0.0 for a in recent_articles)

    fans_m = _match_dom_pair(merged_dom_pairs, ("粉丝数", "总粉丝", "粉丝总量", "粉丝"), ("净增", "新增"))
    fans_val = fans_m[1] if fans_m else xhr_metrics.get("fans", 0.0)

    views_yest_m = _match_dom_pair(
        merged_dom_pairs,
        ("昨日阅读", "昨日播放", "昨日浏览", "阅读(播放)量", "阅读量", "播放量"),
        ("总阅读", "累计阅读"),
    )
    views_total_m = _match_dom_pair(
        merged_dom_pairs,
        ("总阅读", "累计阅读", "总播放", "近30日阅读", "近7日阅读"),
    )
    imps_m = _match_dom_pair(merged_dom_pairs, ("展现量", "昨日展现", "总展现"))

    views_yesterday = views_yest_m[1] if views_yest_m else xhr_metrics.get("views_yesterday", 0.0)
    views_total = (
        views_total_m[1]
        if views_total_m
        else max(xhr_metrics.get("views_total", 0.0), xhr_metrics.get("views_recent", 0.0), sum_article_views, views_yesterday)
    )
    impressions_val = imps_m[1] if imps_m else max(xhr_metrics.get("impressions_recent", 0.0), sum_article_imps)

    likes_m = _match_dom_pair(merged_dom_pairs, ("点赞", "获赞", "总获赞", "昨日点赞", "赞"))
    likes_val = (
        likes_m[1]
        if likes_m
        else max(xhr_metrics.get("likes_total", 0.0), xhr_metrics.get("likes_recent", 0.0), sum_article_likes)
    )

    inc_yest_m = _match_dom_pair(merged_dom_pairs, ("昨日收益", "昨日创作收益", "今日预估"))
    inc_recent_m = _match_dom_pair(merged_dom_pairs, ("近7日收益", "近30日收益", "本月收益", "近期收益"))
    inc_cum_m = _match_dom_pair(merged_dom_pairs, ("累计收益", "总收益", "历史总收益", "累计创作收益"))
    withdraw_m = _match_dom_pair(merged_dom_pairs, ("可提现", "账户余额", "待提现"))

    income_yesterday = inc_yest_m[1] if inc_yest_m else xhr_metrics.get("income_yesterday", 0.0)
    income_recent = (
        inc_recent_m[1]
        if inc_recent_m
        else max(xhr_metrics.get("income_recent", 0.0), income_yesterday)
    )
    income_cumulative = (
        inc_cum_m[1]
        if inc_cum_m
        else max(xhr_metrics.get("income_cumulative", 0.0), income_recent, income_yesterday)
    )
    withdrawable = withdraw_m[1] if withdraw_m else xhr_metrics.get("withdrawable", 0.0)

    today_key = time.strftime("%Y-%m-%d")
    now_str = time.strftime("%Y-%m-%d %H:%M:%S")

    snapshot = {
        "account_id": account_id,
        "account_name": acc_name,
        "username": detected_username,
        "fans": fans_val,
        "impressions": impressions_val,
        "views_yesterday": views_yesterday,
        "views_total": views_total,
        "likes": likes_val,
        "income_yesterday": round(float(income_yesterday), 2),
        "income_recent": round(float(income_recent), 2),
        "income_cumulative": round(float(income_cumulative), 2),
        "withdrawable": round(float(withdrawable), 2),
        "raw_cards": merged_dom_pairs,
        "recent_articles": recent_articles,
        "updated_at": now_str,
    }

    store = load_analytics_store()
    prev_entry = store["accounts"].get(account_id, {})
    history: Dict[str, Any] = prev_entry.get("daily_history", {}) if isinstance(prev_entry, dict) else {}
    history[today_key] = {
        "date": today_key,
        "views_yesterday": views_yesterday,
        "views_total": views_total,
        "likes": likes_val,
        "income_yesterday": round(float(income_yesterday), 2),
        "income_recent": round(float(income_recent), 2),
        "income_cumulative": round(float(income_cumulative), 2),
    }
    if len(history) > 90:
        for old_k in sorted(history.keys())[:-90]:
            history.pop(old_k, None)

    snapshot["daily_history"] = history
    store["accounts"][account_id] = snapshot
    save_analytics_store(store)

    log(
        f"【{acc_name}】数据同步完成：阅读 {format_count_display(views_total)} ｜ 点赞 {format_count_display(likes_val)} ｜ "
        f"昨日收益 ¥{snapshot['income_yesterday']:.2f} ｜ 累计收益 ¥{snapshot['income_cumulative']:.2f}"
    )
    return snapshot
