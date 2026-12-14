"""OCR 烧录字幕提取器（子任务 2.5）。

流程：按间隔采样帧 → OCR 识别文字区域 → 启发式过滤 → 跨帧聚合 → 按垂直位置聚类成行
→ 计算每行 start/end → 输出 [{"start","end","text","confidence"}, ...]

引擎优先级：PaddleOCR（CPU，模型存 data/models）→ EasyOCR → 都不可用则抛错（由流水线捕获跳过）。

设计说明：过滤与行合并是纯函数（filter_detections / merge_lines），不依赖真实视频和 OCR 引擎，
方便单元测试。
"""

import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from app.core.ffmpeg import get_ffmpeg
from app.core.paths import LOGS_DIR, MODELS_DIR


def _atomic_json_write(path: Path, payload: Any) -> None:
    """原子写 JSON（先写临时文件再替换，避免读到半截）。"""
    tmp_file = path.with_suffix(path.suffix + ".tmp")
    tmp_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp_file.replace(path)

logger = logging.getLogger(__name__)

# ---------- 启发式规则常量（可配置） ----------
BOTTOM_REGION_RATIO = 0.8      # 文字中心高度需在画面下 20%（y/H > 0.8）
MIN_CONFIDENCE = 0.7           # 置信度阈值
MIN_CHARS = 3                  # 最少字符数
MIN_REPEAT_FRAMES = 2          # 至少在 2 个采样帧中出现
Y_CLUSTER_TOLERANCE = 0.05     # 垂直位置聚类容差（相对画面高度）
TEXT_SIMILARITY = 0.85         # 同一行跨帧匹配的文本相似度阈值


@dataclass
class Detection:
    """单帧中识别到的一个文字区域。"""

    text: str
    confidence: float
    # 中心点相对坐标（0~1）
    x_center: float
    y_center: float
    # 所在帧的时间戳（秒）
    timestamp: float = 0.0


@dataclass
class SubtitleLine:
    """一行烧录字幕（跨多帧的同一文本）。"""

    start: float
    end: float
    text: str
    confidence: float
    timestamps: list[float] = field(default_factory=list)
    # 平均垂直位置（相对画面高度），用于相邻行合并判断
    y_center: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "start": self.start,
            "end": self.end,
            "text": self.text,
            "confidence": round(self.confidence, 3),
        }


# ---------- 纯函数：启发式过滤 ----------

def filter_detections(
    detections: list[Detection],
    region: tuple[float, float] | None = None,
    apply_region: bool = True,
) -> list[Detection]:
    """启发式过滤：字幕区域 + 置信度 > 0.7 + 字符数 >= 3。

    Args:
        region: 字幕带范围 (y_min, y_max)（相对画面高度）；None 时用默认规则
            （画面下 20%）。字幕带由 detect_subtitle_zone 自动检测。
        apply_region: False 时完全不做区域过滤（全帧回退模式）。
    """
    kept: list[Detection] = []
    for det in detections:
        if apply_region:
            if region is not None:
                if not (region[0] <= det.y_center <= region[1]):
                    continue
            elif det.y_center < BOTTOM_REGION_RATIO:
                continue
        if det.confidence < MIN_CONFIDENCE:
            continue
        # 去除空白后统计字符数
        if len(re.sub(r"\s", "", det.text)) < MIN_CHARS:
            continue
        kept.append(det)
    return kept


# ---------- 字幕带自动检测（稀疏全帧探测） ----------

ZONE_Y_TOLERANCE = 0.08     # 垂直聚类容差（相对画面高度）
ZONE_MIN_PROBE_HITS = 0.3   # 至少 30% 的探测帧在该区域有文字
ZONE_MIN_DISTINCT_TEXTS = 3  # 区域内至少 3 种不同文本（内容随时间变化才是字幕）
ZONE_MARGIN = 0.04          # 字幕带上下各外扩的边距


def score_zone_candidates(probes: list[list[Detection]]) -> list[dict[str, Any]]:
    """给各垂直文字区域打分：帧命中率 × 内容变化率（字幕区应稳定有字且常变）。"""
    if len(probes) < 3:
        return []
    all_dets = [d for probe in probes for d in probe]
    if not all_dets:
        return []
    clusters: list[list[Detection]] = []
    for det in sorted(all_dets, key=lambda d: d.y_center):
        for cluster in clusters:
            if abs(det.y_center - cluster[0].y_center) <= ZONE_Y_TOLERANCE:
                cluster.append(det)
                break
        else:
            clusters.append([det])

    n_probes = len(probes)
    candidates: list[dict[str, Any]] = []
    for cluster in clusters:
        hit_frames = {d.timestamp for d in cluster}
        hit_rate = len(hit_frames) / n_probes
        if hit_rate < ZONE_MIN_PROBE_HITS:
            continue
        distinct: list[str] = []
        for d in cluster:
            if not any(_text_sim(d.text, t) >= TEXT_SIMILARITY for t in distinct):
                distinct.append(d.text)
        if len(distinct) < ZONE_MIN_DISTINCT_TEXTS:
            continue
        change_rate = min(1.0, len(distinct) / max(1, len(hit_frames)))
        # 真字幕会停留几帧再变；滚动正文常每帧都换。多样度与停留时长共同记分。
        avg_duration = len(hit_frames) / max(1, len(distinct))
        duration_score = min(1.0, avg_duration / 3.0)
        ys = [d.y_center for d in cluster]
        candidates.append({
            "y_min": max(0.0, min(ys) - ZONE_MARGIN),
            "y_max": min(1.0, max(ys) + ZONE_MARGIN),
            "hit_rate": hit_rate,
            "change_rate": change_rate,
            "avg_duration": avg_duration,
            "score": hit_rate * (0.5 + 0.5 * change_rate) * duration_score,
        })
    return sorted(candidates, key=lambda c: c["score"], reverse=True)


def detect_subtitle_zone(
    probes: list[list[Detection]],
) -> tuple[float, float] | None:
    """多区域时按内容变化率选最高分区；仍不明确才返回 None 退回全帧。"""
    candidates = score_zone_candidates(probes)
    if not candidates:
        return None
    best = candidates[0]
    if len(candidates) > 1:
        second = candidates[1]
        # 分数非常接近才视为不明确；一个区域明显更像字幕则直接采用
        if best["score"] - second["score"] < 0.05 and best["score"] < second["score"] * 1.2:
            return None
    return (best["y_min"], best["y_max"])


ZONE_STRATEGY_REGIONS = {
    "top": (0.0, 0.35),
    "bottom": (0.65, 1.0),
    "full": None,
}


def choose_subtitle_zone(
    probes: list[list[Detection]], strategy: str = "auto"
) -> tuple[float, float] | None:
    """按配置选择字幕带：auto 自动检测；top/bottom 强制区域；full 全帧。"""
    strategy = (strategy or "auto").lower()
    if strategy in ZONE_STRATEGY_REGIONS:
        return ZONE_STRATEGY_REGIONS[strategy]
    return detect_subtitle_zone(probes)


# ---------- 常驻文字过滤（标题/标语/广告条） ----------

PERSISTENT_COVERAGE = 0.6    # 覆盖超过 60% 采样帧 → 常驻元素
PERSISTENT_TEXT_SIMILARITY = 0.92  # 常驻文本相似度（比字幕行聚类的 0.85 更严格，避免误删内容相近的不同句子）


def filter_persistent_texts(
    detections: list[Detection], total_frames: int
) -> list[Detection]:
    """剔除画面常驻文字（标题/标语/广告/台标）。

    判定：同一位置（y ± 容差）+ 文本相似度 ≥ 0.92 的检测出现在 > 60% 的采样帧中。
    字幕行的后继文本会变化，不会在同一位置长期静止（内容变化率的体现）；
    长时间停留的真字幕（如停顿讲解）通常远低于 60% 覆盖。
    """
    if total_frames <= 0:
        return detections
    # 按（y 簇, 相似文本）聚合
    clusters: list[list[Detection]] = []
    for det in detections:
        for cluster in clusters:
            anchor = cluster[0]
            if (
                abs(det.y_center - anchor.y_center) <= ZONE_Y_TOLERANCE
                and _text_sim(det.text, anchor.text) >= PERSISTENT_TEXT_SIMILARITY
            ):
                cluster.append(det)
                break
        else:
            clusters.append([det])

    persistent_ids: set[int] = set()
    for cluster in clusters:
        frames_hit = {d.timestamp for d in cluster}
        if len(frames_hit) / total_frames > PERSISTENT_COVERAGE:
            persistent_ids.update(id(d) for d in cluster)

    return [d for d in detections if id(d) not in persistent_ids]


def _text_sim(a: str, b: str) -> float:
    """文本相似度（0~1），优先 rapidfuzz，缺失时用 difflib 兜底。"""
    try:
        from rapidfuzz import fuzz

        return fuzz.ratio(a, b) / 100.0
    except ImportError:
        import difflib

        return difflib.SequenceMatcher(None, a, b).ratio()


def merge_lines(detections: list[Detection]) -> list[SubtitleLine]:
    """把跨帧的检测结果聚合为字幕行。

    规则：按垂直位置（y_center 容差内）且文本相似度 >= 0.85 归为同一行；
    出现次数 < MIN_REPEAT_FRAMES 的行丢弃；start/end 取首末帧时间戳。
    """
    # 按时间排序
    dets = sorted(detections, key=lambda d: d.timestamp)
    clusters: list[list[Detection]] = []

    for det in dets:
        placed = False
        for cluster in clusters:
            anchor = cluster[0]
            if (
                abs(det.y_center - anchor.y_center) <= Y_CLUSTER_TOLERANCE
                and _text_sim(det.text, anchor.text) >= TEXT_SIMILARITY
            ):
                cluster.append(det)
                placed = True
                break
        if not placed:
            clusters.append([det])

    lines: list[SubtitleLine] = []
    for cluster in clusters:
        # 去重帧数（同一帧可能重复命中）
        frames = {d.timestamp for d in cluster}
        if len(frames) < MIN_REPEAT_FRAMES:
            continue
        # 文本取出现次数最多者，置信度取均值
        text = max({d.text for d in cluster}, key=lambda t: sum(1 for d in cluster if d.text == t))
        conf = sum(d.confidence for d in cluster) / len(cluster)
        timestamps = sorted(frames)
        lines.append(
            SubtitleLine(
                start=timestamps[0],
                end=timestamps[-1],
                text=text,
                confidence=conf,
                timestamps=timestamps,
                y_center=sum(d.y_center for d in cluster) / len(cluster),
            )
        )

    # 按出现时间排序输出
    lines.sort(key=lambda line: line.start)
    return merge_adjacent_same(lines)


def merge_adjacent_same(
    lines: list[SubtitleLine], max_gap: float = 1.0, max_y_diff: float = 0.1
) -> list[SubtitleLine]:
    """合并相邻且文本相同的行（同一行字幕在相邻采样点被分成多个簇的收尾修正）。

    要求垂直位置接近（避免把上下两行同文本字幕错误合并，如双语同文场景）。

    Args:
        max_gap: 相邻行允许的最大时间间隙（秒），覆盖采样间隔内的空档
        max_y_diff: 允许的垂直位置差（相对画面高度）
    """
    merged: list[SubtitleLine] = []
    for line in lines:
        if (
            merged
            and line.text == merged[-1].text
            and line.start - merged[-1].end <= max_gap
            and abs(line.y_center - merged[-1].y_center) <= max_y_diff
        ):
            prev = merged[-1]
            prev.end = max(prev.end, line.end)
            prev.timestamps.extend(line.timestamps)
            prev.confidence = max(prev.confidence, line.confidence)
        else:
            merged.append(line)
    return merged


# ---------- OCR 引擎封装 ----------

class _PaddleBackend:
    """PaddleOCR 3.x 后端（CPU，模型缓存在 data/models 下）。

    模型选择说明：默认 medium/server 级模型在 CPU 上每帧 ~30s（病态慢），
    mobile 级模型（PP-OCRv5_mobile_det/rec）每帧 ~1~4s，字幕场景精度足够。
    """

    name = "paddleocr"

    # CPU 用 mobile 级模型（可通过修改此处换成 PP-OCRv5_server_det 等更准但更慢的模型）
    DET_MODEL = "PP-OCRv5_mobile_det"
    REC_MODEL = "PP-OCRv5_mobile_rec"

    def __init__(self) -> None:
        import os

        # PaddleX 模型缓存目录指向 data/models（须在 import paddleocr 前设置）
        MODELS_DIR.mkdir(parents=True, exist_ok=True)
        os.environ.setdefault("PADDLE_PDX_CACHE_HOME", str(MODELS_DIR / "paddle"))
        # paddlepaddle 3.3.1 Windows 版 oneDNN 有 bug（ConvertPirAttribute2RuntimeAttribute
        # NotImplementedError），禁用 MKLDNN 走纯 CPU 推理
        os.environ.setdefault("PADDLE_PDX_ENABLE_MKLDNN_BYDEFAULT", "False")

        from paddleocr import PaddleOCR

        # 关闭文档方向分类/矫正/文本行方向，只保留检测+识别，CPU 上更快
        self._ocr = PaddleOCR(
            lang="ch",
            use_doc_orientation_classify=False,
            use_doc_unwarping=False,
            use_textline_orientation=False,
            text_detection_model_name=self.DET_MODEL,
            text_recognition_model_name=self.REC_MODEL,
        )

    def recognize(self, image_path: str) -> list[tuple[list[list[float]], str, float]]:
        """返回 [(bbox四点, text, confidence), ...]。"""
        results = self._ocr.predict(input=image_path)
        out: list[tuple[list[list[float]], str, float]] = []
        for res in results or []:
            # PaddleOCR 3.x：结果为 dict 式对象，含 rec_polys/rec_texts/rec_scores
            polys = res.get("rec_polys") if hasattr(res, "get") else None
            texts = res.get("rec_texts") if hasattr(res, "get") else None
            scores = res.get("rec_scores") if hasattr(res, "get") else None
            if polys is None or texts is None or scores is None:
                continue
            for box, text, conf in zip(polys, texts, scores):
                box_list = [[float(p[0]), float(p[1])] for p in box]
                out.append((box_list, str(text), float(conf)))
        return out


class _EasyOCRBackend:
    """EasyOCR 后端（CPU，模型存 data/models）。"""

    name = "easyocr"

    def __init__(self) -> None:
        import easyocr

        MODELS_DIR.mkdir(parents=True, exist_ok=True)
        self._reader = easyocr.Reader(
            ["ch_sim", "en"], gpu=False, model_storage_directory=str(MODELS_DIR / "easyocr")
        )

    def recognize(self, image_path: str) -> list[tuple[list[list[float]], str, float]]:
        results = self._reader.readtext(image_path)
        return [(box, text, float(conf)) for box, text, conf in results]


def _load_backend(timeout_hint: str = "") -> Any:
    """按优先级加载 OCR 引擎；都不可用则抛出带提示的异常。"""
    try:
        backend = _PaddleBackend()
        logger.info("OCR 引擎：PaddleOCR（CPU）")
        return backend
    except Exception as exc:
        logger.warning("PaddleOCR 不可用（%s），尝试 EasyOCR", exc)
    try:
        backend = _EasyOCRBackend()
        logger.info("OCR 引擎：EasyOCR（CPU）")
        return backend
    except Exception as exc:
        raise RuntimeError(
            "OCR 引擎不可用：PaddleOCR 与 EasyOCR 均加载失败。"
            "请检查 apps/server/.venv 中的安装（pip install paddlepaddle paddleocr 或 pip install easyocr）。"
            f"EasyOCR 错误：{exc}"
        ) from exc


# ---------- 提取器 ----------

# ---------- 子进程进度映射 ----------

def map_worker_progress(data: dict[str, Any]) -> tuple[float, str]:
    """把 worker 进度 JSON 映射为 (OCR 阶段内百分比 0~100, 阶段文案)。

    - 探测期（phase="probe"）：占 0~10%，文案「正在检测字幕区域（探测帧 x/y）」
    - 主采样期（phase="ocr" 或无 phase 字段的旧版兼容）：占 10%~97%
    - 完成（done=True）：97%，「合并与登记字幕行」
    """
    if data.get("done"):
        return 97.0, "合并与登记字幕行"
    phase = data.get("phase", "ocr")
    total = data.get("total", 0) or 0
    if phase == "probe":
        probe_done = data.get("probe_done", 0)
        probe_total = data.get("probe_total", 0) or 1
        return (
            probe_done / probe_total * 10.0,
            f"正在检测字幕区域（探测帧 {probe_done}/{probe_total}）",
        )
    # 主采样（旧版 worker 无 phase 字段时同样走这里，向后兼容）
    frame = data.get("frame", 0)
    if total <= 0:
        return 0.0, "OCR 识别字幕中"
    return 10.0 + frame / total * 87.0, f"OCR 识别字幕中（{frame}/{total} 帧）"


class SubtitleOCRExtractor:
    """烧录字幕 OCR 提取器。"""

    def __init__(
        self,
        sample_interval: float = 0.8,
        frame_timeout: int = 60,
        backend: Any | None = None,
    ) -> None:
        """
        Args:
            sample_interval: 采样间隔（秒），0.5~1.0 之间
            frame_timeout: 单帧 OCR 超时提示（秒，仅用于日志告警）
            backend: 可注入自定义 OCR 后端（测试用）；None 则自动加载
        """
        self.sample_interval = max(0.5, min(1.0, sample_interval))
        self.frame_timeout = frame_timeout
        self._backend = backend  # 延迟加载，extract 时才初始化

    @property
    def backend(self) -> Any:
        if self._backend is None:
            self._backend = _load_backend()
        return self._backend

    # ---------- 帧采样 ----------

    def sample_frames(self, video_path: str, work_dir: Path) -> list[tuple[float, str]]:
        """用 ffmpeg 按固定间隔采样帧，返回 [(时间戳秒, 图片路径), ...]。"""
        frames_dir = work_dir / "ocr_frames"
        frames_dir.mkdir(parents=True, exist_ok=True)
        fps = 1.0 / self.sample_interval
        pattern = str(frames_dir / "f%06d.jpg")
        cmd = [
            get_ffmpeg(),
            "-y",
            "-i", video_path,
            "-vf", f"fps={fps}",
            "-q:v", "3",
            pattern,
        ]
        proc = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg 帧采样失败：{proc.stderr[-500:]}")

        frames = sorted(frames_dir.glob("f*.jpg"))
        # 第 n 帧（从 1 开始）对应时间戳 (n-1) * interval
        return [((i) * self.sample_interval, str(p)) for i, p in enumerate(frames)]

    # ---------- 单帧识别 ----------

    def ocr_frame(self, image_path: str, timestamp: float) -> list[Detection]:
        """识别一帧中的文字区域，转成 Detection 列表（相对坐标）。"""
        from PIL import Image

        with Image.open(image_path) as img:
            width, height = img.size

        start = time.monotonic()
        results = self.backend.recognize(image_path)
        elapsed = time.monotonic() - start
        if elapsed > self.frame_timeout:
            logger.warning("单帧 OCR 耗时 %.1f 秒（超过 %ds 提示阈值）", elapsed, self.frame_timeout)

        detections: list[Detection] = []
        for box, text, conf in results:
            xs = [p[0] for p in box]
            ys = [p[1] for p in box]
            detections.append(
                Detection(
                    text=text.strip(),
                    confidence=conf,
                    x_center=sum(xs) / len(xs) / max(width, 1),
                    y_center=sum(ys) / len(ys) / max(height, 1),
                    timestamp=timestamp,
                )
            )
        return detections

    # ---------- 主流程（子进程架构） ----------

    def extract(
        self,
        video_path: str,
        progress_cb: Any | None = None,
        frame_timeout: int = 90,
        work_dir: Path | None = None,
        should_cancel: Any | None = None,
    ) -> list[dict[str, Any]]:
        """在独立子进程中跑 OCR 主循环，父进程只轮询进度文件。

        设计要点：
        - 子进程执行采样+识别，主进程事件循环/线程不再被 CPU 密集计算拖死；
        - 子进程每帧原子写进度 JSON 与检测 checkpoint，父进程读文件推进度、看心跳；
        - 心跳超时 → 杀掉子进程，跳过该帧从下一帧续跑；子进程崩溃 → 从最后帧续跑；
        - work_dir 持久化时（data/videos/{id}/ocr_work/）：断点状态跨任务保留，
          任务被取消后可从断点继续；
        - should_cancel: 可选回调 fn() -> bool，返回 True 时杀掉子进程并抛
          TaskCancelledError（断点已保留）。

        Args:
            video_path: 视频路径
            progress_cb: 可选进度回调 fn(percent, frame_idx, total, stage)
            frame_timeout: 单帧心跳超时（秒）
            work_dir: 断点工作目录；None 用临时目录（完成后丢弃）
            should_cancel: 取消检查回调（任务系统接入）
        """
        logger.info("开始 OCR 字幕提取（子进程模式）：%s", video_path)
        # 断点目录：显式 work_dir 或临时目录
        tmp_ctx = None
        if work_dir is not None:
            work_dir.mkdir(parents=True, exist_ok=True)
            tmp_dir = work_dir
        else:
            tmp_ctx = tempfile.TemporaryDirectory(prefix="echolearn_ocr_")
            tmp_dir = Path(tmp_ctx.name)
        try:
            result_file = tmp_dir / "result.json"
            progress_file = tmp_dir / "progress.json"
            state_file = tmp_dir / "ocr_state.json"

            # 断点恢复：上次中断的位置
            next_frame = 0
            if state_file.exists():
                try:
                    next_frame = int(
                        json.loads(state_file.read_text(encoding="utf-8")).get("next_frame", 0)
                    )
                    if next_frame > 0:
                        logger.info("发现断点：从第 %d 帧续跑", next_frame)
                except (json.JSONDecodeError, OSError, ValueError):
                    next_frame = 0

            skipped: list[int] = []
            total = 0
            final_lines: list[dict[str, Any]] | None = None

            while final_lines is None:
                # 每次监督前保存当前断点（供崩溃/取消后跨任务恢复）
                _atomic_json_write(state_file, {"next_frame": next_frame})
                log_handle = open(LOGS_DIR / "ocr_worker.log", "a", encoding="utf-8")
                proc = self._spawn_worker(
                    video_path, result_file, progress_file, next_frame, log_handle
                )
                try:
                    final_lines, next_frame, total = self._supervise(
                        proc, progress_file, next_frame, skipped, frame_timeout,
                        progress_cb, should_cancel,
                    )
                finally:
                    log_handle.close()

            # 完成：清除断点状态（下次重新提取从头开始）
            state_file.unlink(missing_ok=True)
            if skipped:
                logger.warning("OCR 跳过卡死帧：%s", skipped)
            logger.info(
                "OCR 提取完成：%d 行字幕（%d 帧，跳过 %d 帧）",
                len(final_lines), total, len(skipped),
            )
            return final_lines
        finally:
            if tmp_ctx is not None:
                tmp_ctx.cleanup()

    def _spawn_worker(
        self,
        video_path: str,
        result_file: Path,
        progress_file: Path,
        start_frame: int,
        log_handle: Any,
    ) -> subprocess.Popen:
        """启动 OCR 工作子进程（stderr 落盘到 data/logs/ocr_worker.log，崩溃可查 traceback）。"""
        server_root = Path(__file__).resolve().parents[3]
        cmd = [
            sys.executable,
            "-m", "app.services.subtitle.ocr_worker",
            video_path, str(result_file), str(progress_file), str(start_frame),
        ]
        env = {**os.environ, "PYTHONUTF8": "1", "PYTHONIOENCODING": "utf-8"}
        logger.info("启动 OCR 子进程（从第 %d 帧）", start_frame)
        return subprocess.Popen(
            cmd, cwd=str(server_root), env=env,
            stdout=subprocess.DEVNULL, stderr=log_handle,
        )

    def _supervise(
        self,
        proc: subprocess.Popen,
        progress_file: Path,
        start_frame: int,
        skipped: list[int],
        frame_timeout: int,
        progress_cb: Any | None,
        should_cancel: Any | None = None,
    ) -> tuple[list[dict[str, Any]] | None, int, int]:
        """监控子进程：推进度、查心跳、超时杀进程并返回续跑位置。

        Returns:
            (完成时的行列表或 None, 下次续跑起始帧, 总帧数)
        """
        last_frame = start_frame
        last_change = time.monotonic()
        last_seen_update = 0.0
        total = 0

        while True:
            if progress_file.exists():
                try:
                    data = json.loads(progress_file.read_text(encoding="utf-8"))
                    total = data.get("total", total)
                    # 断点续跑的关键：每轮读到进度就更新最后帧号
                    last_frame = max(last_frame, int(data.get("frame", last_frame)))
                    # 心跳判定：updated_at 变化即活着（探测阶段 frame 不前进也正常）
                    updated_at = float(data.get("updated_at", 0) or 0)
                    if updated_at != last_seen_update:
                        last_seen_update = updated_at
                        last_change = time.monotonic()
                        if progress_cb:
                            percent, stage = map_worker_progress(data)
                            progress_cb(percent, last_frame, total, stage)
                    if data.get("done"):
                        proc.wait(timeout=10)
                        return data.get("lines", []), last_frame, total
                except (json.JSONDecodeError, OSError, ValueError):
                    pass  # 写入中途读到半截，下一轮再读

            # 取消检查：杀子进程并抛出（断点状态已由 extract 保存）
            if should_cancel is not None and should_cancel():
                logger.warning("任务被取消：杀掉 OCR 子进程（第 %d 帧处中断）", last_frame)
                proc.kill()
                proc.wait(timeout=10)
                from app.tasks.manager import TaskCancelledError

                raise TaskCancelledError()

            exit_code = proc.poll()
            if exit_code is not None:
                # 子进程退出但未标记 done（崩溃）：从最后位置续跑
                logger.error("OCR 子进程异常退出（code=%s），从第 %d 帧续跑", exit_code, last_frame)
                return None, last_frame, total

            if time.monotonic() - last_change > frame_timeout:
                # 心跳超时：卡死帧 = last_frame（已完成 last_frame 帧，正在处理它）
                stuck = last_frame
                logger.warning(
                    "第 %d 帧超过 %ds 无进展，杀掉子进程并跳过该帧", stuck + 1, frame_timeout
                )
                skipped.append(stuck)
                proc.kill()
                proc.wait(timeout=10)
                return None, stuck + 1, total

            time.sleep(0.5)


def detect_language(text: str) -> str:
    """简单语言检测：含 CJK 字符视为中文，否则英文。"""
    return "zh" if re.search(r"[一-鿿]", text) else "en"
