"""后台任务相关接口：查询任务、演示任务、WebSocket 推送。"""

import asyncio
import os

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect

from app.tasks.manager import TaskInfo, task_manager

router = APIRouter(tags=["tasks"])


@router.get("/tasks")
async def list_tasks() -> list[dict]:
    """返回全部任务（按创建时间倒序）。"""
    return [t.snapshot() for t in task_manager.list_tasks()]


@router.get("/tasks/{task_id}")
async def get_task(task_id: str) -> dict:
    """查询单个任务状态。"""
    task = task_manager.get_task(task_id)
    if task is None:
        raise HTTPException(status_code=404, detail=f"任务不存在：{task_id}")
    return task.snapshot()


@router.post("/tasks/{task_id}/cancel")
async def cancel_task(task_id: str) -> dict:
    """请求停止任务（打取消标记，各耗时阶段在边界优雅退出并置为 cancelled）。"""
    if not await task_manager.request_cancel(task_id):
        raise HTTPException(status_code=400, detail="任务不存在或已结束，无法停止")
    return {"task_id": task_id, "cancel_requested": True}


@router.post("/tasks/demo")
async def create_demo_task() -> dict:
    """演示任务：模拟 5 秒进度推进，用于验证任务系统全链路。"""

    async def demo(task: TaskInfo) -> None:
        await task_manager.append_log(task, "演示任务启动")
        for step in range(1, 11):
            await asyncio.sleep(0.5)
            percent = step * 10.0
            await task_manager.update_progress(task, percent, stage=f"模拟处理 {step}/10")
            await task_manager.append_log(task, f"进度 {int(percent)}%")
        await task_manager.append_log(task, "演示任务完成")

    task = await task_manager.create_task("演示任务（5 秒模拟进度）", demo)
    return {"task_id": task.id}


@router.websocket("/ws/tasks")
async def ws_tasks(ws: WebSocket) -> None:
    """WebSocket：连接后立即下发全部任务快照，之后实时推送更新。"""
    token = os.environ.get("ECHOLEARN_API_TOKEN", "").strip()
    if token and ws.query_params.get("token") != token:
        await ws.close(code=1008)  # policy violation：令牌缺失或不匹配
        return
    await ws.accept()
    await task_manager.subscribe(ws)
    try:
        # 初次连接发送全量快照，便于前端恢复状态
        await ws.send_json(
            {"type": "snapshot", "tasks": [t.snapshot() for t in task_manager.list_tasks()]}
        )
        while True:
            # 保持连接；客户端可发送 ping，暂不做处理
            await ws.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        await task_manager.unsubscribe(ws)
