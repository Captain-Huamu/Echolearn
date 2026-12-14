"""阶段 5 单测 + mock 端到端：LLM 翻译（假 /chat/completions 服务，不联网、不用真实 api_key）。"""

import json
import re
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from app.services.llm.base import LLMMessage
from app.services.llm.openai_compatible import OpenAICompatibleProvider
from app.services.llm.prompt_loader import render_prompt
from app.services.llm.translate_service import (
    decide_direction,
    make_batches,
    parse_llm_json,
)


# ---------- 提示词模板 ----------

class TestPromptRender:
    def test_zh2en_render(self):
        out = render_prompt(
            "translate_zh2en",
            segments_json='[{"index":0}]',
            context_before="前文",
            context_after="后文",
            count=1,
        )
        assert '[{"index":0}]' in out
        assert "前文" in out and "后文" in out
        assert out.count('[{"index":0}]') == 1  # 变量只替换正文一处（注释行已转义为字面量）
        # 模板中的字面 JSON 示例花括号被正确转义渲染
        assert '"index": 0, "text":' in out

    def test_en2zh_render(self):
        out = render_prompt(
            "translate_en2zh", segments_json="[]", context_before="x", context_after="y", count=2
        )
        assert "共 2 句" in out

    def test_missing_template(self):
        with pytest.raises(RuntimeError, match="不存在"):
            render_prompt("no_such_template", count=1)

    def test_missing_variable(self):
        with pytest.raises(RuntimeError, match="缺少变量"):
            render_prompt("translate_zh2en", segments_json="[]")  # 缺 context/count


# ---------- 响应解析与校验 ----------

class TestParseLlmJson:
    def test_clean_json(self):
        data = parse_llm_json('[{"index":0,"text":"Hello.","notes":"听写准确"}]', 1)
        assert data[0]["text"] == "Hello."

    def test_markdown_fence_stripped(self):
        content = '```json\n[{"index":0,"text":"Hi.","notes":"无"}]\n```'
        assert parse_llm_json(content, 1)[0]["text"] == "Hi."

    def test_surrounding_text_stripped(self):
        content = '好的，结果如下：\n[{"index":0,"text":"Hi.","notes":""}]\n以上是翻译。'
        assert parse_llm_json(content, 1)[0]["text"] == "Hi."

    def test_count_mismatch_raises(self):
        with pytest.raises(ValueError, match="数量不符"):
            parse_llm_json('[{"index":0,"text":"a"}]', 2)

    def test_missing_text_raises(self):
        with pytest.raises(ValueError, match="缺少 text"):
            parse_llm_json('[{"index":0,"notes":"x"}]', 1)

    def test_index_disorder_auto_fixed(self):
        """index 错乱时按顺序补齐（容错）。"""
        data = parse_llm_json('[{"index":5,"text":"a"},{"index":2,"text":"b"}]', 2)
        assert [d["index"] for d in data] == [0, 1]

    def test_invalid_json_raises(self):
        with pytest.raises(ValueError):
            parse_llm_json("not json at all", 1)


# ---------- 分批与方向 ----------

class TestBatching:
    def test_batches(self):
        class S:  # 最小片段替身
            pass

        segs = [S() for _ in range(2000)]
        batches = make_batches(segs)
        assert batches == [(0, 800), (800, 1600), (1600, 2000)]

    def test_empty(self):
        assert make_batches([]) == []


class TestDirection:
    def test_has_chinese_track(self):
        assert decide_direction({"zh_original", "en_asr"}) == "zh2en"
        assert decide_direction({"zh_ocr"}) == "zh2en"

    def test_no_chinese_track(self):
        assert decide_direction({"en_original", "en_asr"}) == "en2zh"
        assert decide_direction(set()) == "en2zh"


# ---------- 假 OpenAI 服务（mock 端到端用） ----------

class _FakeOpenAIHandler(BaseHTTPRequestHandler):
    """模拟 /v1/chat/completions：按提示词中「共 N 句」动态返回 JSON。

    每个会话的首次请求故意多返回 2 条（触发翻译服务的纠错重试），重试时返回正确条数。
    """

    call_count = 0  # 类级计数（HTTPServer 每请求新建 handler 实例）

    def do_POST(self):  # noqa: N802
        length = int(self.headers.get("Content-Length", 0))
        body = self.rfile.read(length).decode("utf-8")
        payload = json.loads(body)
        assert payload.get("response_format") == {"type": "json_object"}  # json_mode 生效
        prompt = payload["messages"][0]["content"]  # 首个 user 消息里含「共 N 句」
        m = re.search(r"共 (\d+) 句", prompt)
        count = int(m.group(1)) if m else 1
        type(self).call_count += 1
        if type(self).call_count == 1:
            count += 2  # 首次故意错数 → 触发重试
        result = [
            {"index": i, "text": f"Fixed sentence {i}.", "notes": f"修正第{i}句"}
            for i in range(count)
        ]
        resp = {
            "choices": [{"message": {"role": "assistant", "content": json.dumps(result, ensure_ascii=False)}}],
            "usage": {"prompt_tokens": 100, "completion_tokens": 50},
        }
        data = json.dumps(resp).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):  # 静音
        pass


@pytest.fixture(scope="module")
def fake_openai():
    server = HTTPServer(("127.0.0.1", 0), _FakeOpenAIHandler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_port}/v1"
    server.shutdown()


# ---------- Provider 对假服务 ----------

class TestProviderAgainstFakeServer:
    def test_chat_success(self, fake_openai):
        _FakeOpenAIHandler.call_count = -1  # 跳过「首次故意错数」行为
        provider = OpenAICompatibleProvider(
            base_url=fake_openai, api_key="sk-test", model="mock-model", timeout=10
        )
        resp = provider.chat(
            [LLMMessage(role="user", content="共 2 句\n[...]")], json_mode=True
        )
        data = json.loads(resp.content)
        assert len(data) == 2
        assert resp.prompt_tokens == 100
        assert resp.total_tokens == 150


# ---------- mock 端到端：翻译任务全链路 ----------

class TestTranslateE2E:
    @pytest.fixture()
    def app_client(self, fake_openai):
        """TestClient + 临时 DB + 指向假服务的设置。"""
        from fastapi.testclient import TestClient

        from app.main import app
        from app.models import Base
        from app.models.database import engine

        Base.metadata.create_all(engine)
        with TestClient(app) as client:
            # 固定走 openai 兼容（指向假服务）；本机有 kimi CLI 时 auto 也不能抢路
            r = client.put(
                "/settings",
                json={"values": {
                    "llm.provider": "openai",
                    "llm.base_url": fake_openai,
                    "llm.openai_api_key": "sk-test",
                    "llm.model": "mock-model",
                }},
            )
            assert r.status_code == 200
            yield client

    def _seed_video(self, tmp_path) -> int:
        """造一个视频：zh_original + en_asr 两轨（带真实行 JSON 文件供重对齐），3 个已对齐片段。"""
        from app.models import Segment, SegmentText, SubtitleTrack, Video
        from app.models.database import SessionLocal

        zh_texts = ["你好，欢迎。", "今天我们学习。", "让我们开始。"]
        en_texts = ["Hullo welcome.", "Today we learn.", "Let us start."]

        # 轨道原始文件（行 JSON，供 run_align 解析重建）
        zh_file = tmp_path / "zh.json"
        zh_file.write_text(json.dumps(
            [{"start": i * 5.0, "end": i * 5.0 + 4.0, "text": t} for i, t in enumerate(zh_texts)],
            ensure_ascii=False), encoding="utf-8")
        asr_file = tmp_path / "asr_en.json"
        asr_file.write_text(json.dumps(
            [{"start": i * 5.0, "end": i * 5.0 + 4.0, "text": t} for i, t in enumerate(en_texts)],
            ensure_ascii=False), encoding="utf-8")

        db = SessionLocal()
        try:
            # align_mode 设 heuristic：生产流程里视频到翻译前必已对齐（align_mode 已落库），
            # 尾随自动对齐保持该模式；若留空则尾随对齐默认请求 AI 断句，
            # 「退级就是失败」下 mock 无断句响应格式会误判任务失败。
            video = Video(title="翻译测试", source_type="local", align_mode="heuristic")
            db.add(video)
            db.flush()
            zh = SubtitleTrack(video_id=video.id, kind="zh_original", language="zh", source="cc",
                               file_path=str(zh_file))
            asr = SubtitleTrack(video_id=video.id, kind="en_asr", language="en",
                                source="faster-whisper", file_path=str(asr_file))
            db.add_all([zh, asr])
            db.flush()
            for i in range(3):
                seg = Segment(video_id=video.id, index=i, start=i * 5.0, end=i * 5.0 + 4.0)
                db.add(seg)
                db.flush()
                db.add(SegmentText(segment_id=seg.id, track_id=zh.id, text=zh_texts[i]))
                db.add(SegmentText(segment_id=seg.id, track_id=asr.id, text=en_texts[i]))
            db.commit()
            return video.id
        finally:
            db.close()

    def test_translate_zh2en_full_chain(self, app_client, tmp_path):
        _FakeOpenAIHandler.call_count = 0  # 首次请求故意错数，验证纠错重试
        video_id = self._seed_video(tmp_path)
        try:
            # 发起翻译任务
            r = app_client.post(f"/videos/{video_id}/translate", json={"direction": "auto"})
            assert r.status_code == 200
            task_id = r.json()["task_id"]

            # 轮询任务直到完成
            for _ in range(100):
                t = app_client.get(f"/tasks/{task_id}").json()
                if t["status"] in ("succeeded", "failed"):
                    break
                time.sleep(0.2)
            assert t["status"] == "succeeded", f"任务失败：{t['error']}；日志：{t['logs']}"
            assert any("重试" in line for line in t["logs"])  # 首次错数触发了纠错重试
            assert any("累计" in line for line in t["logs"])  # token 用量写入任务日志

            # 检查 en_ai_translate 轨入库 + notes + token 累计
            from app.models import AppSetting, SegmentText, SubtitleTrack
            from app.models.database import SessionLocal

            db = SessionLocal()
            try:
                track = db.query(SubtitleTrack).filter_by(
                    video_id=video_id, kind="en_ai_translate"
                ).one()
                assert track.source == "llm:mock-model"
                rows = db.query(SegmentText).filter_by(track_id=track.id).all()
                assert len(rows) == 3
                assert rows[0].text == "Fixed sentence 0."
                assert rows[0].notes == "修正第0句"
                total = db.get(AppSetting, "llm.total_tokens")
                assert total is not None and int(total.value) >= 150
            finally:
                db.close()
        finally:
            # 清理运行数据目录中的测试产物
            import shutil

            from app.core.paths import VIDEOS_DIR

            shutil.rmtree(VIDEOS_DIR / str(video_id), ignore_errors=True)


class TestParseJsonRepair:
    """Fable 间歇性坏 JSON 的解析容错（严格校验语义不变）。"""

    def test_trailing_comma_repaired(self):
        """尾随逗号：{"a":1,}, 或 ,] 形式可修复。"""
        content = '[{"index": 0, "text": "a", "notes": "",}, {"index": 1, "text": "b",},]'
        out = parse_llm_json(content, 2)
        assert len(out) == 2 and out[1]["text"] == "b"

    def test_raw_newline_in_string_repaired(self):
        """字符串内裸换行（strict=False 容忍）可修复。"""
        content = '[{"index": 0, "text": "第一句\n第二句", "notes": ""}]'
        out = parse_llm_json(content, 1)
        assert "第一句" in out[0]["text"]

    def test_unrecoverable_still_raises(self):
        """修不了的（截断/结构缺失）仍抛错供上层重试——严格语义不变。"""
        import pytest as _pytest

        with _pytest.raises(ValueError):
            parse_llm_json('[{"index": 0, "text": "半截', 1)  # 无 ]，连数组都找不到
        with _pytest.raises(ValueError, match="缺少 text"):
            parse_llm_json('[{"index": 0}]', 1)  # 结构校验仍严格

    def test_count_mismatch_still_raises_after_repair(self):
        """修复后条数校验仍严格。"""
        import pytest as _pytest

        with _pytest.raises(ValueError, match="条目数量不符"):
            parse_llm_json('[{"index": 0, "text": "a",},]', 2)  # 修复成功但只有 1 条


class TestParseUnescapedQuotes:
    """真实坏样例（video 20 批次 1/2 故障日志）：中文引号用 ASCII 双引号未转义。"""

    def test_ascii_quotes_in_chinese_text_repaired(self):
        """notes 里 意为"能说会道"。 → 内容引号转义，结构引号保留。"""
        content = (
            '[{"index": 0, "text": "很多人以为会说话就是口才好。", '
            '"notes": "a gift for a gap 的误听，意为"能说会道"。"}, '
            '{"index": 1, "text": "但实际上你会发现一个有趣的现象。", "notes": ""}]'
        )
        out = parse_llm_json(content, 2)
        assert out[0]["notes"] == 'a gift for a gap 的误听，意为"能说会道"。'
        assert out[1]["text"] == "但实际上你会发现一个有趣的现象。"

    def test_ascii_quotes_in_text_field(self):
        """text 里 同事说："今天加班累死了。"（批次 2 实测坏样例）。"""
        content = (
            '[{"index": 0, "text": "比如，同事说："今天加班累死了。"糟糕的回应是"还好吧"", "notes": ""}]'
        )
        out = parse_llm_json(content, 1)
        assert '今天加班累死了' in out[0]["text"]

    def test_legit_structure_untouched(self):
        """正常 JSON 不走修复路径（严格解析先行）。"""
        content = '[{"index": 0, "text": "正常", "notes": ""}]'
        out = parse_llm_json(content, 1)
        assert out[0]["text"] == "正常"

    def test_existing_escapes_not_double_escaped(self):
        """已转义的 \\" 不被二次转义。"""
        content = '[{"index": 0, "text": "他说 \\"你好\\" 完成", "notes": ""}]'
        out = parse_llm_json(content, 1)
        assert out[0]["text"] == '他说 "你好" 完成'
