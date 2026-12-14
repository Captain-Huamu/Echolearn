"""B 站扫码登录：生成二维码 → 前端轮询 → 确认后提取 cookies 写 data/cookies.txt。

流程（passport.bilibili.com 公开接口）：
1. GET /x/passport-login/web/qrcode/generate → {url, qrcode_key}
2. 轮询 GET /x/passport-login/web/qrcode/poll?qrcode_key= → data.code:
   86101=未扫码, 86090=已扫码待确认, 86038=二维码过期, 0=成功（Set-Cookie 里有 SESSDATA 等）
3. 成功：Set-Cookie → Netscape 格式写 data/cookies.txt（与上传入口同位置，覆盖）。
"""

import base64
import io
import logging
import time
from typing import Any

import httpx

logger = logging.getLogger(__name__)

GENERATE_URL = "https://passport.bilibili.com/x/passport-login/web/qrcode/generate"
POLL_URL = "https://passport.bilibili.com/x/passport-login/web/qrcode/poll"

# B 站扫码状态码
STATUS_WAITING = 86101     # 未扫码
STATUS_SCANNED = 86090     # 已扫码待确认
STATUS_EXPIRED = 86038     # 二维码过期
STATUS_SUCCESS = 0         # 成功

# 登录需要保存的 cookie 名
_KEEP_COOKIES = ("SESSDATA", "bili_jct", "DedeUserID", "DedeUserID__ckMd5", "buvid3", "b_nut", "sid")

# 登录态在内存中保持（多轮询会话），扫码成功后落盘
_pending: dict[str, dict[str, Any]] = {}


def _cookies_to_netscape(cookies: dict[str, str]) -> str:
    """cookies dict → Netscape cookies.txt 格式（yt-dlp 可读）。"""
    lines = [
        "# Netscape HTTP Cookie File",
        "# 由 EchoLearn B 站扫码登录生成",
        "",
    ]
    for name, value in cookies.items():
        if name not in _KEEP_COOKIES:
            continue
        # Netscape: domain, flag(含子域), path, secure, expires, name, value
        lines.append(f".bilibili.com\tTRUE\t/\tTRUE\t{int(time.time()) + 180 * 86400}\t{name}\t{value}")
    return "\n".join(lines) + "\n"


def generate_qrcode() -> dict[str, Any]:
    """生成扫码二维码：返回 {url, qrcode_key, qr_png_base64}。"""
    resp = httpx.get(GENERATE_URL, timeout=15,
                     headers={"User-Agent": "Mozilla/5.0"})
    data = resp.json().get("data") or {}
    url, key = data.get("url"), data.get("qrcode_key")
    if not url or not key:
        raise RuntimeError(f"生成二维码失败：{resp.text[:200]}")

    # 生成二维码 PNG（data URL，前端直接 <img> 显示）
    import qrcode

    buf = io.BytesIO()
    qrcode.make(url).save(buf, format="PNG")
    png_b64 = base64.b64encode(buf.getvalue()).decode()

    _pending[key] = {"created_at": time.time()}
    return {"url": url, "qrcode_key": key, "qr_png_base64": png_b64}


def poll_qrcode(qrcode_key: str) -> dict[str, Any]:
    """轮询扫码状态；成功时提取 cookies 写 data/cookies.txt 并返回 configured=True。

    Returns:
        {status: waiting/scanned/success/expired/failed, configured: bool}
    """
    if qrcode_key not in _pending:
        return {"status": "failed", "configured": False, "detail": "qrcode_key 不存在或已用完，请重新生成"}

    resp = httpx.get(
        POLL_URL, params={"qrcode_key": qrcode_key}, timeout=15,
        headers={"User-Agent": "Mozilla/5.0"},
    )
    data = resp.json().get("data") or {}
    code = data.get("code")

    if code == STATUS_SUCCESS:
        # 从 Set-Cookie 提取登录态
        cookies: dict[str, str] = {}
        for header in resp.headers.get_list("set-cookie"):
            parts = header.split(";")[0].split("=", 1)
            if len(parts) == 2 and parts[0].strip() in _KEEP_COOKIES:
                cookies[parts[0].strip()] = parts[1].strip()
        if not cookies.get("SESSDATA"):
            _pending.pop(qrcode_key, None)
            return {"status": "failed", "configured": False, "detail": "响应中没有 SESSDATA"}
        from app.core.paths import DATA_DIR

        cookies_file = DATA_DIR / "cookies.txt"
        cookies_file.write_text(_cookies_to_netscape(cookies), encoding="utf-8")
        _pending.pop(qrcode_key, None)
        logger.info("B 站扫码登录成功，cookies 已写入 %s（%d 个）", cookies_file, len(cookies))
        return {"status": "success", "configured": True}

    if code == STATUS_SCANNED:
        return {"status": "scanned", "configured": False}
    if code == STATUS_EXPIRED:
        _pending.pop(qrcode_key, None)
        return {"status": "expired", "configured": False}
    return {"status": "waiting", "configured": False}
