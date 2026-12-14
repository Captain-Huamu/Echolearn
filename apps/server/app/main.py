"""FastAPI 应用入口。"""

import logging
import os
from contextlib import asynccontextmanager
from collections.abc import AsyncGenerator
from urllib.parse import parse_qs

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from starlette.responses import JSONResponse

from app.api import albums as albums_api
from app.api import dictation as dictation_api
from app.api import health, learning, settings as settings_api, tasks, videos
from app.api.stats import backup_router, stats_router
from app.core.config import settings
from app.core.logging import setup_logging
from app.core.paths import DATA_DIR, ensure_data_dirs
# 导入即注册全部下载器（B 站等）
from app.services.downloader import bilibili as _bilibili_downloader  # noqa: F401
# 导入即注册全部 ASR 引擎（faster-whisper / openai-whisper）
from app.services.asr import faster_whisper_provider as _fw  # noqa: F401
from app.services.asr import openai_whisper as _oa  # noqa: F401
# 导入即注册 LLM 引擎（OpenAI 兼容）
from app.services.llm import openai_compatible as _llm  # noqa: F401

setup_logging(settings.log_level)
logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """应用生命周期：启动时确保数据目录存在；数据库不存在则直接建表（生产 exe 无 alembic）。"""
    ensure_data_dirs()
    from app.core.paths import DATABASE_PATH
    from app.models import Base
    from app.models.database import engine

    if not DATABASE_PATH.exists():
        Base.metadata.create_all(engine)
        logger.info("数据库不存在，已直接建表：%s", DATABASE_PATH)
    logger.info("EchoLearn 后端启动，监听 %s:%s", settings.host, settings.port)
    yield
    logger.info("EchoLearn 后端退出")


app = FastAPI(title="EchoLearn 英语听写学习器", lifespan=lifespan)

# 开发模式下 Electron 渲染进程（vite dev server，端口 5173）需要跨域访问
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        # 生产模式 Electron 用 file:// 加载（Origin: null），否则 JSON POST 预检 400
        "null",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# 生产模式会话令牌鉴权：Electron 主进程每次启动生成随机令牌，经环境变量注入；
# 除健康检查、静态媒体、OPTIONS 预检外，其余 HTTP 路由须携带 Authorization: Bearer <token>，
# 防止任意本地 null 来源（本地 HTML / 沙箱 iframe）读取设置、备份等敏感接口。
_API_TOKEN = os.environ.get("ECHOLEARN_API_TOKEN", "").strip()
_PUBLIC_PREFIXES = ("/health", "/media/")


class _TokenAuthMiddleware:
    """仅拦截 HTTP；WebSocket 鉴权在端点内单独校验（见 api/tasks.py）。"""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or not _API_TOKEN:
            return await self.app(scope, receive, send)
        method = scope.get("method", "")
        path = scope.get("path", "")
        if method == "OPTIONS" or any(path.startswith(p) for p in _PUBLIC_PREFIXES):
            return await self.app(scope, receive, send)
        headers = {
            k.decode("latin-1").lower(): v.decode("latin-1")
            for k, v in scope.get("headers", [])
        }
        query = parse_qs(scope.get("query_string", b"").decode("latin-1"))
        authed = (
            headers.get("authorization") == f"Bearer {_API_TOKEN}"
            or query.get("token", [""])[0] == _API_TOKEN
        )
        if not authed:
            response = JSONResponse({"detail": "unauthorized"}, status_code=401)
            await response(scope, receive, send)
            return
        await self.app(scope, receive, send)


app.add_middleware(_TokenAuthMiddleware)

app.include_router(health.router)
app.include_router(tasks.router)
app.include_router(videos.router)
app.include_router(settings_api.router)
app.include_router(dictation_api.router)
app.include_router(learning.router)
app.include_router(albums_api.router)
app.include_router(stats_router)
app.include_router(backup_router)

# 静态路由：只开放必要的媒体子目录（封面 / 字幕导出），不暴露 data/ 根目录
# （config.json / cookies.txt / echolearn.db / 用量文件 / 备份均不得直接静态提供）
ensure_data_dirs()
app.mount("/media/videos", StaticFiles(directory=str(DATA_DIR / "videos")), name="media-videos")
app.mount("/media/exports", StaticFiles(directory=str(DATA_DIR / "exports"), check_dir=False), name="media-exports")
