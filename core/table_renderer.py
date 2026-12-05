import math
import re
from pathlib import Path
from typing import List
from PIL import Image, ImageDraw, ImageFont


NUMERIC_CELL_RE = re.compile(
    r"^[+\-−~≈<>≤≥\$¥€£]?\s*\d[\d,.\s]*(?:[%％倍万亿千百元美元吨箱TEUteuYoYQoQbpsBPSa-zA-Z/天周月年]+)?$"
)


def _strip_table_cell_noise(text: str) -> str:
    text = re.sub(r"https?://\S+", "", text or "")
    text = re.sub(r"\[\d+(?:,\s*\d+)*\]", "", text)
    text = re.sub(r"【\d+†[^】]*】", "", text)
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont:
    bold_candidates = [
        "C:/Windows/Fonts/msyhbd.ttc",
        "C:/Windows/Fonts/simhei.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Bold.ttc",
        "C:/Windows/Fonts/msyh.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
    ]
    reg_candidates = [
        "C:/Windows/Fonts/msyh.ttc",
        "C:/Windows/Fonts/Deng.ttf",
        "C:/Windows/Fonts/simsun.ttc",
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/truetype/noto/NotoSansCJK-Regular.ttc",
    ]
    for path in (bold_candidates if bold else reg_candidates):
        if Path(path).exists():
            try:
                return ImageFont.truetype(path, size=size)
            except Exception:
                continue
    return ImageFont.load_default()


def _visual_char_weight(text: str) -> float:
    w = 0.0
    for ch in text:
        w += 1.0 if ord(ch) > 127 else 0.58
    return max(w, 1.0)


def _wrap_text_to_pixel_width(
    text: str,
    font: ImageFont.FreeTypeFont,
    max_px: int,
    max_lines: int = 6,
) -> List[str]:
    if not text:
        return [""]
    lines: List[str] = []
    cur = ""
    for ch in text:
        trial = cur + ch
        if font.getlength(trial) <= max_px or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = ch
            if len(lines) >= max_lines - 1:
                break

    if len(lines) == max_lines - 1 and cur:
        used_chars = sum(len(x) for x in lines)
        remainder = text[used_chars:]
        trimmed = ""
        for ch in remainder:
            if font.getlength(trimmed + ch + "…") <= max_px:
                trimmed += ch
            else:
                trimmed += "…"
                break
        lines.append(trimmed or remainder[:1])
    elif cur:
        lines.append(cur)

    return lines or [""]


def _detect_numeric_columns(num_cols: int, rows: List[List[str]]) -> List[bool]:
    flags: List[bool] = []
    for c in range(num_cols):
        non_empty = [r[c] for r in rows if c < len(r) and r[c]]
        if not non_empty:
            flags.append(False)
            continue
        matches = sum(1 for val in non_empty if NUMERIC_CELL_RE.match(val))
        flags.append((matches / float(len(non_empty))) >= 0.65)
    return flags


def _apply_subtle_body_watermark(
    base_img: Image.Image,
    wm_label: str,
    table_left: int,
    body_top: int,
    table_right: int,
    body_bottom: int,
) -> Image.Image:
    """在表格内容区底层铺设极淡防裁切斜印（不遮挡正文阅读，但裁掉底部角标仍留有归属印记）。"""
    body_w = table_right - table_left
    body_h = body_bottom - body_top
    if body_w < 200 or body_h < 90 or not wm_label:
        return base_img

    wm_font = _load_font(22, bold=True)
    stamp_txt = f"@{wm_label.lstrip('@')}"
    txt_w = int(math.ceil(wm_font.getlength(stamp_txt))) + 24
    txt_h = 40

    stamp = Image.new("RGBA", (txt_w, txt_h), (0, 0, 0, 0))
    s_draw = ImageDraw.Draw(stamp)
    s_draw.text((12, 6), stamp_txt, font=wm_font, fill=(100, 116, 139, 14))
    rotated = stamp.rotate(18, expand=True, resample=Image.Resampling.BICUBIC)

    overlay = Image.new("RGBA", base_img.size, (0, 0, 0, 0))
    step_x = max(280, rotated.width + 130)
    step_y = max(140, rotated.height + 65)

    row_idx = 0
    for y in range(body_top + 16, body_bottom - 24, step_y):
        x_offset = (step_x // 2) if (row_idx % 2 == 1) else 36
        for x in range(table_left + x_offset, table_right - rotated.width - 12, step_x):
            overlay.alpha_composite(rotated, dest=(x, y))
        row_idx += 1

    merged = Image.alpha_composite(base_img.convert("RGBA"), overlay)
    return merged.convert("RGB")


def render_table_to_image(
    headers: List[str],
    rows: List[List[str]],
    dest_path: Path,
    caption: str = "",
    watermark_text: str = "",
) -> bool:
    """将二维表格数据绘制为带账号专属制图署名角标与轻防盗水印的高清图片卡片。"""
    clean_headers = [_strip_table_cell_noise(h) for h in headers]
    clean_rows = [[_strip_table_cell_noise(c) for c in r] for r in rows]
    clean_rows = [r for r in clean_rows if any(r)]

    num_cols = max(len(clean_headers), max((len(r) for r in clean_rows), default=0))
    if num_cols < 2 or not clean_rows:
        return False

    while len(clean_headers) < num_cols:
        clean_headers.append(f"列 {len(clean_headers) + 1}")
    normalized_rows: List[List[str]] = []
    for r in clean_rows[:30]:
        padded = list(r[:num_cols]) + [""] * max(0, num_cols - len(r))
        normalized_rows.append(padded)

    canvas_w = 1200 if num_cols <= 5 else min(1560, 1200 + (num_cols - 5) * 140)
    outer_pad_x = 36
    outer_pad_top = 32
    outer_pad_bottom = 26
    table_w = canvas_w - outer_pad_x * 2

    font_size_body = 22 if num_cols <= 5 else 20
    font_size_head = 23 if num_cols <= 5 else 21
    line_h_body = int(font_size_body * 1.52)
    line_h_head = int(font_size_head * 1.48)
    cell_pad_x = 20 if num_cols <= 5 else 15
    cell_pad_y = 16

    title_font = _load_font(28, bold=True)
    head_font = _load_font(font_size_head, bold=True)
    body_font = _load_font(font_size_body, bold=False)
    footer_note_font = _load_font(17, bold=False)
    footer_badge_font = _load_font(18, bold=True)

    col_weights: List[float] = []
    for c in range(num_cols):
        h_w = _visual_char_weight(clean_headers[c]) * 1.25
        body_weights = sorted(_visual_char_weight(r[c]) for r in normalized_rows)
        p85_idx = min(len(body_weights) - 1, int(len(body_weights) * 0.85))
        b_w = body_weights[p85_idx] if body_weights else 4.0
        eff = max(4.5, min(28.0, max(h_w, b_w)))
        col_weights.append(math.pow(eff, 0.78))

    weight_sum = sum(col_weights) or 1.0
    col_widths = [int(round(table_w * (w / weight_sum))) for w in col_weights]

    base_min_px = cell_pad_x * 2 + font_size_body * 3
    for i in range(num_cols):
        floor_px = base_min_px
        if len(clean_headers[i]) <= 7:
            one_line_px = int(math.ceil(head_font.getlength(clean_headers[i])) + cell_pad_x * 2 + 6)
            floor_px = max(floor_px, min(one_line_px, table_w // max(2, num_cols - 1)))
        if col_widths[i] < floor_px:
            col_widths[i] = floor_px

    total_now = sum(col_widths)
    if total_now != table_w:
        delta = table_w - total_now
        widest_idx = max(range(num_cols), key=lambda idx: col_widths[idx])
        col_widths[widest_idx] = max(base_min_px, col_widths[widest_idx] + delta)

    is_num_col = _detect_numeric_columns(num_cols, normalized_rows)

    wrapped_headers: List[List[str]] = [
        _wrap_text_to_pixel_width(clean_headers[c], head_font, max(40, col_widths[c] - cell_pad_x * 2), max_lines=3)
        for c in range(num_cols)
    ]
    header_h = max(len(lines) for lines in wrapped_headers) * line_h_head + cell_pad_y * 2 + 4

    wrapped_rows: List[List[List[str]]] = []
    row_heights: List[int] = []
    for r in normalized_rows:
        w_cells = [
            _wrap_text_to_pixel_width(r[c], body_font, max(40, col_widths[c] - cell_pad_x * 2), max_lines=6)
            for c in range(num_cols)
        ]
        wrapped_rows.append(w_cells)
        rh = max(len(lines) for lines in w_cells) * line_h_body + cell_pad_y * 2
        row_heights.append(rh)

    clean_caption = _strip_table_cell_noise(caption)
    clean_wm = _strip_table_cell_noise(watermark_text).lstrip("@")

    title_bar_h = 54 if clean_caption else 0
    footer_bar_h = 48 if clean_wm else 0
    table_h = header_h + sum(row_heights)
    canvas_h = outer_pad_top + title_bar_h + table_h + footer_bar_h + outer_pad_bottom

    bg_canvas = (244, 246, 250)
    bg_white = (255, 255, 255)
    bg_zebra = (248, 250, 252)
    bg_header = (30, 41, 59)
    accent_bar = (225, 29, 72)
    text_title = (15, 23, 42)
    text_head = (255, 255, 255)
    text_body = (30, 41, 59)
    text_num = (15, 23, 42)
    border_outer = (203, 213, 225)
    border_row = (226, 232, 240)
    border_col = (236, 240, 246)

    img = Image.new("RGB", (canvas_w, canvas_h), bg_canvas)
    draw = ImageDraw.Draw(img)

    y_cursor = outer_pad_top
    if clean_caption:
        draw.rounded_rectangle(
            [outer_pad_x, y_cursor + 5, outer_pad_x + 6, y_cursor + 33],
            radius=3,
            fill=accent_bar,
        )
        draw.text((outer_pad_x + 18, y_cursor + 2), clean_caption[:34], font=title_font, fill=text_title)
        y_cursor += title_bar_h

    table_top = y_cursor
    table_bottom = table_top + table_h
    table_left = outer_pad_x
    table_right = outer_pad_x + table_w

    # 1. Paint table backgrounds & grid lines first
    draw.rectangle([table_left, table_top, table_right, table_bottom], fill=bg_white)
    draw.rectangle([table_left, table_top, table_right, table_top + header_h], fill=bg_header)

    ry = table_top + header_h
    for r_idx, _ in enumerate(wrapped_rows):
        rh = row_heights[r_idx]
        row_bg = bg_zebra if r_idx % 2 == 1 else bg_white
        draw.rectangle([table_left, ry, table_right, ry + rh], fill=row_bg)
        draw.line([(table_left, ry), (table_right, ry)], fill=border_row, width=1)
        x_col = table_left
        for c in range(num_cols):
            if c > 0:
                draw.line([(x_col, ry), (x_col, ry + rh)], fill=border_col, width=1)
            x_col += col_widths[c]
        ry += rh

    # 2. Composite subtle anti-crop background watermark BEFORE painting sharp foreground text
    if clean_wm:
        img = _apply_subtle_body_watermark(
            img,
            clean_wm,
            table_left=table_left,
            body_top=table_top + header_h,
            table_right=table_right,
            body_bottom=table_bottom,
        )
        draw = ImageDraw.Draw(img)

    # 3. Paint crisp Header Text
    x_col = table_left
    for c in range(num_cols):
        cw = col_widths[c]
        lines = wrapped_headers[c]
        block_h = len(lines) * line_h_head
        ty = table_top + (header_h - block_h) // 2
        for ln in lines:
            if is_num_col[c]:
                lw = head_font.getlength(ln)
                tx = x_col + cw - cell_pad_x - lw
            else:
                tx = x_col + cell_pad_x
            draw.text((tx, ty), ln, font=head_font, fill=text_head)
            ty += line_h_head
        if c > 0:
            draw.line([(x_col, table_top + 10), (x_col, table_top + header_h - 10)], fill=(51, 65, 85), width=1)
        x_col += cw

    # 4. Paint crisp Body Text
    ry = table_top + header_h
    for r_idx, w_cells in enumerate(wrapped_rows):
        rh = row_heights[r_idx]
        x_col = table_left
        for c in range(num_cols):
            cw = col_widths[c]
            lines = w_cells[c]
            block_h = len(lines) * line_h_body
            ty = ry + (rh - block_h) // 2
            for ln in lines:
                if is_num_col[c]:
                    lw = body_font.getlength(ln)
                    tx = x_col + cw - cell_pad_x - lw
                else:
                    tx = x_col + cell_pad_x
                draw.text((tx, ty), ln, font=body_font, fill=(text_num if is_num_col[c] else text_body))
                ty += line_h_body
            x_col += cw
        ry += rh

    draw.rectangle([table_left, table_top, table_right, table_bottom], outline=border_outer, width=2)

    # 5. Paint Bottom Signature & Anti-Theft Corner Badge
    if clean_wm:
        fy = table_bottom + 14
        left_note = "原创数据整理 · 未经许可禁止搬运"
        draw.text((table_left + 4, fy + 6), left_note, font=footer_note_font, fill=(100, 116, 139))

        badge_label = f"今日头条 @{clean_wm} 制图"
        b_text_w = int(math.ceil(footer_badge_font.getlength(badge_label)))
        pill_w = b_text_w + 42
        pill_h = 34
        pill_x1 = table_right - pill_w
        pill_y1 = fy
        pill_x2 = table_right
        pill_y2 = fy + pill_h

        draw.rounded_rectangle([pill_x1, pill_y1, pill_x2, pill_y2], radius=17, fill=(255, 255, 255), outline=(203, 213, 225), width=1)
        # Small crimson brand dot inside badge
        draw.ellipse([pill_x1 + 13, pill_y1 + 12, pill_x1 + 23, pill_y1 + 22], fill=accent_bar)
        draw.text((pill_x1 + 30, pill_y1 + 5), badge_label, font=footer_badge_font, fill=(30, 41, 59))

    dest_path.parent.mkdir(parents=True, exist_ok=True)
    img.save(dest_path, format="JPEG", quality=95, subsampling=0)
    return True
