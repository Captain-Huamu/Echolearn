"""字幕导出：从 Segment/SegmentText 生成 SRT/VTT 文件到 data/exports/。

- 可选任意几条轨（按 kind 选择）；
- 格式：srt / vtt / ass；
- 模式：merged（双语合并：每句 cue 内多行，每轨一行）/ separate（每轨一个文件）。
"""

import logging
from pathlib import Path
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.paths import DATA_DIR
from app.models import Segment, SegmentText, SubtitleTrack

logger = logging.getLogger(__name__)

EXPORTS_DIR = DATA_DIR / "exports"


def _fmt_ts(seconds: float, vtt: bool = False) -> str:
    """秒 → SRT（00:00:01,500）或 VTT（00:00:01.500）时间戳。"""
    ms = int(round(seconds * 1000))
    h, rem = divmod(ms, 3600_000)
    m, rem = divmod(rem, 60_000)
    s, millis = divmod(rem, 1000)
    sep = "." if vtt else ","
    return f"{h:02d}:{m:02d}:{s:02d}{sep}{millis:03d}"


def _render(segments: list[dict[str, Any]], fmt: str) -> str:
    """渲染 cues 列表为 SRT/VTT/ASS 文本。segments: [{start,end,lines:[...]}]"""
    if fmt == "ass":
        return _render_ass(segments)
    vtt = fmt == "vtt"
    out: list[str] = []
    if vtt:
        out.append("WEBVTT\n")
    for i, seg in enumerate(segments, start=1):
        if not vtt:
            out.append(str(i))
        out.append(f"{_fmt_ts(seg['start'], vtt)} --> {_fmt_ts(seg['end'], vtt)}")
        out.extend(seg["lines"])
        out.append("")
    return "\n".join(out)


def _fmt_ass_ts(seconds: float) -> str:
    """秒 → ASS 时间戳（H:MM:SS.cc，厘秒）。"""
    cs = int(round(seconds * 100))
    h, rem = divmod(cs, 3600_00)
    m, rem = divmod(rem, 60_00)
    s, centis = divmod(rem, 100)
    return f"{h:d}:{m:02d}:{s:02d}.{centis:02d}"


def _render_ass(segments: list[dict[str, Any]]) -> str:
    """渲染 cues 为 ASS 文本（多轨用 \\N 换行）。"""
    out = [
        "[Script Info]",
        "ScriptType: v4.00+",
        "",
        "[V4+ Styles]",
        "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, "
        "BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, "
        "BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding",
        "Style: Default,Arial,20,&H00FFFFFF,&H000000FF,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,2,2,2,10,10,10,1",
        "",
        "[Events]",
        "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text",
    ]
    for seg in segments:
        text = "\\N".join(seg["lines"])
        out.append(
            f"Dialogue: 0,{_fmt_ass_ts(seg['start'])},{_fmt_ass_ts(seg['end'])},"
            f"Default,,0,0,0,,{text}"
        )
    return "\n".join(out)


def export_subtitles(
    db: Session,
    video_id: int,
    kinds: list[str],
    fmt: str = "srt",
    mode: str = "merged",
) -> list[str]:
    """导出字幕文件，返回生成的文件路径列表。

    Raises:
        RuntimeError: 参数非法或没有对齐数据。
    """
    if fmt not in ("srt", "vtt", "ass"):
        raise RuntimeError(f"不支持的格式：{fmt}（支持 srt/vtt/ass）")
    if mode not in ("merged", "separate"):
        raise RuntimeError(f"不支持的导出模式：{mode}（支持 merged/separate）")

    # 查轨道
    tracks = db.scalars(
        select(SubtitleTrack).where(
            SubtitleTrack.video_id == video_id, SubtitleTrack.kind.in_(kinds)
        )
    ).all()
    if not tracks:
        raise RuntimeError(f"所选字幕轨不存在：{kinds}")
    track_by_id = {t.id: t for t in tracks}

    # 查片段与文本
    segments = db.scalars(
        select(Segment).where(Segment.video_id == video_id).order_by(Segment.index)
    ).all()
    if not segments:
        raise RuntimeError("尚未生成对齐片段（请先执行 POST /videos/{id}/align）")

    texts = db.scalars(
        select(SegmentText).where(
            SegmentText.segment_id.in_([s.id for s in segments]),
            SegmentText.track_id.in_(list(track_by_id)),
        )
    ).all()
    # (segment_id, track_id) → text
    text_map: dict[tuple[int, int], str] = {(t.segment_id, t.track_id): t.text for t in texts}

    EXPORTS_DIR.mkdir(parents=True, exist_ok=True)
    written: list[str] = []

    if mode == "merged":
        # 双语合并：每句 cue 内按 kinds 顺序各轨一行
        ordered_tracks = [t for k in kinds for t in tracks if t.kind == k]
        cues = []
        for seg in segments:
            lines = [
                text_map[(seg.id, t.id)]
                for t in ordered_tracks
                if text_map.get((seg.id, t.id))
            ]
            if lines:
                cues.append({"start": seg.start, "end": seg.end, "lines": lines})
        out_path = EXPORTS_DIR / f"video{video_id}_merged_{'_'.join(kinds)}.{fmt}"
        out_path.write_text(_render(cues, fmt), encoding="utf-8")
        written.append(str(out_path))
    else:
        # 分开导出：每轨一个文件
        for t in tracks:
            cues = []
            for seg in segments:
                text = text_map.get((seg.id, t.id))
                if text:
                    cues.append({"start": seg.start, "end": seg.end, "lines": [text]})
            out_path = EXPORTS_DIR / f"video{video_id}_{t.kind}.{fmt}"
            out_path.write_text(_render(cues, fmt), encoding="utf-8")
            written.append(str(out_path))

    logger.info("字幕导出完成：video=%d fmt=%s mode=%s → %d 个文件", video_id, fmt, mode, len(written))
    return written
