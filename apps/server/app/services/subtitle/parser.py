"""字幕解析器：抽象基类 + 注册表（架构原则第 1 条）。

支持格式：B 站 JSON CC 字幕（.json）、SRT、VTT、ASS/SSA、json3（YouTube/B站 yt-dlp 格式）。
统一输出内部结构：[{"start": 秒, "end": 秒, "text": 文本}, ...]

选择解析器：先按文件扩展名，歧义时按内容嗅探（如 .json 可能是 B站 CC 也可能是其他 JSON）。
"""

import json
import logging
import re
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

SubtitleLines = list[dict[str, Any]]


def _ts_to_seconds(ts: str) -> float:
    """把 00:01:02,500 / 00:01:02.500 / 0:01:02.50 转成秒。"""
    ts = ts.strip().replace(",", ".")
    parts = ts.split(":")
    hours, minutes = 0.0, 0.0
    if len(parts) == 3:
        hours, minutes, secs = parts
    elif len(parts) == 2:
        minutes, secs = parts
    else:
        secs = parts[0]
    return float(hours) * 3600 + float(minutes) * 60 + float(secs)


def _clean_text(text: str) -> str:
    """去掉样式标签与多余空白。"""
    text = re.sub(r"<[^>]+>", "", text)          # HTML/VTT 标签
    text = re.sub(r"\\{[^}]*\\}", "", text)      # ASS 覆盖代码（残留防御）
    text = re.sub(r"\{[^}]*\}", "", text)        # ASS 覆盖代码
    text = text.replace("\\N", " ").replace("\\n", " ")  # ASS 换行
    return re.sub(r"\s+", " ", text).strip()


class BaseSubtitleParser(ABC):
    """字幕解析器抽象基类。"""

    #: 解析器标识
    name: str = ""
    #: 关联扩展名（小写，含点）
    extensions: tuple[str, ...] = ()

    @abstractmethod
    def sniff(self, content: str) -> bool:
        """内容嗅探：判断内容是否属于本格式。"""

    @abstractmethod
    def parse(self, content: str) -> SubtitleLines:
        """解析内容为统一行结构。"""

    def parse_file(self, path: str | Path) -> SubtitleLines:
        content = Path(path).read_text(encoding="utf-8", errors="replace")
        return self.parse(content)


class SrtParser(BaseSubtitleParser):
    """SRT 字幕。"""

    name = "srt"
    extensions = (".srt",)

    # 小时位可选（VTT 允许 mm:ss.mmm 短格式）
    _TIMECODE = re.compile(
        r"(\d{1,2}:\d{2}(?::\d{2})?[,.]\d{1,3})\s*-->\s*(\d{1,2}:\d{2}(?::\d{2})?[,.]\d{1,3})"
    )

    def sniff(self, content: str) -> bool:
        return bool(self._TIMECODE.search(content)) and not content.lstrip().startswith("WEBVTT")

    def parse(self, content: str) -> SubtitleLines:
        lines: SubtitleLines = []
        for block in re.split(r"\n\s*\n", content):
            m = self._TIMECODE.search(block)
            if not m:
                continue
            text_lines = [
                ln for ln in block.strip().splitlines()
                if ln.strip() and "-->" not in ln and not ln.strip().isdigit()
            ]
            text = _clean_text(" ".join(text_lines))
            if not text:
                continue
            lines.append(
                {"start": _ts_to_seconds(m.group(1)), "end": _ts_to_seconds(m.group(2)), "text": text}
            )
        return lines


class VttParser(BaseSubtitleParser):
    """WebVTT 字幕。"""

    name = "vtt"
    extensions = (".vtt",)

    def sniff(self, content: str) -> bool:
        return content.lstrip().startswith("WEBVTT")

    def parse(self, content: str) -> SubtitleLines:
        # VTT 与 SRT 结构相近：去掉头部 WEBVTT 标记后先复用 SRT 逻辑
        body = re.sub(r"^\s*WEBVTT[^\n]*\n", "", content)
        lines = SrtParser().parse(body)
        if lines:
            return lines
        # VTT 时间行可能带定位参数（如 align:start position:0%）或省略小时位，补一遍宽松解析
        for m in re.finditer(
            r"(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{1,3})\s*-->\s*(\d{1,2}:\d{2}(?::\d{2})?[.,]\d{1,3})[^\n]*\n((?:[^\n]+\n?)+?)(?=\n\s*\n|\s*$)",
            body,
        ):
            text = _clean_text(m.group(3))
            if text:
                lines.append(
                    {
                        "start": _ts_to_seconds(m.group(1)),
                        "end": _ts_to_seconds(m.group(2)),
                        "text": text,
                    }
                )
        return lines


class AssParser(BaseSubtitleParser):
    """ASS/SSA 字幕：只解析 [Events] 段的 Dialogue 行。"""

    name = "ass"
    extensions = (".ass", ".ssa")

    def sniff(self, content: str) -> bool:
        return "[Script Info]" in content and "Dialogue:" in content

    def parse(self, content: str) -> SubtitleLines:
        lines: SubtitleLines = []
        fmt: list[str] = []
        in_events = False
        for raw in content.splitlines():
            line = raw.strip()
            if line.startswith("[") :
                in_events = line.lower() == "[events]"
                continue
            if not in_events:
                continue
            if line.lower().startswith("format:"):
                fmt = [c.strip().lower() for c in line[7:].split(",")]
            elif line.lower().startswith("dialogue:"):
                if not fmt:
                    # 无 Format 时按默认 ASS 列序
                    fmt = ["layer", "start", "end", "style", "name", "marginl", "marginr", "marginv", "effect", "text"]
                values = line[9:].split(",", len(fmt) - 1)
                row = dict(zip(fmt, [v.strip() for v in values]))
                text = _clean_text(row.get("text", ""))
                if not text:
                    continue
                try:
                    lines.append(
                        {
                            "start": _ts_to_seconds(row.get("start", "0:00:00.00")),
                            "end": _ts_to_seconds(row.get("end", "0:00:00.00")),
                            "text": text,
                        }
                    )
                except (ValueError, IndexError):
                    continue
        return lines


class BilibiliJsonParser(BaseSubtitleParser):
    """B 站 CC 字幕 JSON：{"body": [{"from":秒,"to":秒,"content":...}]}。"""

    name = "bilibili_json"
    extensions = (".json",)

    def sniff(self, content: str) -> bool:
        try:
            data = json.loads(content)
        except json.JSONDecodeError:
            return False
        return isinstance(data, dict) and isinstance(data.get("body"), list)

    def parse(self, content: str) -> SubtitleLines:
        data = json.loads(content)
        lines: SubtitleLines = []
        for item in data.get("body", []):
            text = _clean_text(item.get("content") or "")
            if not text:
                continue
            lines.append(
                {
                    "start": float(item.get("from", 0)),
                    "end": float(item.get("to", 0)),
                    "text": text,
                }
            )
        return lines


class Json3Parser(BaseSubtitleParser):
    """json3 字幕（yt-dlp 从 B站/YouTube 抓取）：events: [{tStartMs,tDurationMs,segs:[{utf8}]}]。"""

    name = "json3"
    extensions = (".json3",)

    def sniff(self, content: str) -> bool:
        try:
            data = json.loads(content)
        except json.JSONDecodeError:
            return False
        return isinstance(data, dict) and isinstance(data.get("events"), list)

    def parse(self, content: str) -> SubtitleLines:
        data = json.loads(content)
        lines: SubtitleLines = []
        for event in data.get("events", []):
            segs = event.get("segs") or []
            text = _clean_text("".join(s.get("utf8", "") for s in segs))
            if not text:
                continue
            start = float(event.get("tStartMs", 0)) / 1000.0
            end = start + float(event.get("tDurationMs", 0)) / 1000.0
            lines.append({"start": start, "end": end, "text": text})
        return lines


class LinesJsonParser(BaseSubtitleParser):
    """EchoLearn 内部行数组 JSON（OCR 结果等）：[{start,end,text,...}]。"""

    name = "lines_json"
    extensions = (".json",)

    def sniff(self, content: str) -> bool:
        try:
            data = json.loads(content)
        except json.JSONDecodeError:
            return False
        return (
            isinstance(data, list)
            and bool(data)
            and isinstance(data[0], dict)
            and {"start", "end", "text"} <= set(data[0])
        )

    def parse(self, content: str) -> SubtitleLines:
        data = json.loads(content)
        lines: SubtitleLines = []
        for item in data:
            if not str(item.get("text", "")).strip():
                continue
            line: dict[str, Any] = {
                "start": float(item["start"]),
                "end": float(item["end"]),
                "text": _clean_text(str(item["text"])),
            }
            # 透传可选字段：置信度、词级时间戳（en_asr 轨）、AI 翻译 notes
            if "confidence" in item:
                line["confidence"] = float(item["confidence"])
            if item.get("words"):
                line["words"] = item["words"]
            if item.get("notes"):
                line["notes"] = str(item["notes"])
            lines.append(line)
        return lines


# ---------- 注册表 ----------

_PARSERS: list[BaseSubtitleParser] = [
    VttParser(),
    SrtParser(),
    AssParser(),
    BilibiliJsonParser(),
    Json3Parser(),
    LinesJsonParser(),
]


def register_parser(parser: BaseSubtitleParser) -> None:
    """注册新的字幕解析器。"""
    _PARSERS.append(parser)


def _by_extension(path: str | Path) -> list[BaseSubtitleParser]:
    suffix = Path(path).suffix.lower()
    return [p for p in _PARSERS if suffix in p.extensions]


def parse_subtitle(path: str | Path) -> SubtitleLines:
    """解析字幕文件：先按扩展名筛选候选，再内容嗅探确认，最后解析。

    Raises:
        RuntimeError: 无匹配解析器或解析结果为空时抛出（不静默失败）。
    """
    path = Path(path)
    content = path.read_text(encoding="utf-8", errors="replace")
    candidates = _by_extension(path) or _PARSERS
    for parser in candidates:
        if parser.sniff(content):
            lines = parser.parse(content)
            if lines:
                logger.info("字幕解析成功：%s（%s 解析器，%d 行）", path.name, parser.name, len(lines))
                return lines
            logger.warning("%s 解析器匹配 %s 但结果为空", parser.name, path.name)
    raise RuntimeError(f"无法解析字幕文件（无可匹配解析器或内容为空）：{path}")


def parse_subtitle_safe(path: str | Path) -> SubtitleLines:
    """解析失败时返回空列表的版本（供流水线容错使用）。"""
    try:
        return parse_subtitle(path)
    except RuntimeError as exc:
        logger.warning("%s", exc)
        return []
