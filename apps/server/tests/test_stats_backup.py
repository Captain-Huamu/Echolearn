"""阶段 8 单测：统计聚合（合成数据）、备份导出/导入闭环（临时目录，不动真实 data/）。"""

import json
import sqlite3
import zipfile
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.models import Base, DictationAttempt
from app.services import backup_service
from app.services.stats_service import compute_overview

NOW = datetime(2026, 10, 14, 12, 0, 0)


def _attempt(db, days_ago: int, score: float, duration_ms: int = 60000, diff=None):
    a = DictationAttempt(
        segment_id=1,
        user_input="x",
        reference_track="en_original",
        score=score,
        duration_ms=duration_ms,
        diff_json=json.dumps(diff or []),
        created_at=NOW - timedelta(days=days_ago),
    )
    db.add(a)


@pytest.fixture()
def db_session(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path}/s.db")
    Base.metadata.create_all(engine)
    db = sessionmaker(bind=engine)()
    try:
        yield db
    finally:
        db.close()


class TestStatsOverview:
    def _seed(self, db):
        # 今天 2 句，昨天 1 句，前天 1 句（连续 3 天打卡）；4 天前 1 句（断档）
        self._mk = None
        _attempt(db, 0, 90, diff=[{"type": "wrong", "ref": "apple", "input": "aple"}])
        _attempt(db, 0, 70, diff=[{"type": "spelling", "ref": "apple", "input": "appel"}])
        _attempt(db, 1, 80)
        _attempt(db, 2, 60, diff=[{"type": "missing", "ref": "apple", "input": None}])
        _attempt(db, 4, 50, diff=[{"type": "wrong", "ref": "banana", "input": "bandana"}])
        db.commit()

    def test_aggregation(self, db_session):
        self._seed(db_session)
        ov = compute_overview(db_session, days=30, now=NOW)
        assert ov["total_sentences"] == 5
        assert ov["streak_days"] == 3  # 今天/昨天/前天连续
        today = ov["today"]
        assert today["sentences"] == 2
        assert today["minutes"] == 2.0
        # 易错词：apple×3, banana×1
        assert ov["top_wrong_words"][0] == {"word": "apple", "count": 3}
        assert ov["top_wrong_words"][1]["word"] == "banana"
        # 趋势补零且平均分正确
        today_point = ov["trend"][-1]
        assert today_point["sentences"] == 2
        assert today_point["avg_score"] == 80.0
        assert len(ov["trend"]) == 30

    def test_streak_breaks(self, db_session):
        _attempt(db_session, 3, 90)
        db_session.commit()
        ov = compute_overview(db_session, days=30, now=NOW)
        assert ov["streak_days"] == 0  # 今天/昨天都没练

    def test_goal_defaults_and_progress(self, db_session):
        self._seed(db_session)
        ov = compute_overview(db_session, days=7, now=NOW)
        assert ov["today"]["goal_sentences"] == 20  # 默认目标
        assert ov["today"]["sentences_done"] is False

    def test_empty(self, db_session):
        ov = compute_overview(db_session, days=7, now=NOW)
        assert ov["total_sentences"] == 0
        assert ov["streak_days"] == 0


class TestBackupRoundtrip:
    """导出 → 破坏 → 导入恢复 → 数据还原（全程临时目录）。"""

    def test_roundtrip(self, tmp_path):
        data_dir = tmp_path / "data"
        data_dir.mkdir()
        # 造 data：假数据库 + 字幕 + 配置 + 视频（大文件）+ models（应排除）
        db_file = data_dir / "echolearn.db"
        con = sqlite3.connect(db_file)
        con.execute("CREATE TABLE t (v TEXT)")
        con.execute("INSERT INTO t VALUES ('原始数据')")
        con.commit()
        con.close()
        (data_dir / "config.json").write_text('{"a": 1}', encoding="utf-8")
        (data_dir / "subtitles").mkdir()
        (data_dir / "subtitles" / "x.srt").write_text("1\n00:00:01,000 --> 00:00:02,000\nHi\n", encoding="utf-8")
        (data_dir / "videos").mkdir()
        (data_dir / "videos" / "big.mp4").write_bytes(b"\x00" * 100)
        (data_dir / "models").mkdir()
        (data_dir / "models" / "model.bin").write_bytes(b"\x01" * 10)

        # 1. 导出（不含媒体）
        zip_path = backup_service.export_backup(data_dir, include_media=False)
        assert zip_path.exists()
        with zipfile.ZipFile(zip_path) as zf:
            names = zf.namelist()
        assert "echolearn.db" in names
        assert "config.json" in names
        assert "subtitles/x.srt" in names
        assert not any(n.startswith("videos/") for n in names)  # 媒体排除
        assert not any(n.startswith("models/") for n in names)  # 模型排除

        # 2. 破坏数据库
        con = sqlite3.connect(db_file)
        con.execute("DELETE FROM t")
        con.execute("INSERT INTO t VALUES ('已损坏')")
        con.commit()
        con.close()

        # 3. 导入恢复
        result = backup_service.import_backup(zip_path, data_dir)
        assert Path(result["previous_db_backup"]).exists()  # 恢复前自动备份了损坏库

        # 4. 验证数据还原
        con = sqlite3.connect(db_file)
        rows = con.execute("SELECT v FROM t").fetchall()
        con.close()
        assert rows == [("原始数据",)]

    def test_include_media(self, tmp_path):
        data_dir = tmp_path / "data"
        (data_dir / "videos").mkdir(parents=True)
        (data_dir / "videos" / "v.mp4").write_bytes(b"\x00" * 10)
        (data_dir / "echolearn.db").write_bytes(b"db")
        zip_path = backup_service.export_backup(data_dir, include_media=True)
        with zipfile.ZipFile(zip_path) as zf:
            assert "videos/v.mp4" in zf.namelist()

    def test_reject_path_traversal(self, tmp_path):
        """恶意 zip（路径穿越）拒绝恢复。"""
        evil = tmp_path / "evil.zip"
        with zipfile.ZipFile(evil, "w") as zf:
            zf.writestr("../escape.txt", "bad")
        with pytest.raises(RuntimeError, match="非法路径"):
            backup_service.import_backup(evil, tmp_path / "data")
