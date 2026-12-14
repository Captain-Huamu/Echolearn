"""设置 API：读取/更新应用设置（语音识别、大模型等）。"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.models.database import get_db
from app.services.asr.base import list_asr_providers
from app.services.settings_service import SETTING_SCHEMA, get_all_settings, update_settings

router = APIRouter(prefix="/settings", tags=["settings"])


class SettingsUpdate(BaseModel):
    """设置更新请求：{key: value}，仅接受 schema 中定义的 key。"""

    values: dict[str, str]


@router.get("")
async def get_settings(db: Session = Depends(get_db)) -> dict:
    """返回全部设置项有效值 + 元信息（分组/说明/可选 ASR 引擎/LLM 供应商状态）。"""
    values = get_all_settings(db)
    return {
        "values": values,
        "schema": {
            key: {"section": m["section"], "label": m.get("label", key)}
            for key, m in SETTING_SCHEMA.items()
        },
        "asr_providers": list_asr_providers(),
    }


@router.put("")
async def put_settings(req: SettingsUpdate, db: Session = Depends(get_db)) -> dict:
    """更新设置项（写入 AppSetting 表），返回更新后的全量值。"""
    try:
        values = update_settings(db, req.values)
    except RuntimeError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"values": values}


@router.post("/clear-space-cache")
async def clear_space_cache() -> dict:
    """清空 UP 主空间列表缓存。"""
    from app.services.batch_service import clear_space_cache as _clear

    _clear()
    return {"cleared": True}
