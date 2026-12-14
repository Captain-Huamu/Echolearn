/**
 * 全局「任务中心」面板：固定在右下角，可展开。
 * 显示任务列表、进度条、日志；数据来自 Zustand + WebSocket 推送。
 */

import { ChevronDown, ChevronUp, FlaskConical, ListTodo, Loader2, RotateCcw } from "lucide-react";
import { useEffect } from "react";
import { Button } from "@/components/ui/button";
import { Progress } from "@/components/ui/progress";
import { createDemoTask, cancelTask, resumeOcr } from "@/lib/api/tasks";
import { redownloadFailed } from "@/lib/api/videos";
import { useTasksStore } from "@/stores/tasks";
import { toast } from "@/stores/toast";
import type { TaskStatus } from "@/types/task";

/** 任务状态的中文标签与颜色。 */
const STATUS_META: Record<TaskStatus, { label: string; className: string }> = {
  pending: { label: "排队中", className: "text-muted-foreground" },
  running: { label: "进行中", className: "text-blue-500" },
  succeeded: { label: "已完成", className: "text-green-500" },
  failed: { label: "失败", className: "text-red-500" },
  cancelled: { label: "已停止", className: "text-amber-500" },
};

export function TaskCenter() {
  const { tasks, wsStatus, expanded, setExpanded, connect } = useTasksStore();

  // 挂载时建立 WebSocket 连接（组件常驻，全局只连一次）
  useEffect(() => {
    connect();
  }, [connect]);

  const runningCount = tasks.filter((t) => t.status === "running" || t.status === "pending").length;

  return (
    <div className="fixed bottom-4 right-4 z-50 w-96 rounded-lg border bg-card shadow-lg">
      {/* 标题栏：点击展开/收起 */}
      <button
        className="flex w-full items-center justify-between rounded-t-lg px-4 py-2 text-sm font-medium hover:bg-accent"
        onClick={() => setExpanded(!expanded)}
      >
        <span className="flex items-center gap-2">
          <ListTodo className="h-4 w-4" />
          任务中心
          {runningCount > 0 && (
            <span className="flex items-center gap-1 text-blue-500">
              <Loader2 className="h-3 w-3 animate-spin" />
              {runningCount}
            </span>
          )}
        </span>
        <span className="flex items-center gap-2 text-xs text-muted-foreground">
          {wsStatus === "open" ? "已连接" : "未连接"}
          {expanded ? <ChevronDown className="h-4 w-4" /> : <ChevronUp className="h-4 w-4" />}
        </span>
      </button>

      {expanded && (
        <div className="max-h-80 overflow-y-auto border-t p-3">
          {/* 重新下载失败项 + 演示任务 */}
          <Button
            variant="outline"
            size="sm"
            className="mb-2 w-full"
            onClick={() => {
              if (!confirm("将串行重新下载所有「下载失败」（无视频文件）的视频，确认？")) return;
              redownloadFailed()
                .then(() => toast.info("重新下载失败项任务已创建"))
                .catch((err: Error) => toast.error(err.message));
            }}
          >
            <RotateCcw className="h-3 w-3" />
            重新下载失败项
          </Button>
          <Button
            variant="outline"
            size="sm"
            className="mb-3 w-full"
            onClick={() => {
              createDemoTask().catch((err: Error) => alert(`创建演示任务失败：${err.message}`));
            }}
          >
            <FlaskConical className="h-3 w-3" />
            运行演示任务（5 秒）
          </Button>

          {tasks.length === 0 ? (
            <p className="py-4 text-center text-sm text-muted-foreground">暂无任务</p>
          ) : (
            <ul className="space-y-3">
              {tasks.map((task) => (
                <li key={task.id} className="rounded-md border p-2">
                  <div className="mb-1 flex items-center justify-between text-sm">
                    <span className="truncate font-medium">{task.title}</span>
                    <span className="flex items-center gap-1">
                      <span className={STATUS_META[task.status].className}>
                        {STATUS_META[task.status].label}
                      </span>
                      {/* 运行中：停止按钮（二次确认）；已取消的 OCR 任务：继续（断点续跑） */}
                      {(task.status === "running" || task.status === "pending") && (
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-6 px-2 text-xs text-red-500"
                          onClick={() => {
                            if (confirm(`停止任务「${task.title}」？`)) {
                              cancelTask(task.id).catch((e: Error) =>
                                alert(`停止失败：${e.message}`)
                              );
                            }
                          }}
                        >
                          停止
                        </Button>
                      )}
                      {task.status === "cancelled" && task.title.includes("OCR") && (
                        <Button
                          variant="ghost"
                          size="sm"
                          className="h-6 px-2 text-xs text-blue-500"
                          onClick={() => {
                            const videoId = task.metadata?.video_id as number | undefined;
                            if (!videoId) return;
                            resumeOcr(videoId).catch((e: Error) =>
                              alert(`继续失败：${e.message}`)
                            );
                          }}
                        >
                          继续
                        </Button>
                      )}
                    </span>
                  </div>
                  <Progress value={task.percent} />
                  <div className="mt-1 flex justify-between text-xs text-muted-foreground">
                    <span>{task.stage}</span>
                    <span>{Math.round(task.percent)}%</span>
                  </div>
                  {task.error && <p className="mt-1 text-xs text-red-500">{task.error}</p>}
                  {task.logs.length > 0 && (
                    <details className="mt-1">
                      <summary className="cursor-pointer text-xs text-muted-foreground">
                        日志（{task.logs.length} 行）
                      </summary>
                      <pre className="mt-1 max-h-24 overflow-y-auto rounded bg-muted p-1 text-xs">
                        {task.logs.join("\n")}
                      </pre>
                    </details>
                  )}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}
