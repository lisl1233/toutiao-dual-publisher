import json
import re
from typing import Any, Dict, List, Optional
import httpx


SYSTEM_INSTRUCTION = """你是一位资深的今日头条爆款深度图文主编。
你的任务是将用户提供的「Gemini Deep Research 深度调研报告」彻底重塑为一篇适合在今日头条发布的优质原创图文。

必须严格遵守以下头条平台创作铁律：
1. 【去学术化与去外链】：彻底剥离原报告中的参考文献列表、英文网址链接、角标（如 [1]、[Source]）以及生硬的学术报告目录腔（禁止使用“摘要”、“引言”、“综述”、“参考文献”等词）。正文与小标题中绝对不能出现任何 http/https 网址或外部平台引流字样。
2. 【头条高完读率节奏】：
   - 开篇前 150 字直接抛出一针见血的反常识结论、核心数据冲击或具体痛点场景，迅速留住读者，绝不铺垫废话。
   - 正文分为 3 到 4 个逻辑递进的小节，每小节配一个有信息量、吸引往下看的小标题（8-16字）。
   - 手机阅读友好：每个自然段严格控制在 70-140 字之间，多用短句；关键结论或核心数字可用 **加粗** 突出（每小节最多 1-2 处加粗，不要满篇加粗）。
3. 【100% 事实与数据锚定】：严禁捏造原调研文档中没有的数据、机构名称或事实。必须把原报告里最有价值的真实数据、案例对比与核心洞察用通俗鲜活的中文讲透。
4. 【双号独立人设适配】：严格按照当前指定头条号的「赛道定位」与「文风人设要求」组织语言与切入视角。
5. 【配图规划】：为重点小节生成对应的英文视觉画面描述（image_prompt_en，要求 16:9 横版构图、写实商业/纪实/科技编辑风摄影或插画、画面干净、绝对不含任何文字字母或水印：clean editorial photography, 16:9, no text, no letters, no watermark）。

你必须且只能输出合法的 JSON 对象，结构如下（不要包裹额外解释文字）：
{
  "title": "主标题（严格控制在 18-28 个汉字，有强烈信息增量或悬念对比，符合头条推荐调性，不低俗夸大）",
  "backup_titles": [
    "备选标题 1（18-28 个汉字，不同切入角度）",
    "备选标题 2（18-28 个汉字，数据或痛点切入）"
  ],
  "summary": "一句话导读摘要（50-90 字，提炼全文核心价值）",
  "tags": ["话题标签1", "话题标签2", "话题标签3"],
  "cover_prompt_en": "16:9 editorial cover image prompt in English, high visual impact, clean composition, text-free, no labels, no watermarks",
  "cover_caption_zh": "封面画面中文简述",
  "sections": [
    {
      "heading": "第一节小标题（开篇导语节可留空字符串，后续小节必填）",
      "paragraphs": [
        "第一段正文内容...",
        "第二段正文内容..."
      ],
      "need_image": true,
      "image_prompt_en": "16:9 inline illustration/photo prompt in English matching this section, clean composition, text-free, no labels, no watermarks",
      "image_caption_zh": "该配图对应的中文主题词（4-10字）"
    }
  ]
}
"""


def _strip_urls_and_citations(text: str) -> str:
    text = re.sub(r"https?://\S+", "", text)
    text = re.sub(r"\[\d+(?:,\s*\d+)*\]", "", text)
    text = re.sub(r"【\d+†[^】]*】", "", text)
    return text.strip()


def _extract_json_object(raw: str) -> Dict[str, Any]:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        match = re.search(r"\{[\s\S]*\}", cleaned)
        if match:
            return json.loads(match.group(0))
        raise ValueError("大模型返回内容未能解析为有效 JSON，请重试或切换模型。")


def _build_client_kwargs(settings: Dict[str, Any], timeout_sec: float = 180.0) -> Dict[str, Any]:
    kwargs: Dict[str, Any] = {"timeout": httpx.Timeout(timeout_sec, connect=20.0)}
    proxy_url = (settings.get("proxy_url") or "").strip()
    if proxy_url:
        kwargs["proxy"] = proxy_url
    return kwargs


async def _call_gemini(prompt: str, settings: Dict[str, Any]) -> str:
    api_key = (settings.get("gemini_api_key") or "").strip()
    if not api_key:
        raise ValueError("尚未配置 Gemini API Key，请点击右上角「全局与模型设置」填入 API Key（或切换为 DeepSeek 等兼容接口）。")
    model = (settings.get("gemini_model") or "gemini-2.5-pro").strip()
    url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

    payload = {
        "systemInstruction": {"parts": [{"text": SYSTEM_INSTRUCTION}]},
        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
        "generationConfig": {
            "temperature": 0.65,
            "responseMimeType": "application/json",
        },
    }

    async with httpx.AsyncClient(**_build_client_kwargs(settings)) as client:
        resp = await client.post(url, params={"key": api_key}, json=payload)
        if resp.status_code >= 400:
            detail = resp.text[:400]
            raise RuntimeError(f"Gemini 接口返回错误 ({resp.status_code}): {detail}")
        data = resp.json()

    candidates = data.get("candidates") or []
    if not candidates:
        raise RuntimeError(f"Gemini 未返回候选结果: {json.dumps(data, ensure_ascii=False)[:300]}")
    parts = candidates[0].get("content", {}).get("parts", [])
    text_out = "".join(p.get("text", "") for p in parts)
    if not text_out.strip():
        raise RuntimeError("Gemini 返回了空文本，请检查输入文档或配额状态。")
    return text_out


async def _call_openai_compatible(prompt: str, settings: Dict[str, Any]) -> str:
    base_url = (settings.get("openai_base_url") or "https://api.deepseek.com/v1").strip().rstrip("/")
    api_key = (settings.get("openai_api_key") or "").strip()
    model = (settings.get("openai_model") or "deepseek-chat").strip()
    if not api_key:
        raise ValueError("尚未配置兼容接口 API Key，请在右上角「全局与模型设置」中填写。")

    url = f"{base_url}/chat/completions"
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    payload = {
        "model": model,
        "messages": [
            {"role": "system", "content": SYSTEM_INSTRUCTION},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.65,
        "response_format": {"type": "json_object"},
    }

    async with httpx.AsyncClient(**_build_client_kwargs(settings)) as client:
        resp = await client.post(url, headers=headers, json=payload)
        if resp.status_code >= 400:
            # Retry once without response_format in case relay doesn't support json_object
            payload.pop("response_format", None)
            resp = await client.post(url, headers=headers, json=payload)
            if resp.status_code >= 400:
                raise RuntimeError(f"模型接口调用失败 ({resp.status_code}): {resp.text[:400]}")
        data = resp.json()

    choices = data.get("choices") or []
    if not choices:
        raise RuntimeError("模型接口未返回有效 choices。")
    return choices[0].get("message", {}).get("content", "")


async def rewrite_research_for_account(
    raw_document: str,
    account: Dict[str, Any],
    settings: Dict[str, Any],
    word_range: str = "1600-2400",
    image_count: int = 3,
    extra_note: str = "",
) -> Dict[str, Any]:
    if len(raw_document.strip()) < 50:
        raise ValueError("输入的调研文档内容太短（不足 50 字），请粘贴完整的 Deep Research 报告或拖入文件。")

    # Cap input to ~45,000 chars so massive reports never blow token limits
    trimmed_doc = raw_document[:45000]
    inline_target = max(1, image_count - 1) if image_count >= 2 else image_count

    user_prompt = f"""请将下方提供的 Gemini Deep Research 调查文档，改写为一篇专供【{account.get('name', '目标头条号')}】发布的今日头条深度图文。

【当前投递账号画像】
- 账号名称：{account.get('name', '')}
- 所属赛道：{account.get('niche', '')}
- 专属文风与人设要求：{account.get('persona_prompt', '')}

【本篇改写规格】
- 目标正文字数：{word_range} 字左右
- 配图数量要求：除 1 张封面图（cover_prompt_en）外，请在 sections 中挑选最核心的 {inline_target} 个小节设置 `"need_image": true` 并提供精准的英文视觉画面描述（image_prompt_en），其余小节设为 `"need_image": false`。
{f'- 作者额外叮嘱：{extra_note.strip()}' if extra_note.strip() else ''}

【原始 Deep Research 调研文档内容】
\"\"\"
{trimmed_doc}
\"\"\"
"""

    provider = settings.get("llm_provider", "gemini")
    if provider == "openai_compatible":
        raw_resp = await _call_openai_compatible(user_prompt, settings)
    else:
        raw_resp = await _call_gemini(user_prompt, settings)

    parsed = _extract_json_object(raw_resp)
    return normalize_article_payload(parsed, image_count=image_count)


def normalize_article_payload(data: Dict[str, Any], image_count: int = 3) -> Dict[str, Any]:
    title = _strip_urls_and_citations(str(data.get("title") or "深度调研解读：行业格局背后的关键信号"))
    # Toutiao title limit is 2-30 characters
    if len(title) > 30:
        title = title[:30]

    backup_titles: List[str] = []
    for bt in data.get("backup_titles") or []:
        cleaned_bt = _strip_urls_and_citations(str(bt))[:30]
        if cleaned_bt:
            backup_titles.append(cleaned_bt)

    sections_in = data.get("sections") or []
    normalized_sections: List[Dict[str, Any]] = []
    for idx, sec in enumerate(sections_in):
        heading = _strip_urls_and_citations(str(sec.get("heading") or ""))
        raw_paras = sec.get("paragraphs") or []
        if isinstance(raw_paras, str):
            raw_paras = [p.strip() for p in raw_paras.split("\n") if p.strip()]
        paras = [_strip_urls_and_citations(str(p)) for p in raw_paras if str(p).strip()]
        if not paras and not heading:
            continue
        normalized_sections.append(
            {
                "index": idx,
                "heading": heading,
                "paragraphs": paras,
                "need_image": bool(sec.get("need_image", False)),
                "image_prompt_en": str(
                    sec.get("image_prompt_en")
                    or "Clean editorial photography, modern industry insight, 16:9 aspect ratio, natural lighting, text-free, no watermark"
                ),
                "image_caption_zh": _strip_urls_and_citations(str(sec.get("image_caption_zh") or heading or f"正文插图 {idx + 1}")),
                "image_url": "",
                "image_local_path": "",
            }
        )

    # Ensure exact desired number of inline image slots when auto_images > 0
    if image_count > 0 and normalized_sections:
        desired_inline = max(1, image_count - 1) if image_count >= 2 else 1
        flagged = [s for s in normalized_sections if s["need_image"]]
        if len(flagged) < desired_inline:
            for s in normalized_sections:
                if not s["need_image"]:
                    s["need_image"] = True
                    if sum(1 for x in normalized_sections if x["need_image"]) >= desired_inline:
                        break
        elif len(flagged) > desired_inline:
            kept = 0
            for s in normalized_sections:
                if s["need_image"]:
                    if kept < desired_inline:
                        kept += 1
                    else:
                        s["need_image"] = False

    total_chars = sum(len(s["heading"]) + sum(len(p) for p in s["paragraphs"]) for s in normalized_sections)

    return {
        "title": title,
        "backup_titles": backup_titles[:3],
        "summary": _strip_urls_and_citations(str(data.get("summary") or "")),
        "tags": [str(t).strip("# ") for t in (data.get("tags") or [])[:5] if str(t).strip()],
        "cover_prompt_en": str(
            data.get("cover_prompt_en")
            or "Clean editorial cover photography, dramatic lighting, 16:9 widescreen, high detail, text-free, no labels, no watermarks"
        ),
        "cover_caption_zh": _strip_urls_and_citations(str(data.get("cover_caption_zh") or "头条封面主图")),
        "cover_image_url": "",
        "cover_local_path": "",
        "sections": normalized_sections,
        "word_count": total_chars,
    }
