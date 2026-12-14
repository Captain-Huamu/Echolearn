"""OCR 子进程监督逻辑单测：断点续跑、取消、进度映射（stub 子进程，不依赖真实引擎）。"""

import json
import subprocess
import sys
from pathlib import Path

import pytest

from app.services.subtitle.ocr import SubtitleOCRExtractor
from app.tasks.manager import TaskCancelledError, TaskInfo, TaskManager

# 正常 stub：从 start_frame 起逐帧写进度，第 3 帧 done
STUB_OK = """
import json, sys, time
result, progress, start = sys.argv[2], sys.argv[3], int(sys.argv[4])
lines = [{"start": 0.0, "end": 1.0, "text": "hi there", "confidence": 0.9}]
for i in range(start, 3):
    time.sleep(0.05)
    with open(progress, "w", encoding="utf-8") as f:
        json.dump({"frame": i + 1, "total": 3, "done": i == 2,
                   "updated_at": time.time(), "lines": lines}, f)
"""

# 卡死 stub：写一帧进度后永远睡眠
STUB_STUCK = """
import json, sys, time
progress = sys.argv[3]
with open(progress, "w", encoding="utf-8") as f:
    json.dump({"frame": 1, "total": 3, "done": False,
               "updated_at": time.time(), "lines": []}, f)
time.sleep(3600)
"""

# 崩溃 stub：写到第 2 帧后异常退出（code=1），模拟真实崩溃
STUB_CRASH = """
import json, sys, time
progress = sys.argv[3]
for i in range(2):
    with open(progress, "w", encoding="utf-8") as f:
        json.dump({"frame": i + 1, "total": 3, "done": False,
                   "updated_at": time.time(), "lines": []}, f)
    time.sleep(0.05)
sys.exit(1)
"""


def _spawn(video, result, progress, start, script=STUB_OK):
    return subprocess.Popen(
        [sys.executable, "-c", script, video, str(result), str(progress), str(start)],
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )


def _patch_spawn(monkeypatch, script_picker):
    """按调用次数选择 stub 脚本的 _spawn_worker 替身（适配新签名 log_handle）。"""
    calls = {"n": 0}

    def fake_spawn(self, video_path, result_file, progress_file, start_frame, log_handle):
        calls["n"] += 1
        return _spawn(video_path, result_file, progress_file, start_frame,
                      script_picker(calls["n"]))

    monkeypatch.setattr(SubtitleOCRExtractor, "_spawn_worker", fake_spawn)
    return calls


class TestSubprocessSupervision:
    def test_normal_completion(self, monkeypatch, tmp_path):
        _patch_spawn(monkeypatch, lambda n: STUB_OK)
        lines = SubtitleOCRExtractor().extract("dummy.mp4")
        assert len(lines) == 1 and lines[0]["text"] == "hi there"

    def test_stuck_frame_killed_and_resumed(self, monkeypatch, tmp_path):
        """卡死帧：超时杀掉 → 跳过该帧从下一帧续跑完成。"""
        calls = _patch_spawn(monkeypatch, lambda n: STUB_STUCK if n == 1 else STUB_OK)
        lines = SubtitleOCRExtractor().extract("dummy.mp4", frame_timeout=2)
        assert calls["n"] == 2
        assert len(lines) == 1

    def test_crash_resumes_from_last_frame(self, monkeypatch, tmp_path):
        """崩溃续跑（本批修复的 last_frame bug）：code=1 退出后从最后帧续跑而非从 0。"""
        started = []
        calls = {"n": 0}

        def fake_spawn(self, video_path, result_file, progress_file, start_frame, log_handle):
            calls["n"] += 1
            started.append(start_frame)
            script = STUB_CRASH if calls["n"] == 1 else STUB_OK
            return _spawn(video_path, result_file, progress_file, start_frame, script)

        monkeypatch.setattr(SubtitleOCRExtractor, "_spawn_worker", fake_spawn)
        lines = SubtitleOCRExtractor().extract("dummy.mp4")
        assert calls["n"] == 2
        assert started[1] == 2  # 崩溃 stub 完成 2 帧后退出 → 从第 2 帧续跑（bug 时是从 0）
        assert len(lines) == 1

    def test_cancel_kills_worker_and_raises(self, monkeypatch, tmp_path):
        """取消：监督循环检查 should_cancel → 杀子进程并抛 TaskCancelledError。"""
        _patch_spawn(monkeypatch, lambda n: STUB_STUCK)
        cancel_after = {"ticks": 0}

        def should_cancel():
            cancel_after["ticks"] += 1
            return cancel_after["ticks"] >= 3  # 第 3 次检查时取消

        with pytest.raises(TaskCancelledError):
            SubtitleOCRExtractor().extract(
                "dummy.mp4", frame_timeout=999, should_cancel=should_cancel
            )

    def test_state_file_resume(self, monkeypatch, tmp_path):
        """断点状态文件：work_dir 里有 ocr_state.json 时从其 next_frame 续跑。"""
        work_dir = tmp_path / "ocr_work"
        work_dir.mkdir()
        (work_dir / "ocr_state.json").write_text(
            json.dumps({"next_frame": 1}), encoding="utf-8"
        )
        started = []

        def fake_spawn(self, video_path, result_file, progress_file, start_frame, log_handle):
            started.append(start_frame)
            return _spawn(video_path, result_file, progress_file, start_frame, STUB_OK)

        monkeypatch.setattr(SubtitleOCRExtractor, "_spawn_worker", fake_spawn)
        lines = SubtitleOCRExtractor().extract("dummy.mp4", work_dir=work_dir)
        assert started[0] == 1  # 从断点续跑
        assert len(lines) == 1
        assert not (work_dir / "ocr_state.json").exists()  # 完成后断点已清除

    def test_progress_callback_called(self, monkeypatch, tmp_path):
        seen = []
        _patch_spawn(monkeypatch, lambda n: STUB_OK)
        SubtitleOCRExtractor().extract(
            "dummy.mp4", progress_cb=lambda pct, f, t, stage: seen.append((f, t))
        )
        assert seen and seen[-1] == (3, 3)  # 推进到最后一帧


class TestTaskCancel:
    """任务系统取消标记（单元级）。"""

    def test_request_cancel_and_check(self):
        import asyncio

        manager = TaskManager()
        task = TaskInfo(id="t1", title="测试")
        manager._tasks["t1"] = task
        task.status = "running"
        assert asyncio.run(manager.request_cancel("t1")) is True
        assert task.cancel_requested is True
        with pytest.raises(TaskCancelledError):
            manager.check_cancelled(task)
        # 已结束任务不能取消
        task.status = "succeeded"
        assert asyncio.run(manager.request_cancel("t1")) is False

    def test_unknown_task_cancel(self):
        import asyncio

        manager = TaskManager()
        assert asyncio.run(manager.request_cancel("no_such_task")) is False


class TestWorkerProgressMapping:
    """探测期/主采样期的进度映射与阶段文案。"""

    def test_probe_phase(self):
        from app.services.subtitle.ocr import map_worker_progress

        pct, stage = map_worker_progress(
            {"phase": "probe", "probe_done": 5, "probe_total": 20, "frame": 0, "total": 100}
        )
        assert pct == 2.5  # 5/20 × 10%
        assert "检测字幕区域" in stage and "5/20" in stage

    def test_ocr_phase(self):
        from app.services.subtitle.ocr import map_worker_progress

        pct, stage = map_worker_progress({"phase": "ocr", "frame": 50, "total": 100})
        assert pct == 10.0 + 50 / 100 * 87.0
        assert "50/100" in stage

    def test_done(self):
        from app.services.subtitle.ocr import map_worker_progress

        pct, stage = map_worker_progress({"done": True, "frame": 100, "total": 100})
        assert pct == 97.0
        assert "合并" in stage

    def test_backward_compat_no_phase(self):
        """旧版 worker 无 phase 字段：按 frame/total 走主采样映射。"""
        from app.services.subtitle.ocr import map_worker_progress

        pct, stage = map_worker_progress({"frame": 10, "total": 100})
        assert pct == 10.0 + 10 / 100 * 87.0
        assert "OCR 识别字幕中" in stage
