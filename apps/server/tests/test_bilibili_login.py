"""B 站扫码登录单测：Set-Cookie→Netscape 转换、轮询状态机（mock httpx）。"""

import pytest

from app.services import bilibili_login
from app.services.bilibili_login import _cookies_to_netscape, poll_qrcode


class TestNetscapeConversion:
    def test_keep_only_needed_cookies(self):
        cookies = {
            "SESSDATA": "sess123",
            "bili_jct": "jct456",
            "DedeUserID": "789",
            "unrelated": "skip_me",
        }
        out = _cookies_to_netscape(cookies)
        assert "SESSDATA" in out and "bili_jct" in out and "DedeUserID" in out
        assert "unrelated" not in out
        assert out.startswith("# Netscape HTTP Cookie File")
        # Netscape 7 列
        line = [ln for ln in out.splitlines() if "SESSDATA" in ln][0]
        assert line.count("\t") == 6
        assert ".bilibili.com" in line


class _FakeResp:
    def __init__(self, json_data, set_cookies=None):
        self._json = json_data
        self.headers = self
        self._set_cookies = set_cookies or []

    def json(self):
        return self._json

    def get_list(self, name):
        return self._set_cookies if name == "set-cookie" else []


class TestPollStateMachine:
    def setup_method(self):
        bilibili_login._pending.clear()
        bilibili_login._pending["testkey"] = {"created_at": 0}

    def test_waiting(self, monkeypatch):
        monkeypatch.setattr(bilibili_login.httpx, "get",
                            lambda *a, **k: _FakeResp({"data": {"code": 86101}}))
        out = poll_qrcode("testkey")
        assert out["status"] == "waiting"
        assert out["configured"] is False

    def test_scanned(self, monkeypatch):
        monkeypatch.setattr(bilibili_login.httpx, "get",
                            lambda *a, **k: _FakeResp({"data": {"code": 86090}}))
        assert poll_qrcode("testkey")["status"] == "scanned"

    def test_expired_clears_pending(self, monkeypatch):
        monkeypatch.setattr(bilibili_login.httpx, "get",
                            lambda *a, **k: _FakeResp({"data": {"code": 86038}}))
        out = poll_qrcode("testkey")
        assert out["status"] == "expired"
        assert "testkey" not in bilibili_login._pending

    def test_success_writes_cookies(self, monkeypatch, tmp_path):
        from app.core import paths

        cookies_file = tmp_path / "cookies.txt"
        monkeypatch.setattr(paths, "DATA_DIR", tmp_path)
        monkeypatch.setattr(
            bilibili_login.httpx, "get",
            lambda *a, **k: _FakeResp(
                {"data": {"code": 0}},
                set_cookies=[
                    "SESSDATA=abc123; Path=/; Domain=.bilibili.com",
                    "bili_jct=xyz; Path=/; Domain=.bilibili.com",
                    "other=nope; Path=/",
                ],
            ),
        )
        out = poll_qrcode("testkey")
        assert out["status"] == "success" and out["configured"] is True
        content = cookies_file.read_text(encoding="utf-8")
        assert "SESSDATA" in content and "abc123" in content
        assert "other" not in content  # 只保留需要的 cookie

    def test_unknown_key_failed(self):
        out = poll_qrcode("nonexistent")
        assert out["status"] == "failed"
