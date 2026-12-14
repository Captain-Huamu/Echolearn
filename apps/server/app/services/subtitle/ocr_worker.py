"""OCR 工作子进程入口：python -m app.services.subtitle.ocr_worker <video> <result.json> <progress.json> [start_frame]

设计说明（OCR 架构修复 + 字幕带自适配）：
- OCR 主循环在独立子进程中执行，避免阻塞后端事件循环（GIL 饿死问题）；
- 每处理完一帧就把进度与中间结果原子写入 JSON 文件（父进程据此推进度/看心跳）；
- 字幕带自适配：先稀疏全帧探测（每 ~8 秒一帧）统计文字垂直分布 + 内容变化率，
  自动确定字幕区域；主采样只扫该区域（保持速度）；失败则退回全帧扫描；
- 常驻文字过滤：同一位置同文本覆盖 >60% 帧的视为标题/广告等常驻元素，剔除；
- start_frame 支持从断点续跑（父进程检测到卡死帧后杀掉子进程，从下一帧重启）。
"""

import json
import logging
import sys
import tempfile
import time
from pathlib import Path

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [ocr-worker] %(levelname)s %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("ocr_worker")

# 默认字幕区域：画面下部 35%（探测失败时的裁剪基准；再失败才全帧）
BOTTOM_CROP_RATIO = 0.35
# 稀疏探测：每 10 个采样帧取 1 个（0.8s 采样 → 每 8 秒一帧）
PROBE_EVERY = 10


def _crop(image_path: str, out_path: str, y0: float, y1: float) -> tuple[int, int]:
    """把帧裁剪到 [y0, y1]（相对高度）区域，返回 (原图宽, 原图高) 供坐标换算。"""
    from PIL import Image

    with Image.open(image_path) as img:
        w, h = img.size
        img.crop((0, int(h * y0), w, int(h * y1))).save(out_path, quality=90)
        return w, h


def _ocr_region(backend, image_path: str, crop_path: str,
                region: tuple[float, float] | None, timestamp: float):
    """对一帧的指定区域（None=全帧）做 OCR，返回全帧坐标系的 Detection 列表。"""
    from app.services.subtitle.ocr import Detection

    if region is None:
        results = backend.recognize(image_path)
        from PIL import Image

        with Image.open(image_path) as img:
            w, h = img.size
        y0, y1 = 0.0, 1.0
    else:
        y0, y1 = region
        w, h = _crop(image_path, crop_path, y0, y1)
        results = backend.recognize(crop_path)

    span = y1 - y0
    detections = []
    for box, text, conf in results:
        xs = [p[0] for p in box]
        ys = [p[1] for p in box]
        detections.append(
            Detection(
                text=text.strip(),
                confidence=conf,
                x_center=sum(xs) / len(xs) / max(w, 1),
                # 区域图 y → 全帧 y
                y_center=y0 + (sum(ys) / len(ys) / max(h * span, 1)) * span,
                timestamp=timestamp,
            )
        )
    return detections


def main() -> None:
    from app.services.subtitle.ocr import (
        Detection,
        SubtitleOCRExtractor,
        choose_subtitle_zone,
        filter_detections,
        filter_persistent_texts,
        merge_lines,
    )

    video_path, result_path, progress_path = sys.argv[1], sys.argv[2], sys.argv[3]
    start_frame = int(sys.argv[4]) if len(sys.argv) > 4 else 0

    extractor = SubtitleOCRExtractor()
    backend = extractor.backend  # 初始化引擎（打印引擎名）
    logger.info("引擎就绪：%s，从第 %d 帧开始", backend.name, start_frame)

    # 断点续跑：读取已有部分结果
    result_file = Path(result_path)
    all_detections: list[dict] = []
    if start_frame > 0 and result_file.exists():
        prev = json.loads(result_file.read_text(encoding="utf-8"))
        all_detections = prev.get("detections", [])
        logger.info("恢复已有检测结果：%d 条", len(all_detections))

    with tempfile.TemporaryDirectory(prefix="ocr_worker_") as tmp:
        tmp_dir = Path(tmp)
        frames = extractor.sample_frames(video_path, tmp_dir)
        total = len(frames)
        logger.info("采样帧数：%d", total)

        progress_file = Path(progress_path)

        def _atomic_write(path: Path, payload: dict) -> None:
            """原子写 JSON（先写临时文件再替换，避免父进程读到半截）。"""
            tmp_file = path.with_suffix(path.suffix + ".tmp")
            tmp_file.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp_file.replace(path)

        def report(frame_idx: int, done: bool = False,
                   phase: str = "ocr", probe_done: int = 0, probe_total: int = 0) -> None:
            """写进度与中间结果（父进程的心跳与进度来源）。

            phase="probe"：字幕带探测阶段（frame 固定为 0，进度看 probe_done/probe_total）；
            phase="ocr"：主采样阶段（进度看 frame/total）。
            性能：lines 合并是 O(n) 操作，只在完成或每 20 帧做一次（避免每帧 O(n²) 总开销）；
            检测 checkpoint 每帧都写（断点续跑依赖）。
            """
            payload: dict[str, Any] = {
                "phase": phase,
                "probe_done": probe_done,
                "probe_total": probe_total,
                "frame": frame_idx,
                "total": total,
                "done": done,
                "updated_at": time.time(),
            }
            if done or frame_idx % 20 == 0:
                lines = merge_lines([Detection(**d) for d in all_detections])
                payload["lines"] = [line.to_dict() for line in lines]
            _atomic_write(progress_file, payload)
            _atomic_write(result_file, {"detections": all_detections})

        # ---- 阶段 1：稀疏全帧探测，自动确定字幕带（断点续跑时跳过） ----
        zone: tuple[float, float] | None = None
        llm_persistent: list[str] = []  # LLM 判断出的常驻文本（阶段 3 过滤用）
        if start_frame == 0 and total >= PROBE_EVERY * 2:
            logger.info("字幕带探测：每 %d 帧全帧 OCR 一次", PROBE_EVERY)
            probes: list[list[Detection]] = []
            probe_total = (total + PROBE_EVERY - 1) // PROBE_EVERY
            for pi, i in enumerate(range(0, total, PROBE_EVERY)):
                ts, image_path = frames[i]
                t0 = time.monotonic()
                dets = _ocr_region(backend, image_path, "", None, ts)
                probes.append([d for d in dets if d.confidence >= 0.7
                               and len(d.text.replace(" ", "")) >= 3])
                logger.info("探测帧 %d/%d 耗时%.1fs", pi + 1, probe_total, time.monotonic() - t0)
                # 心跳 + 探测进度（frame=0 表示还在探测阶段，进度看 probe_done）
                report(0, phase="probe", probe_done=pi + 1, probe_total=probe_total)
            strategy = "auto"
            try:
                from app.models.database import SessionLocal
                from app.services.settings_service import get_setting

                with SessionLocal() as settings_db:
                    strategy = get_setting(settings_db, "ocr.zone_strategy") or "auto"
            except Exception as exc:
                logger.warning("读取字幕区域策略失败，按 auto：%s", exc)
            zone = choose_subtitle_zone(probes, strategy)
            logger.info("字幕区域策略：%s", strategy)
            if strategy == "auto" and zone is None:
                # 规则检测失败：LLM 兜底判断（可用时；失败保持全帧回退）
                try:
                    from app.services.subtitle.llm_clean import judge_zone_llm, llm_available

                    if llm_available():
                        from app.services.llm.factory import create_default_provider

                        provider = create_default_provider()
                        probe_dicts = [
                            [{"text": d.text, "y_center": d.y_center, "confidence": d.confidence}
                             for d in probe]
                            for probe in probes
                        ]
                        zone, llm_persistent = judge_zone_llm(probe_dicts, provider)
                        if zone:
                            logger.info("LLM 字幕带判断成功：y %.2f ~ %.2f", zone[0], zone[1])
                except Exception as exc:
                    logger.warning("LLM 字幕带判断失败（保持全帧回退）：%s", exc)
            if zone:
                logger.info("字幕带检测成功：y %.2f ~ %.2f", zone[0], zone[1])
            else:
                logger.info("字幕带检测失败/不明确，退回全帧扫描")

        # ---- 阶段 2：主采样（只扫字幕带 / 全帧回退） ----
        # 主采样裁剪区域：检测到字幕带则用它（加 margin 已含）；否则全帧
        main_region: tuple[float, float] | None = zone  # None = 全帧
        for i in range(start_frame, total):
            ts, image_path = frames[i]
            t0 = time.monotonic()
            dets = _ocr_region(backend, image_path, str(tmp_dir / f"crop_{i:06d}.jpg"),
                               main_region, ts)
            # 区域过滤已由「字幕带裁剪」或「全帧回退」决定，此处不再二次过滤
            kept = filter_detections(dets, apply_region=False)
            all_detections.extend(
                {
                    "text": d.text, "confidence": d.confidence,
                    "x_center": d.x_center, "y_center": d.y_center, "timestamp": d.timestamp,
                }
                for d in kept
            )
            elapsed = time.monotonic() - t0
            logger.info("第%d/%d帧 耗时%.1fs 检测%d框 保留%d",
                        i + 1, total, elapsed, len(dets), len(kept))
            report(i + 1)

        # ---- 阶段 3：常驻文字过滤（标题/广告条） ----
        before = len(all_detections)
        dets = filter_persistent_texts(
            [Detection(**d) for d in all_detections], total
        )
        # LLM 判断出的常驻文本也一并过滤
        if llm_persistent:
            from app.services.subtitle.llm_clean import filter_by_persistent_texts

            kept_dets = filter_by_persistent_texts(
                [{"text": d.text, "start": d.timestamp, "end": d.timestamp} for d in dets],
                llm_persistent,
            )
            kept_texts = {k["text"] for k in kept_dets}
            dets = [d for d in dets if d.text in kept_texts]
        removed = before - len(dets)
        if removed:
            logger.info("常驻文字过滤：剔除 %d 条检测（标题/广告等）", removed)
        all_detections = [
            {"text": d.text, "confidence": d.confidence,
             "x_center": d.x_center, "y_center": d.y_center, "timestamp": d.timestamp}
            for d in dets
        ]

        report(total, done=True)
        logger.info("完成：%d 帧", total)


if __name__ == "__main__":
    main()
