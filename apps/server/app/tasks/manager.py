"""内存任务管理器。

设计说明（对应规格「架构原则」第 2 条）：
- 所有耗时操作（下载、转写、翻译）都注册为后台任务，返回 task_id；
- 任务状态（进度百分比 + 当前阶段 + 日志）保存在内存中；
- 每次状态变更通过 WebSocket 广播给所有前端连接；
- 本阶段为单机个人应用，内存实现足够；后续如需持久化可替换为数据库实现。
"""

import asyncio
import uuid
from datetime import datetime
from typing import Any, Callable, Coroutine

from pydantic import BaseModel, Field

# 任务状态枚举值
STATUS_PENDING = "pending"
STATUS_RUNNING = "running"
STATUS_SUCCEEDED = "succeeded"
STATUS_FAILED = "failed"
STATUS_CANCELLED = "cancelled"


class TaskCancelledError(Exception):
    """任务被用户取消时由任务协程抛出（各耗时阶段定期检查取消标记后抛出）。"""


class TaskInfo(BaseModel):
    """单个任务的对外状态模型。"""

    id: str
    title: str
    status: str = STATUS_PENDING
    # 进度百分比 0~100
    percent: float = 0.0
    # 当前阶段描述（如「下载音频」「转写中」）
    stage: str = ""
    # 日志行（保留最近若干条）
    logs: list[str] = Field(default_factory=list)
    error: str | None = None
    # 关联元数据（如 {"video_id": 1}），前端据此把任务关联到素材卡片
    metadata: dict[str, Any] = Field(default_factory=dict)
    created_at: datetime = Field(default_factory=datetime.now)
    finished_at: datetime | None = None
    # 取消标记（不序列化到 API——通过 cancel 接口操作）
    cancel_requested: bool = Field(default=False, exclude=True)

    def snapshot(self) -> dict[str, Any]:
        """生成可 JSON 序列化的快照（datetime 转 ISO 字符串）。"""
        data = self.model_dump()
        data["created_at"] = self.created_at.isoformat()
        data["finished_at"] = self.finished_at.isoformat() if self.finished_at else None
        return data


# 任务协程类型：接收 TaskInfo 用于回报进度
TaskCoroutine = Callable[[TaskInfo], Coroutine[Any, Any, None]]


class TaskManager:
    """内存任务管理器：创建任务、更新进度、WebSocket 广播。"""

    _MAX_LOG_LINES = 200  # 单任务最多保留的日志行数

    def __init__(self) -> None:
        self._tasks: dict[str, TaskInfo] = {}
        self._subscribers: set[Any] = set()  # WebSocket 连接集合
        self._lock = asyncio.Lock()
        # 排队机制：同 queue_key 的任务串行执行（如 download → 一次只下一个）
        self._queue_locks: dict[str, asyncio.Lock] = {}

    # ---------- 订阅管理（WebSocket） ----------

    async def subscribe(self, ws: Any) -> None:
        async with self._lock:
            self._subscribers.add(ws)

    async def unsubscribe(self, ws: Any) -> None:
        async with self._lock:
            self._subscribers.discard(ws)

    async def _broadcast(self, task: TaskInfo) -> None:
        """向所有订阅者推送任务快照；失败的连接会被移除。"""
        message = {"type": "task_update", "task": task.snapshot()}
        dead: list[Any] = []
        for ws in list(self._subscribers):
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._subscribers.discard(ws)

    # ---------- 任务生命周期 ----------

    async def create_task(
        self, title: str, coro: TaskCoroutine, metadata: dict[str, Any] | None = None,
        queue_key: str | None = None,
    ) -> TaskInfo:
        """创建任务并调度执行，返回任务信息。metadata 可携带 video_id 等关联信息。

        queue_key 给定时，同 key 的任务**串行排队**执行（前一个跑完才轮到下一个），
        排队期间任务保持 pending 状态、stage 显示「排队中」。
        """
        task = TaskInfo(id=uuid.uuid4().hex[:12], title=title, metadata=metadata or {})
        self._tasks[task.id] = task
        asyncio.create_task(self._run_queued(task, coro, queue_key))
        return task

    async def _run_queued(self, task: TaskInfo, coro: TaskCoroutine,
                          queue_key: str | None) -> None:
        """按 queue_key 排队执行；无 key 直接执行。"""
        if not queue_key:
            await self._run(task, coro)
            return
        lock = self._queue_locks.setdefault(queue_key, asyncio.Lock())
        await self.update_progress(task, 0.0, "排队中")
        async with lock:
            await self._run(task, coro)

    async def _run(self, task: TaskInfo, coro: TaskCoroutine) -> None:
        """执行任务协程，捕获异常并更新最终状态。"""
        task.status = STATUS_RUNNING
        await self._broadcast(task)
        try:
            await coro(task)
            if task.status == STATUS_RUNNING:  # 协程未自行标记失败则为成功
                task.status = STATUS_SUCCEEDED
                task.percent = 100.0
        except TaskCancelledError:
            task.status = STATUS_CANCELLED
            await self.append_log(task, "任务已被用户停止")
        except Exception as exc:
            task.status = STATUS_FAILED
            task.error = str(exc)
            await self.append_log(task, f"任务失败：{exc}")
        task.finished_at = datetime.now()
        await self._broadcast(task)

    # ---------- 取消 ----------

    async def request_cancel(self, task_id: str) -> bool:
        """请求取消任务（仅打标记，由各耗时阶段检查并优雅退出）。任务不存在或已结束返回 False。"""
        task = self._tasks.get(task_id)
        if task is None or task.status not in (STATUS_PENDING, STATUS_RUNNING):
            return False
        task.cancel_requested = True
        await self.append_log(task, "已请求停止，等待当前阶段安全退出…")
        return True

    @staticmethod
    def check_cancelled(task: TaskInfo) -> None:
        """耗时阶段定期调用：已请求取消则抛 TaskCancelledError 优雅退出。"""
        if task.cancel_requested:
            raise TaskCancelledError()

    # ---------- 进度更新 ----------

    async def update_progress(self, task: TaskInfo, percent: float, stage: str = "") -> None:
        """更新进度百分比与当前阶段，并广播。"""
        task.percent = max(0.0, min(100.0, percent))
        if stage:
            task.stage = stage
        await self._broadcast(task)

    async def append_log(self, task: TaskInfo, message: str) -> None:
        """追加一行日志（带时间戳），并广播。"""
        line = f"[{datetime.now().strftime('%H:%M:%S')}] {message}"
        task.logs.append(line)
        if len(task.logs) > self._MAX_LOG_LINES:
            task.logs = task.logs[-self._MAX_LOG_LINES :]
        await self._broadcast(task)

    # ---------- 查询 ----------

    def list_tasks(self) -> list[TaskInfo]:
        """按创建时间倒序返回全部任务。"""
        return sorted(self._tasks.values(), key=lambda t: t.created_at, reverse=True)

    def get_task(self, task_id: str) -> TaskInfo | None:
        return self._tasks.get(task_id)


# 全局单例
task_manager = TaskManager()
