"""健康检查接口。"""

from fastapi import APIRouter

from app import __version__

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict[str, str]:
    """健康检查：Electron 主进程轮询此接口确认后端就绪。"""
    return {"status": "ok", "version": __version__}
