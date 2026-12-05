from pathlib import Path
import json
import os
import re
from typing import Any, Dict

from core.fingerprint import generate_account_fingerprint

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
PROFILES_DIR = DATA_DIR / "browser_profiles"
JOBS_DIR = DATA_DIR / "jobs"
SETTINGS_PATH = DATA_DIR / "settings.json"


def _default_account_entry(acc_id: str, slot_idx: int, name: str, niche: str, persona: str) -> Dict[str, Any]:
    return {
        "id": acc_id,
        "name": name,
        "watermark": "",
        "niche": niche,
        "persona_prompt": persona,
        "fingerprint": generate_account_fingerprint(acc_id, slot_index=slot_idx),
    }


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
        "account_1": _default_account_entry(
            "account_1",
            0,
            "头条 1 号",
            "赛道 A（点击卡片编辑设置专属领域）",
            "语气专业犀利、逻辑清晰，擅长从行业数据、底层商业逻辑与趋势推演切入；多用短句与具体数字佐证，去除学术腔与翻译腔。",
        ),
        "account_2": _default_account_entry(
            "account_2",
            1,
            "头条 2 号",
            "赛道 B（点击卡片编辑设置专属领域）",
            "语气平实接地气、有画面感与故事感，擅长从普通人视角、真实应用场景与利弊影响切入；把深度调研结论拆解成通俗干货。",
        ),
    },
}


def validate_account_id(account_id: str) -> str:
    clean_id = (account_id or "").strip()
    if not clean_id or not re.match(r"^[a-zA-Z0-9_\-]{1,40}$", clean_id):
        raise ValueError(f"非法账号标识: {account_id}")
    return clean_id


def ensure_dirs(accounts_dict: Dict[str, Any] = None) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    PROFILES_DIR.mkdir(parents=True, exist_ok=True)
    JOBS_DIR.mkdir(parents=True, exist_ok=True)
    if accounts_dict:
        for acc_id in accounts_dict.keys():
            (PROFILES_DIR / validate_account_id(acc_id)).mkdir(parents=True, exist_ok=True)


def _ensure_fingerprints_on_accounts(accounts: Dict[str, Any]) -> bool:
    """为旧版升级上来的存量账号自动补齐固化的独立浏览器指纹。"""
    changed = False
    for idx, (acc_id, acc_obj) in enumerate(accounts.items()):
        if not isinstance(acc_obj, dict):
            continue
        acc_obj.setdefault("id", acc_id)
        acc_obj.setdefault("watermark", "")
        if not isinstance(acc_obj.get("fingerprint"), dict) or not acc_obj["fingerprint"].get("user_agent"):
            acc_obj["fingerprint"] = generate_account_fingerprint(acc_id, slot_index=idx)
            changed = True
    return changed


def load_settings() -> Dict[str, Any]:
    ensure_dirs()
    if not SETTINGS_PATH.exists():
        initial = json.loads(json.dumps(DEFAULT_SETTINGS))
        ensure_dirs(initial["accounts"])
        SETTINGS_PATH.write_text(json.dumps(initial, ensure_ascii=False, indent=2), encoding="utf-8")
        return initial

    try:
        loaded = json.loads(SETTINGS_PATH.read_text(encoding="utf-8"))
    except Exception:
        return json.loads(json.dumps(DEFAULT_SETTINGS))

    merged = json.loads(json.dumps(DEFAULT_SETTINGS))
    for k, v in loaded.items():
        if k == "accounts" and isinstance(v, dict) and len(v) > 0:
            merged["accounts"] = {}
            for acc_id, acc_data in v.items():
                if isinstance(acc_data, dict):
                    safe_id = validate_account_id(acc_id)
                    merged["accounts"][safe_id] = dict(acc_data)
        else:
            merged[k] = v

    fp_added = _ensure_fingerprints_on_accounts(merged["accounts"])
    ensure_dirs(merged["accounts"])

    if fp_added:
        SETTINGS_PATH.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")

    if not merged.get("gemini_api_key") and os.environ.get("GEMINI_API_KEY"):
        merged["gemini_api_key"] = os.environ["GEMINI_API_KEY"]
    return merged


def save_settings(new_settings: Dict[str, Any]) -> Dict[str, Any]:
    current = load_settings()
    for k, v in new_settings.items():
        if k == "accounts" and isinstance(v, dict):
            for acc_id, acc_patch in v.items():
                safe_id = validate_account_id(acc_id)
                if safe_id in current["accounts"] and isinstance(acc_patch, dict):
                    current["accounts"][safe_id].update(acc_patch)
                elif isinstance(acc_patch, dict):
                    slot_idx = len(current["accounts"])
                    base_entry = _default_account_entry(
                        safe_id,
                        slot_idx,
                        acc_patch.get("name") or f"头条 {slot_idx + 1} 号",
                        acc_patch.get("niche") or "垂直内容赛道",
                        acc_patch.get("persona_prompt") or "",
                    )
                    base_entry.update(acc_patch)
                    current["accounts"][safe_id] = base_entry
        else:
            current[k] = v

    _ensure_fingerprints_on_accounts(current["accounts"])
    ensure_dirs(current["accounts"])
    SETTINGS_PATH.write_text(
        json.dumps(current, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return current


def add_new_account(name: str = "", niche: str = "", persona_prompt: str = "", watermark: str = "") -> Dict[str, Any]:
    current = load_settings()
    existing_ids = set(current["accounts"].keys())
    next_num = 1
    while f"account_{next_num}" in existing_ids:
        next_num += 1
    new_id = f"account_{next_num}"
    slot_idx = next_num - 1

    entry = _default_account_entry(
        acc_id=new_id,
        slot_idx=slot_idx,
        name=(name or "").strip() or f"头条 {next_num} 号",
        niche=(niche or "").strip() or f"赛道 {next_num}（点击编辑设置专属领域）",
        persona=(persona_prompt or "").strip()
        or "语言精炼有洞察力，多用短段落与具体案例支撑观点，贴合今日头条手机端读者阅读习惯。",
    )
    entry["watermark"] = (watermark or "").strip()
    current["accounts"][new_id] = entry
    ensure_dirs(current["accounts"])
    SETTINGS_PATH.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    return entry


def remove_account(account_id: str) -> Dict[str, Any]:
    safe_id = validate_account_id(account_id)
    current = load_settings()
    if safe_id not in current["accounts"]:
        raise ValueError("未找到该账号")
    if len(current["accounts"]) <= 1:
        raise ValueError("至少需要保留 1 个头条号配置")
    del current["accounts"][safe_id]
    SETTINGS_PATH.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    return current


def regenerate_account_fingerprint(account_id: str) -> Dict[str, Any]:
    """手动更换某个账号的硬件指纹（建议仅在未绑定或更换新号时使用）。"""
    safe_id = validate_account_id(account_id)
    current = load_settings()
    if safe_id not in current["accounts"]:
        raise ValueError("未找到该账号")
    old_seed = int(current["accounts"][safe_id].get("fingerprint", {}).get("noise_seed", 0))
    new_slot = (old_seed + 1) % 6
    new_fp = generate_account_fingerprint(f"{safe_id}-{old_seed + 7}", slot_index=new_slot)
    current["accounts"][safe_id]["fingerprint"] = new_fp
    SETTINGS_PATH.write_text(json.dumps(current, ensure_ascii=False, indent=2), encoding="utf-8")
    return new_fp


def get_profile_dir(account_id: str) -> Path:
    ensure_dirs()
    safe_id = validate_account_id(account_id)
    path = PROFILES_DIR / safe_id
    path.mkdir(parents=True, exist_ok=True)
    return path
