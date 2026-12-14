"""视频素材与字幕相关模型：Video / SubtitleTrack / Segment / SegmentText。"""

from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import Base


class Album(Base):
    """专辑：uploader（按 UP 主自动归类）/ manual（手动创建）。"""

    __tablename__ = "albums"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    # kind=uploader 时关联的 UP 主 mid（同一 UP 主唯一专辑）
    uploader_mid: Mapped[str | None] = mapped_column(String(32), nullable=True, unique=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)


class Video(Base):
    """视频素材：B 站下载或本地导入。"""

    __tablename__ = "videos"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    # 来源类型：bilibili / local
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    # 来源链接（本地导入时为空）
    source_url: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # 分 P 序号（B 站多 P 视频；本地导入为 None，单 P 为 1）
    part_index: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 视频文件本地路径
    file_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # 提取出的音频路径
    audio_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # 时长（秒）
    duration: Mapped[float | None] = mapped_column(Float, nullable=True)
    # 封面图路径
    cover: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # 最近一次对齐实际使用的断句方式：heuristic / llm（降级则记启发式，如实反映）
    align_mode: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # AI 语义断句的来源（provider+模型，如 deepseek / openai）；
    # 启发式或降级时置空
    align_provider: Mapped[str | None] = mapped_column(String(64), nullable=True)
    # AI 断句的校准模式：llm=微校准 / ocr=精校准 / none=无校对；
    # 仅 AI 语义断句成功（align_mode=llm）时记录，否则置空（标签诚实）
    align_correction: Mapped[str | None] = mapped_column(String(16), nullable=True)
    # UP 主信息（B 站来源；本地导入为空）
    uploader_mid: Mapped[str | None] = mapped_column(String(32), nullable=True)
    uploader_name: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # 所属专辑（可空=未归类）
    album_id: Mapped[int | None] = mapped_column(
        ForeignKey("albums.id", ondelete="SET NULL"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)

    subtitle_tracks: Mapped[list["SubtitleTrack"]] = relationship(
        back_populates="video", cascade="all, delete-orphan"
    )
    segments: Mapped[list["Segment"]] = relationship(
        back_populates="video", cascade="all, delete-orphan"
    )


class SubtitleTrack(Base):
    """字幕轨：一个视频可有多条不同来源/语言的字幕轨。"""

    __tablename__ = "subtitle_tracks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    video_id: Mapped[int] = mapped_column(
        ForeignKey("videos.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 轨道类型：zh_original / en_original / en_asr / en_ai_translate / zh_ocr / en_ocr
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    # 语言代码：zh / en
    language: Mapped[str] = mapped_column(String(16), nullable=False)
    # 来源描述：cc / embedded / ocr / whisper / llm 等
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    # 原始字幕文件路径（data/videos/{id}/subs/ 下；阶段 3 起对齐/导出依赖此文件）
    file_path: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)

    video: Mapped[Video] = relationship(back_populates="subtitle_tracks")
    texts: Mapped[list["SegmentText"]] = relationship(
        back_populates="track", cascade="all, delete-orphan"
    )


class Segment(Base):
    """句子级时间轴片段：所有字幕轨对齐的基准。"""

    __tablename__ = "segments"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    video_id: Mapped[int] = mapped_column(
        ForeignKey("videos.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 在视频中的句子序号（从 0 开始）
    index: Mapped[int] = mapped_column(Integer, nullable=False)
    # 起止时间（秒）
    start: Mapped[float] = mapped_column(Float, nullable=False)
    end: Mapped[float] = mapped_column(Float, nullable=False)

    video: Mapped[Video] = relationship(back_populates="segments")
    texts: Mapped[list["SegmentText"]] = relationship(
        back_populates="segment", cascade="all, delete-orphan"
    )


class SegmentText(Base):
    """某条字幕轨在某个句子片段上的文本内容。"""

    __tablename__ = "segment_texts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    segment_id: Mapped[int] = mapped_column(
        ForeignKey("segments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    track_id: Mapped[int] = mapped_column(
        ForeignKey("subtitle_tracks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # 词级时间戳（JSON 字符串，可选）
    words_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    # AI 翻译 notes（修正说明/翻译要点，可选；阶段 5）
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    segment: Mapped[Segment] = relationship(back_populates="texts")
    track: Mapped[SubtitleTrack] = relationship(back_populates="texts")
