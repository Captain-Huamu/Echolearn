"""学习记录相关模型：DictationAttempt / ReviewCard / VocabularyWord / AppSetting。"""

from datetime import datetime

from sqlalchemy import DateTime, Float, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class DictationAttempt(Base):
    """一次听写练习记录。"""

    __tablename__ = "dictation_attempts"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    segment_id: Mapped[int] = mapped_column(
        ForeignKey("segments.id", ondelete="CASCADE"), nullable=False, index=True
    )
    # 用户输入的听写内容
    user_input: Mapped[str] = mapped_column(Text, nullable=False, default="")
    # 参考答案来源轨道：en_original / en_asr / en_ai_translate
    reference_track: Mapped[str] = mapped_column(String(32), nullable=False)
    # 得分（0~100）
    score: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    # 词级 diff 结果（JSON 字符串）
    diff_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 本次听写耗时（毫秒）
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 重播次数
    replay_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)


class ReviewCard(Base):
    """复习卡片：SM-2 间隔重复算法状态（句子卡或单词卡）。"""

    __tablename__ = "review_cards"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # 关联句子（句子卡）与关联单词（单词卡），二者其一非空
    segment_id: Mapped[int | None] = mapped_column(
        ForeignKey("segments.id", ondelete="CASCADE"), nullable=True, index=True
    )
    word_id: Mapped[int | None] = mapped_column(
        ForeignKey("vocabulary_words.id", ondelete="CASCADE"), nullable=True, index=True
    )
    # SM-2 难度系数
    ease_factor: Mapped[float] = mapped_column(Float, nullable=False, default=2.5)
    # 间隔天数
    interval: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 连续答对次数
    repetitions: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    # 下次到期时间
    due_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # 错词类型：spelling（拼写/听错）/ missing（漏听）/ unknown（未分类）；句子卡不用
    error_type: Mapped[str] = mapped_column(String(32), nullable=False, default="unknown")


class VocabularyWord(Base):
    """生词本条目。"""

    __tablename__ = "vocabulary_words"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    word: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    # 音标
    phonetic: Mapped[str | None] = mapped_column(String(128), nullable=True)
    # 释义
    meaning: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 多义项（JSON：[{"pos","meaning","example","example_zh"}]），LLM 生成后缓存
    meanings_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 标签（逗号分隔，阶段 7）
    tags: Mapped[str] = mapped_column(String(500), nullable=False, default="")
    # 释义来源：llm:<provider> / ""（手动添加暂无释义）
    source: Mapped[str] = mapped_column(String(64), nullable=False, default="")
    # 出处句子（点击可跳转回原句播放）
    context_segment_id: Mapped[int | None] = mapped_column(
        ForeignKey("segments.id", ondelete="SET NULL"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)


class AppSetting(Base):
    """应用设置：键值对存储用户偏好。"""

    __tablename__ = "app_settings"

    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    value: Mapped[str] = mapped_column(Text, nullable=False, default="")


class ImmersionLog(Base):
    """背景播放浸泡记录（B 项目）：一段播放时长。"""

    __tablename__ = "immersion_logs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    video_id: Mapped[int | None] = mapped_column(
        ForeignKey("videos.id", ondelete="SET NULL"), nullable=True, index=True
    )
    # 本次播放秒数
    seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)


class VocabularyBook(Base):
    """子生词本：本内去重、同词可跨本共存；is_system=系统本（如听写生词本，不删）。"""

    __tablename__ = "vocabulary_books"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    # 系统本（听写生词本等）不可删除
    is_system: Mapped[bool] = mapped_column(Integer, nullable=False, default=0)
    # 词汇分析结果（JSON：[{type,words,note}]，模块 C）与场景（JSON：[{words,sentence_en,sentence_zh,tip}]）
    analysis_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    analyzed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    scenes_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 自定义场景（模块 3c，与全量场景分存不互盖）：
    # {"config": {group_count, ratios, required_group_ids, group_ids}, "scenes": [...]}
    custom_scenes_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    # 收藏的自定义场景（模块 3c 收藏，与 custom_scenes_json 分存，生成新场景时避开其组）：
    # [{"kind","words","sentence_en","sentence_zh","tip","group_ids","favorited_at"}]
    favorite_scenes_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.now, nullable=False)


class VocabularyBookWord(Base):
    """生词本-词条多对多关联（book_id + word_id 联合唯一）。"""

    __tablename__ = "vocabulary_book_words"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    book_id: Mapped[int] = mapped_column(
        ForeignKey("vocabulary_books.id", ondelete="CASCADE"), nullable=False, index=True
    )
    word_id: Mapped[int] = mapped_column(
        ForeignKey("vocabulary_words.id", ondelete="CASCADE"), nullable=False, index=True
    )

    # 与迁移 uq_vocabulary_book_words_book_word 一致：本内去重（同词可跨本共存）
    __table_args__ = (
        Index("uq_vocabulary_book_words_book_word", "book_id", "word_id", unique=True),
    )
