import base64
import hashlib
import io
from pathlib import Path
from typing import Any, Dict, List, Optional
import urllib.parse
import httpx
from PIL import Image, ImageDraw, ImageFont


USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def _client_kwargs(settings: Dict[str, Any], timeout_sec: float = 45.0) -> Dict[str, Any]:
    kwargs: Dict[str, Any] = {
        "timeout": httpx.Timeout(timeout_sec, connect=12.0),
        "follow_redirects": True,
        "headers": {"User-Agent": USER_AGENT},
    }
    proxy_url = (settings.get("proxy_url") or "").strip()
    if proxy_url:
        kwargs["proxy"] = proxy_url
    return kwargs


def _normalize_to_16x9_jpeg(raw_bytes: bytes, dest_path: Path, width: int = 1280, height: int = 720) -> Path:
    img = Image.open(io.BytesIO(raw_bytes)).convert("RGB")
    target_ratio = width / height
    src_ratio = img.width / img.height
    if src_ratio > target_ratio:
        new_w = int(img.height * target_ratio)
        left = (img.width - new_w) // 2
        img = img.crop((left, 0, left + new_w, img.height))
    elif src_ratio < target_ratio:
        new_h = int(img.width / target_ratio)
        top = (img.height - new_h) // 2
        img = img.crop((0, top, img.width, top + new_h))
    img = img.resize((width, height), Image.Resampling.LANCZOS)
    dest_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest_path, format="JPEG", quality=90)
    return dest_path


async def _try_gemini_imagen(prompt_en: str, settings: Dict[str, Any]) -> Optional[bytes]:
    api_key = (settings.get("gemini_api_key") or "").strip()
    if not api_key:
        return None

    clean_prompt = f"{prompt_en.strip()}, 16:9 widescreen editorial photo, clean composition, text-free, no labels, no watermarks"

    # Attempt 1: Gemini native image generation model
    async with httpx.AsyncClient(**_client_kwargs(settings, timeout_sec=50.0)) as client:
        for model_name in ("gemini-2.0-flash-preview-image-generation", "gemini-2.5-flash-image"):
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model_name}:generateContent"
            payload = {
                "contents": [{"parts": [{"text": clean_prompt}]}],
                "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
            }
            try:
                resp = await client.post(url, params={"key": api_key}, json=payload)
                if resp.status_code == 200:
                    parts = (
                        resp.json()
                        .get("candidates", [{}])[0]
                        .get("content", {})
                        .get("parts", [])
                    )
                    for part in parts:
                        inline = part.get("inlineData") or part.get("inline_data")
                        if inline and inline.get("data"):
                            return base64.b64decode(inline["data"])
            except Exception:
                continue

        # Attempt 2: Imagen predict endpoint
        imagen_url = "https://generativelanguage.googleapis.com/v1beta/models/imagen-3.0-generate-002:predict"
        imagen_payload = {
            "instances": [{"prompt": clean_prompt}],
            "parameters": {"sampleCount": 1, "aspectRatio": "16:9"},
        }
        try:
            resp = await client.post(imagen_url, params={"key": api_key}, json=imagen_payload)
            if resp.status_code == 200:
                preds = resp.json().get("predictions") or []
                if preds and preds[0].get("bytesBase64Encoded"):
                    return base64.b64decode(preds[0]["bytesBase64Encoded"])
        except Exception:
            pass
    return None


async def _try_pollinations_ai(prompt_en: str, seed: int, settings: Dict[str, Any]) -> Optional[bytes]:
    safe_prompt = urllib.parse.quote(
        f"{prompt_en.strip()}, editorial photography, clean composition, no text, no watermark"
    )
    url = f"https://image.pollinations.ai/prompt/{safe_prompt}?width=1280&height=720&seed={seed}&nologo=true&model=flux"
    try:
        async with httpx.AsyncClient(**_client_kwargs(settings, timeout_sec=40.0)) as client:
            resp = await client.get(url)
            if resp.status_code == 200 and len(resp.content) > 8000:
                return resp.content
    except Exception:
        pass
    return None


async def _try_wikimedia_photo(query_text: str, settings: Dict[str, Any]) -> Optional[bytes]:
    api_url = "https://commons.wikimedia.org/w/api.php"
    params = {
        "action": "query",
        "generator": "search",
        "gsrnamespace": "6",
        "gsrsearch": f"{query_text} filetype:bitmap",
        "gsrlimit": "5",
        "prop": "imageinfo",
        "iiprop": "url|size",
        "iiurlwidth": "1280",
        "format": "json",
    }
    try:
        async with httpx.AsyncClient(**_client_kwargs(settings, timeout_sec=25.0)) as client:
            resp = await client.get(api_url, params=params)
            if resp.status_code != 200:
                return None
            pages = resp.json().get("query", {}).get("pages", {})
            for page in pages.values():
                infos = page.get("imageinfo") or []
                if not infos:
                    continue
                info = infos[0]
                if info.get("width", 0) < 640 or info.get("height", 0) < 360:
                    continue
                img_url = info.get("thumburl") or info.get("url")
                if not img_url:
                    continue
                img_resp = await client.get(img_url)
                if img_resp.status_code == 200 and len(img_resp.content) > 5000:
                    return img_resp.content
    except Exception:
        pass
    return None


def _load_cjk_font(size: int) -> ImageFont.FreeTypeFont:
    candidates = [
        "C:/Windows/Fonts/msyhbd.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    ]
    for path in candidates:
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def generate_editorial_card_fallback(caption_zh: str, subtitle_zh: str, dest_path: Path, palette_idx: int = 0) -> Path:
    palettes = [
        ((18, 34, 58), (38, 78, 128), (96, 165, 250)),
        ((24, 42, 38), (42, 92, 78), (110, 231, 183)),
        ((46, 28, 54), (88, 52, 110), (216, 180, 254)),
    ]
    c_dark, c_mid, c_accent = palettes[palette_idx % len(palettes)]
    width, height = 1280, 720
    img = Image.new("RGB", (width, height), c_dark)
    draw = ImageDraw.Draw(img)

    # Smooth horizontal/diagonal gradient bands
    for y in range(height):
        t = y / height
        r = int(c_dark[0] * (1 - t) + c_mid[0] * t)
        g = int(c_dark[1] * (1 - t) + c_mid[1] * t)
        b = int(c_dark[2] * (1 - t) + c_mid[2] * t)
        draw.line([(0, y), (width, y)], fill=(r, g, b))

    # Subtle geometric accent bars
    draw.rounded_rectangle([88, 130, 98, 590], radius=5, fill=c_accent)
    draw.ellipse([920, -120, 1420, 380], outline=c_accent, width=3)
    draw.ellipse([980, 420, 1380, 820], outline=(255, 255, 255), width=1)

    title_font = _load_cjk_font(54)
    sub_font = _load_cjk_font(28)

    # Wrap main caption cleanly
    headline = (caption_zh or "深度调研洞察").strip()
    lines: List[str] = []
    line = ""
    for ch in headline:
        line += ch
        if len(line) >= 16:
            lines.append(line)
            line = ""
    if line:
        lines.append(line)
    lines = lines[:3]

    y_cursor = 230
    for ln in lines:
        draw.text((136, y_cursor), ln, font=title_font, fill=(248, 250, 252))
        y_cursor += 78

    if subtitle_zh:
        sub_trimmed = subtitle_zh.strip()[:32]
        draw.text((136, y_cursor + 28), sub_trimmed, font=sub_font, fill=(203, 213, 225))

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest_path, format="JPEG", quality=92)
    return dest_path


async def generate_single_image(
    prompt_en: str,
    caption_zh: str,
    article_title: str,
    dest_path: Path,
    settings: Dict[str, Any],
    slot_seed: int = 1,
) -> Path:
    provider = settings.get("image_provider", "auto")
    raw_bytes: Optional[bytes] = None

    if provider in ("auto", "gemini"):
        raw_bytes = await _try_gemini_imagen(prompt_en, settings)

    if raw_bytes is None and provider in ("auto", "pollinations", "gemini"):
        seed_val = int(hashlib.md5(f"{prompt_en}-{slot_seed}".encode("utf-8")).hexdigest()[:8], 16) % 999999
        raw_bytes = await _try_pollinations_ai(prompt_en, seed=seed_val, settings=settings)

    if raw_bytes is None and provider in ("auto", "wikimedia"):
        query_term = " ".join(prompt_en.split()[:4])
        raw_bytes = await _try_wikimedia_photo(query_term, settings=settings)

    if raw_bytes is not None:
        try:
            return _normalize_to_16x9_jpeg(raw_bytes, dest_path)
        except Exception:
            pass

    return generate_editorial_card_fallback(
        caption_zh=caption_zh or article_title,
        subtitle_zh=article_title if caption_zh != article_title else "深度研究图文解读",
        dest_path=dest_path,
        palette_idx=slot_seed,
    )


async def populate_article_images(
    job_id: str,
    article: Dict[str, Any],
    images_dir: Path,
    settings: Dict[str, Any],
) -> Dict[str, Any]:
    images_dir.mkdir(parents=True, exist_ok=True)

    # 1. Cover image (only generate if not already extracted from doc)
    cover_file = images_dir / "cover.jpg"
    if not article.get("cover_local_path") or not Path(article["cover_local_path"]).exists():
        await generate_single_image(
        prompt_en=article.get("cover_prompt_en", ""),
        caption_zh=article.get("title", ""),
        article_title=article.get("summary", "")[:32],
        dest_path=cover_file,
        settings=settings,
        slot_seed=0,
    )
        article["cover_local_path"] = str(cover_file.resolve())
        article["cover_image_url"] = f"/api/jobs/{job_id}/images/cover.jpg?v=1"

    # 2. Section inline images (preserve any section that already has an extracted photo or rendered table image!)
    for idx, sec in enumerate(article.get("sections") or []):
        if not sec.get("need_image"):
            continue
        if sec.get("image_local_path") and Path(sec["image_local_path"]).exists():
            continue
        sec_filename = f"section_{idx}.jpg"
        sec_path = images_dir / sec_filename
        await generate_single_image(
            prompt_en=sec.get("image_prompt_en", ""),
            caption_zh=sec.get("heading") or sec.get("image_caption_zh") or article.get("title", ""),
            article_title=article.get("title", ""),
            dest_path=sec_path,
            settings=settings,
            slot_seed=idx + 1,
        )
        sec["image_local_path"] = str(sec_path.resolve())
        sec["image_url"] = f"/api/jobs/{job_id}/images/{sec_filename}?v=1"

    return article
