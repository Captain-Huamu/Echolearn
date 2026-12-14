"""图片导入单词（模块 B）：长图 OCR → 两列解析（左单词右释义，百词斩样式）。

纯本地（PaddleOCR CPU，零 LLM 额度）。流程：PIL 垂直切条（条高 1200px、
重叠 100px 防断行）→ 逐条识别 → 按 y 坐标拼回去重 → 按 x 分列解析。
"""

import logging
import re
import statistics
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# 切条参数：条高/重叠（防断行）
STRIP_HEIGHT = 1200
STRIP_OVERLAP = 100

# 低置信度阈值（预览标注用）
LOW_CONFIDENCE = 0.85

_CJK_RE = re.compile(r"[一-鿿]")
_LATIN_RE = re.compile(r"[A-Za-z]")
# 左列合法 token（英文单词/短语片段）：纯字母及常见构词符号
_TOKEN_OK_RE = re.compile(r"^[A-Za-z'’()./\-]+$")
# 「下次复习：X天后」类复习信息不是释义（百词斩隐藏释义布局的右列）
_REVIEW_RE = re.compile(r"下次复习|天后\s*[>＞]?$|今天复习")
# 复习信息的模糊匹配（OCR 误读版，如「下次麦刁：/后」），用于区分 UI 行与单词行
_REVIEWISH_RE = re.compile(r"下次|复习|天后|今天")


def _ocr_backend():
    """PaddleOCR 后端（与字幕 OCR 同模型配置；本函数级 import 避免拖慢启动）。"""
    import os

    from app.core.paths import MODELS_DIR

    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    os.environ.setdefault("PADDLE_PDX_CACHE_HOME", str(MODELS_DIR / "paddle"))
    os.environ.setdefault("PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT", "False")
    from paddleocr import PaddleOCR

    return PaddleOCR(
        lang="ch",
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        text_detection_model_name="PP-OCRv5_mobile_det",
        text_recognition_model_name="PP-OCRv5_mobile_rec",
    )


def _recognize_image(ocr, image_path: str) -> list[tuple[list[list[float]], str, float]]:
    """整图识别 → [(bbox四点, text, conf)]（PaddleOCR 3.x dict 式结果）。"""
    results = ocr.predict(input=image_path)
    out = []
    for res in results or []:
        polys = res.get("rec_polys") if hasattr(res, "get") else None
        texts = res.get("rec_texts") if hasattr(res, "get") else None
        scores = res.get("rec_scores") if hasattr(res, "get") else None
        if polys is None or texts is None or scores is None:
            continue
        for box, text, conf in zip(polys, texts, scores):
            out.append(([[float(p[0]), float(p[1])] for p in box], str(text), float(conf)))
    return out


def _ocr_long_image(image_path: str) -> list[tuple[float, float, str, float]]:
    """长图 OCR：垂直切条 → 逐条识别 → 按 y 合并去重 → [(y_center, x_center, text, conf)]。

    Raises:
        RuntimeError: 图片不存在/无法打开/识别为空。
    """
    from PIL import Image

    path = Path(image_path)
    if not path.exists():
        raise RuntimeError(f"图片不存在：{image_path}")
    try:
        img = Image.open(path)
    except Exception as exc:
        raise RuntimeError(f"无法打开图片（{image_path}）：{exc}") from exc

    ocr = _ocr_backend()
    width, height = img.size
    raw_items: list[tuple[float, float, float, str, float]] = []  # (y_center_abs, x_min, x_max, text, conf)

    top = 0
    while top < height:
        bottom = min(top + STRIP_HEIGHT, height)
        strip = img.crop((0, top, width, bottom))
        strip_path = path.parent / f".{path.stem}_strip_{top}.png"
        strip.save(strip_path)
        try:
            for box, text, conf in _recognize_image(ocr, str(strip_path)):
                ys = [p[1] for p in box]
                xs = [p[0] for p in box]
                y_center_abs = top + (min(ys) + max(ys)) / 2
                raw_items.append((y_center_abs, min(xs), max(xs), text, conf))
        finally:
            strip_path.unlink(missing_ok=True)
        if bottom >= height:
            break
        top += STRIP_HEIGHT - STRIP_OVERLAP

    if not raw_items:
        raise RuntimeError("未识别到任何文字（图片可能为空或不含文字区域）")

    # 重叠区同一处文字会被相邻两条各识别一次，且两侧的中心坐标测量有 1~2px 抖动
    # （按固定 y 边界归属会双侧互踢丢词）；截断处还会读出 'vssey'/'underta ke' 式碎片。
    # 按「y 接近且 x 区间重叠过半」合并同一处文字，留置信度高（并列取空格少、再取长）的。
    raw_items.sort(key=lambda t: (t[0], t[1]))
    merged: list[list] = []
    for y, xa, xb, text, conf in raw_items:
        hit = None
        for m in merged[-6:]:
            # 截断重读的碎片中心会偏移（只露半行）→ y 容差放宽到 20；
            # 两条不同文字不可能 x 重叠过半且 y 只差 20px 内（视觉上会撞车）。
            if abs(m[0] - y) > 20:
                continue
            overlap = min(m[2], xb) - max(m[1], xa)
            if overlap > 0.5 * min(m[2] - m[1], xb - xa):
                hit = m
                break
        if hit is None:
            merged.append([y, xa, xb, text, conf])
        elif (conf, -text.count(" "), len(text)) > (hit[4], -hit[3].count(" "), len(hit[3])):
            hit[:] = [y, xa, xb, text, conf]

    return [(y, (xa + xb) / 2, text, conf) for y, xa, xb, text, conf in merged]


def _cluster_rows(
    items: list[tuple[float, float, str, float]],
) -> list[list[tuple[float, float, str, float]]]:
    """按 y 坐标聚成行：相邻 y 差 < 行高阈值并入同一行（两列解析与阅读顺序共用）。"""
    items = sorted(items, key=lambda t: t[0])
    ys = [t[0] for t in items]
    gaps = [b - a for a, b in zip(ys, ys[1:]) if b - a > 5]
    row_tol = (sorted(gaps)[len(gaps) // 2] * 0.6) if gaps else 20.0
    row_tol = max(15.0, min(row_tol, 60.0))
    rows: list[list[tuple[float, float, str, float]]] = []
    for it in items:
        if rows and abs(it[0] - rows[-1][-1][0]) <= row_tol:
            rows[-1].append(it)
        else:
            rows.append([it])
    return rows


def parse_two_columns(items: list[tuple[float, float, str, float]]) -> list[dict[str, Any]]:
    """按 y 聚行、按 x 分列：左列（英文单词）+ 右列（中文释义）。

    items: [(y_center_abs, x_center, text, conf)]
    """
    rows = _cluster_rows(items)

    # 分列边界：只在「含英文单词的行」里找中文条目的 x_center，取中位数作为右列左缘。
    # 不能用最小值——页眉（「共557词」）或日期分组头（「2026.10.21 31词」）可能与
    # OCR 碎片（如 'L'）聚成一行混入候选，把 split_x 拉到单词左边导致整批单词被判到右列。
    cjk_xs = [
        x
        for row in rows
        if any(_LATIN_RE.search(t) for _, _, t, _ in row)
        for _, x, t, _ in row
        if _CJK_RE.search(t)
    ]
    split_x = (statistics.median(cjk_xs) - 10) if cjk_xs else float("inf")

    out: list[dict[str, Any]] = []
    for row in rows:
        left = sorted([r for r in row if r[1] < split_x], key=lambda r: r[1])
        # 左列混入非复习信息的中文 → 页眉/底部导航等 UI 行，不是单词行
        # （误读后偏左的复习文本如「下次麦刁：/后」不算，交由 token 清洗剔除）
        if any(
            _CJK_RE.search(t) and not _REVIEWISH_RE.search(t) for _, _, t, _ in left
        ):
            continue
        right = sorted([r for r in row if r[1] >= split_x], key=lambda r: r[1])
        # 左列 token 清洗：剔除混入的日期分组头/中文/纯数字（页眉与碎片聚行所致），
        # 以及切条重叠产生的局部重复（同一行被相邻两条各识别一次，如 vssey ⊂ odyssey）。
        left_texts = [t for _, _, t, _ in left]
        tokens = [
            t
            for t in left_texts
            if all(_TOKEN_OK_RE.match(part) for part in t.split())
            and _LATIN_RE.search(t)
            and not any(other != t and t in other for other in left_texts)
        ]
        word = " ".join(tokens).strip()
        meaning = " ".join(t for _, _, t, _ in right).strip()
        # 复习信息（下次复习：X天后）不是释义 → 当无释义处理（隐藏释义的截图布局）
        if _REVIEW_RE.search(meaning):
            meaning = ""
        if len(word) < 2:
            continue  # 空行/单字母碎片（页眉、图标误识别等）跳过
        conf = min([c for _, _, _, c in row] or [0.0])
        out.append({
            "word": word,
            "meaning": meaning,
            "confidence": round(conf, 3),
            "low_confidence": conf < LOW_CONFIDENCE,
        })
    return out


def items_to_reading_text(items: list[tuple[float, float, str, float]]) -> str:
    """OCR items [(y_center, x_center, text, conf)] → 阅读顺序纯文本（按 y 分行、行内按 x 排序）。"""
    rows = _cluster_rows(items)
    lines: list[str] = []
    for row in rows:
        row = sorted(row, key=lambda t: t[1])
        lines.append(" ".join(t[2] for t in row))
    return "\n".join(lines)


def parse_extract_json(content: str) -> list[dict[str, Any]]:
    """解析 LLM 摘取响应（容错 markdown 围栏），输出与本地解析同构的词条。"""
    import json as _json

    text = content.strip()
    m = re.search(r"```(?:json)?\s*(.*?)```", text, re.DOTALL)
    if m:
        text = m.group(1).strip()
    start, end = text.find("["), text.rfind("]")
    if start < 0 or end <= start:
        raise RuntimeError(f"LLM 摘取响应不是 JSON 数组：{text[:100]}")
    try:
        data = _json.loads(text[start : end + 1])
    except _json.JSONDecodeError as exc:
        raise RuntimeError(f"LLM 摘取 JSON 解析失败：{exc}") from exc
    if not isinstance(data, list):
        raise RuntimeError("LLM 摘取响应不是 JSON 数组")
    out: list[dict[str, Any]] = []
    for item in data:
        if not isinstance(item, dict):
            continue
        word = str(item.get("word") or "").strip()
        if len(word) < 2 or not _LATIN_RE.search(word):
            continue
        out.append({
            "word": word,
            "meaning": str(item.get("meaning") or "").strip(),
            "confidence": 1.0,
            "low_confidence": False,
        })
    return out


# LLM 摘取每批字符预算（按行累积，防超长输入截断）
MAX_PROMPT_CHARS = 12000


def extract_words_llm(
    items: list[tuple[float, float, str, float]], provider: Any | None = None
) -> list[dict[str, Any]]:
    """OCR 文本 → LLM 摘取 [{word, meaning, confidence, low_confidence}]（任意布局）。

    把 OCR 出的「文字 + 位置」按阅读顺序整理成纯文本，交给 LLM 抽取单词+释义，
    由 LLM 自己丢弃页眉/日期/复习提醒等 UI 噪音，不依赖两列坐标。
    """
    text = items_to_reading_text(items)
    if not text.strip():
        raise RuntimeError("未识别到文字")
    if provider is None:
        from app.services.llm.openai_compatible import create_segment_provider

        provider = create_segment_provider()
    from app.services.llm.base import LLMMessage
    from app.services.llm.prompt_loader import render_prompt

    lines = text.split("\n")
    chunks: list[str] = []
    cur: list[str] = []
    cur_len = 0
    for line in lines:
        if cur and cur_len + len(line) + 1 > MAX_PROMPT_CHARS:
            chunks.append("\n".join(cur))
            cur = []
            cur_len = 0
        cur.append(line)
        cur_len += len(line) + 1
    if cur:
        chunks.append("\n".join(cur))

    out: list[dict[str, Any]] = []
    for chunk in chunks:
        prompt = render_prompt("vocabulary_ocr_extract", text=chunk)
        resp = provider.chat(
            [LLMMessage(role="user", content=prompt)], temperature=0.2, json_mode=True
        )
        out.extend(parse_extract_json(resp.content))
    return out


def recognize_long_image(image_path: str, mode: str = "local") -> list[dict[str, Any]]:
    """长图识别入口。mode=local 走两列解析（免费、快）；mode=llm 走 LLM 抽取（任意布局）。"""
    items = _ocr_long_image(image_path)
    if mode == "llm":
        return extract_words_llm(items)
    return parse_two_columns(items)
