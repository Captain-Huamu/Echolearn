"""数据模型包：导入全部模型以便 Alembic autogenerate 感知。"""

from app.models.base import Base
from app.models.learning import (
    AppSetting,
    DictationAttempt,
    ImmersionLog,
    ReviewCard,
    VocabularyBook,
    VocabularyBookWord,
    VocabularyWord,
)
from app.models.video import Album, Segment, SegmentText, SubtitleTrack, Video

__all__ = [
    "Base",
    "Video",
    "Album",
    "SubtitleTrack",
    "Segment",
    "SegmentText",
    "DictationAttempt",
    "ReviewCard",
    "VocabularyWord",
    "VocabularyBook",
    "VocabularyBookWord",
    "AppSetting",
    "ImmersionLog",
]
