from pathlib import Path
import json
import os
from typing import Any, Dict

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
PROFILES_DIR = DATA_DIR / "browser_profiles"
JOBS_DIR = DATA_DIR / "jobs"
SETTINGS_PATH = DATA_DIR / "settings.json"

DEFAULT_SETTINGS: Dict[str, Any] = {
    "llm_provider": "gemini",
    "gemini_api_key": os.environ.get("GEMINI_API_KEY", ""),
    "gemini_model": "gemini-2.5-pro",
    "openai_base_url": "https://api.deepseek.com/v1",
    "openai_api_key": "",
    "openai_model": "deepseek-chat",
    "proxy_url": "",
    "image_provider": "auto",
    "default_image_count": 3,
    "default_cover_style": "triple",
    "default_ai_declaration": False,
    "keep_browser_open": True,
    "browser_channel": "auto",
    "accounts": {
        "account_1": {
            "id": "account_1",
            "name": "头条 1 号",
            "watermark": "",
            "niche": "赛道 A（点击右上角设置你的专属领域）",
            "persona_prompt": (
                "语气专业犀利、逻辑清晰，擅长从行业数据、底层商业逻辑与趋势推演切入；"
                "多用短句与具体数字佐证，去除原报告中的学术腔、英文术语堆砌与翻译腔。"
            ),
        },
        "account_2": {
            "id": "account_2",
            "name": "头条 2 号",
            "watermark": "",
            "niche": "赛道 B（点击右上角设置你的专属领域）",
            "persona_prompt": (
                "语气平实接地气、有画面感与故事感，擅长从普通人视角、真实应用场景与利弊影响切入；"
                "把复杂的深度调研结论拆解成通俗易懂的干货洞察。"
            ),
        },
    },
}


def ensure_dirs() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    for acc_id in ("account_1", "account_2"):
        (PROFILES_DIR / acc_id).mkdir(parents=True, exist_ok=True)


def load_settings() -> Dict[str, Any]:
    ensure_dirs()
    if not SETTINGS_PATH.exists():
        save_settings(DEFAULT_SETTINGS)
        return json.loads(json.dumps(DEFAULT_SETTINGS))
    try:
        loaded = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return json.loads(json.dumps(DEFAULT_SETTINGS))

    merged = json.loads(json.dumps(DEFAULT_SETTINGS))
    for k, v in loaded.items():
        if k == "accounts" and isinstance(v, dict):
            for acc_id in ("account_1", "account_2"):
                if acc_id in v and isinstance(v[acc_id], dict):
                    merged["accounts"][acc_id].update(v[acc_id])
        else:
            merged[k] = v

    if not merged.get("gemini_api_key") and os.environ.get("GEMINI_API_KEY"):
        merged["gemini_api_key"] = os.environ["GEMINI_API_KEY"]
    return merged


def save_settings(new_settings: Dict[str, Any]) -> Dict[str, Any]:
    ensure_dirs()
    current = load_settings() if SETTINGS_PATH.exists() else json.loads(json.dumps(DEFAULT_SETTINGS))
    for k, v in new_settings.items():
        if k == "accounts" and isinstance(v, dict):
            for acc_id in ("account_1", "account_2"):
                if acc_id in v and isinstance(v[acc_id], dict):
                    current["accounts"][acc_id].update(v[acc_id])
        else:
            current[k] = v
    SETTINGS_PATH.write_text(
        json.dumps(current, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return current


def get_profile_dir(account_id: str) -> Path:
    ensure_dirs()
    if account_id not in ("account_1", "account_2"):
        raise ValueError(f"未知账号标识: {account_id}")
    path = PROFILES_DIR / account_id
    path.mkdir(parents=True, exist_ok=True)
    return path
