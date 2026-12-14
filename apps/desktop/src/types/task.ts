/** 与后端共享的任务类型定义（对应 app/tasks/manager.py 的 TaskInfo）。 */

export type TaskStatus = "pending" | "running" | "succeeded" | "failed" | "cancelled";

export interface TaskInfo {
  id: string;
  title: string;
  status: TaskStatus;
  /** 进度百分比 0~100 */
  percent: number;
  /** 当前阶段描述 */
  stage: string;
  /** 日志行 */
  logs: string[];
  error: string | null;
  /** 关联元数据（如 video_id），后端任务创建时写入 */
  metadata: Record<string, unknown>;
  created_at: string;
  finished_at: string | null;
}

/** WebSocket 推送消息 */
export type TaskWsMessage =
  | { type: "snapshot"; tasks: TaskInfo[] }
  | { type: "task_update"; task: TaskInfo };
