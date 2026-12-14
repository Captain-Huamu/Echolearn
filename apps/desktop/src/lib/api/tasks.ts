/** 后台任务 API。 */

import type { TaskInfo } from "@/types/task";
import { request, WS_BASE, API_TOKEN } from "./client";

/** 获取全部任务列表。 */
export function fetchTasks(): Promise<TaskInfo[]> {
  return request<TaskInfo[]>("/tasks");
}

/** 查询单个任务。 */
export function fetchTask(taskId: string): Promise<TaskInfo> {
  return request<TaskInfo>(`/tasks/${taskId}`);
}

/** 创建演示任务（5 秒模拟进度），返回 task_id。 */
export async function createDemoTask(): Promise<string> {
  const res = await request<{ task_id: string }>("/tasks/demo", { method: "POST" });
  return res.task_id;
}

/** 停止任务（打取消标记，各阶段边界优雅退出）。 */
export function cancelTask(taskId: string): Promise<{ task_id: string }> {
  return request(`/tasks/${taskId}/cancel`, { method: "POST" });
}

/** 继续被取消的 OCR 任务（断点续跑）。 */
export function resumeOcr(videoId: number): Promise<{ task_id: string }> {
  return request(`/videos/${videoId}/reocr?resume=true`, { method: "POST" });
}

/** 建立任务推送 WebSocket 连接。 */
export function connectTasksSocket(): WebSocket {
  const token = API_TOKEN ? `?token=${encodeURIComponent(API_TOKEN)}` : "";
  return new WebSocket(`${WS_BASE}/ws/tasks${token}`);
}
