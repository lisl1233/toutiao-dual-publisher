import hashlib
import json
from typing import Any, Dict, List

# 6 套真实主流的 Windows 10/11 办公电脑硬件与浏览器组合模板（参数内部完全自洽，避免伪造异常指纹）
HARDWARE_PRESETS: List[Dict[str, Any]] = [
    {
        "label": "Win10 · Chrome 131 · Iris Xe",
        "user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.6778.86 Safari/537.36"
        ),
        "viewport": {"width": 1440, "height": 900},
        "screen": {"width": 1920, "height": 1080},
        "hardware_concurrency": 8,
        "device_memory": 8,
        "webgl_vendor": "Google Inc. (Intel)",
        "webgl_renderer": "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "preferred_channel": "chrome",
    },
    {
        "label": "Win11 · Edge 131 · RTX 3060",
        "user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.2903.70"
        ),
        "viewport": {"width": 1536, "height": 864},
        "screen": {"width": 1536, "height": 864},
        "hardware_concurrency": 12,
        "device_memory": 16,
        "webgl_vendor": "Google Inc. (NVIDIA)",
        "webgl_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 3060 Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "preferred_channel": "msedge",
    },
    {
        "label": "Win10 · Chrome 130 · Radeon",
        "user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.6723.117 Safari/537.36"
        ),
        "viewport": {"width": 1366, "height": 768},
        "screen": {"width": 1366, "height": 768},
        "hardware_concurrency": 6,
        "device_memory": 8,
        "webgl_vendor": "Google Inc. (AMD)",
        "webgl_renderer": "ANGLE (AMD, AMD Radeon(TM) Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "preferred_channel": "chrome",
    },
    {
        "label": "Win11 · Edge 130 · GTX 1660S",
        "user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36 Edg/130.0.2849.80"
        ),
        "viewport": {"width": 1600, "height": 900},
        "screen": {"width": 2560, "height": 1440},
        "hardware_concurrency": 16,
        "device_memory": 32,
        "webgl_vendor": "Google Inc. (NVIDIA)",
        "webgl_renderer": "ANGLE (NVIDIA, NVIDIA GeForce GTX 1660 SUPER Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "preferred_channel": "msedge",
    },
    {
        "label": "Win10 · Chrome 129 · UHD 770",
        "user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/129.0.6668.101 Safari/537.36"
        ),
        "viewport": {"width": 1400, "height": 860},
        "screen": {"width": 1920, "height": 1200},
        "hardware_concurrency": 12,
        "device_memory": 16,
        "webgl_vendor": "Google Inc. (Intel)",
        "webgl_renderer": "ANGLE (Intel, Intel(R) UHD Graphics 770 Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "preferred_channel": "chrome",
    },
    {
        "label": "Win11 · Edge 131 · RTX 4060",
        "user_agent": (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.2903.51"
        ),
        "viewport": {"width": 1500, "height": 880},
        "screen": {"width": 2560, "height": 1440},
        "hardware_concurrency": 16,
        "device_memory": 16,
        "webgl_vendor": "Google Inc. (NVIDIA)",
        "webgl_renderer": "ANGLE (NVIDIA, NVIDIA GeForce RTX 4060 Direct3D11 vs_5_0 ps_5_0, D3D11)",
        "preferred_channel": "msedge",
    },
]


def generate_account_fingerprint(account_id: str, slot_index: int = 0) -> Dict[str, Any]:
    """为指定账号生成一套永久固化的独立浏览器硬件指纹配置（同一账号跨天启动保持恒定，不同账号彼此相异）。"""
    preset = HARDWARE_PRESETS[slot_index % len(HARDWARE_PRESETS)]
    digest = hashlib.sha256(f"toutiao-fp-{account_id}-{slot_index}".encode("utf-8")).hexdigest()
    noise_seed = (int(digest[:8], 16) % 9000) + 1001
    fp_code = digest[:6].upper()

    return {
        "fp_id": fp_code,
        "label": f"{preset['label']} ({preset['viewport']['width']}×{preset['viewport']['height']})",
        "user_agent": preset["user_agent"],
        "viewport": dict(preset["viewport"]),
        "screen": dict(preset["screen"]),
        "hardware_concurrency": preset["hardware_concurrency"],
        "device_memory": preset["device_memory"],
        "webgl_vendor": preset["webgl_vendor"],
        "webgl_renderer": preset["webgl_renderer"],
        "preferred_channel": preset["preferred_channel"],
        "noise_seed": noise_seed,
    }


def build_fingerprint_init_script(fp: Dict[str, Any]) -> str:
    """生成注入到 Playwright 页面的防关联与指纹固化初始化脚本。"""
    cfg_json = json.dumps(
        {
            "hc": int(fp.get("hardware_concurrency", 8)),
            "dm": int(fp.get("device_memory", 8)),
            "sw": int(fp.get("screen", {}).get("width", 1920)),
            "sh": int(fp.get("screen", {}).get("height", 1080)),
            "vendor": str(fp.get("webgl_vendor", "Google Inc. (Intel)")),
            "renderer": str(
                fp.get(
                    "webgl_renderer",
                    "ANGLE (Intel, Intel(R) Iris(R) Xe Graphics Direct3D11 vs_5_0 ps_5_0, D3D11)",
                )
            ),
            "seed": int(fp.get("noise_seed", 1337)),
        },
        ensure_ascii=False,
    )

    return f"""
(() => {{
  const CFG = {cfg_json};

  // 1. 隐藏自动化 WebDriver 痕迹
  Object.defineProperty(navigator, 'webdriver', {{ get: () => undefined }});
  window.chrome = window.chrome || {{ runtime: {{}} }};

  // 2. 固化差异化 CPU 核心数与内存大小
  try {{
    Object.defineProperty(navigator, 'hardwareConcurrency', {{ get: () => CFG.hc }});
    Object.defineProperty(navigator, 'deviceMemory', {{ get: () => CFG.dm }});
    Object.defineProperty(navigator, 'languages', {{ get: () => ['zh-CN', 'zh', 'en-US', 'en'] }});
  }} catch (_) {{}}

  // 3. 固化屏幕分辨率属性
  try {{
    Object.defineProperty(window.screen, 'width', {{ get: () => CFG.sw }});
    Object.defineProperty(window.screen, 'height', {{ get: () => CFG.sh }});
    Object.defineProperty(window.screen, 'availWidth', {{ get: () => CFG.sw }});
    Object.defineProperty(window.screen, 'availHeight', {{ get: () => CFG.sh - 40 }});
    Object.defineProperty(window.screen, 'colorDepth', {{ get: () => 24 }});
    Object.defineProperty(window.screen, 'pixelDepth', {{ get: () => 24 }});
  }} catch (_) {{}}

  // 4. 固化 WebGL 显卡型号指纹 (1D & 2D Context)
  const patchWebGL = (proto) => {{
    if (!proto || !proto.getParameter) return;
    const origGetParam = proto.getParameter;
    proto.getParameter = function(param) {{
      if (param === 37445) return CFG.vendor;
      if (param === 37446) return CFG.renderer;
      return origGetParam.apply(this, arguments);
    }};
  }};
  if (typeof WebGLRenderingContext !== 'undefined') patchWebGL(WebGLRenderingContext.prototype);
  if (typeof WebGL2RenderingContext !== 'undefined') patchWebGL(WebGL2RenderingContext.prototype);

  // 5. 基于账号专属固定种子的 Canvas 2D 像素微扰（不同账号哈希不同，同账号每次启动完全恒定）
  try {{
    const origGetImageData = CanvasRenderingContext2D.prototype.getImageData;
    CanvasRenderingContext2D.prototype.getImageData = function(x, y, w, h) {{
      const imgData = origGetImageData.apply(this, arguments);
      if (imgData && imgData.data && imgData.data.length >= 40) {{
        const idx = ((CFG.seed % 9) * 4);
        imgData.data[idx] = (imgData.data[idx] + (CFG.seed % 2 === 0 ? 1 : -1)) & 255;
      }}
      return imgData;
    }};

    const origToDataURL = HTMLCanvasElement.prototype.toDataURL;
    HTMLCanvasElement.prototype.toDataURL = function() {{
      try {{
        const ctx2d = this.getContext('2d');
        if (ctx2d && this.width > 8 && this.height > 8) {{
          const px = origGetImageData.call(ctx2d, 0, 0, 2, 2);
          px.data[0] = (px.data[0] ^ (CFG.seed & 1)) & 255;
          ctx2d.putImageData(px, 0, 0);
        }}
      }} catch (_) {{}}
      return origToDataURL.apply(this, arguments);
    }};
  }} catch (_) {{}}

  // 6. AudioContext 声卡指纹确定性微偏移
  try {{
    if (typeof AudioBuffer !== 'undefined' && AudioBuffer.prototype.getChannelData) {{
      const origGetChannel = AudioBuffer.prototype.getChannelData;
      AudioBuffer.prototype.getChannelData = function() {{
        const data = origGetChannel.apply(this, arguments);
        if (data && data.length > 32) {{
          const offset = (CFG.seed % 17) * 1e-7;
          data[16] = data[16] + offset;
        }}
        return data;
      }};
    }}
  }} catch (_) {{}}
}})();
"""
