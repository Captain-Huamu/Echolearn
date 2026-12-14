/** 任务中心状态：任务列表 + WebSocket 连接管理。 */

import { create } from "zustand";
import { connectTasksSocket } from "@/lib/api/tasks";
import type { TaskInfo, TaskWsMessage } from "@/types/task";

type WsStatus = "connecting" | "open" | "closed";

interface TasksState {
  tasks: TaskInfo[];
  wsStatus: WsStatus;
  /** 面板是否展开 */
  expanded: boolean;
  setExpanded: (expanded: boolean) => void;
  /** 建立 WebSocket 连接（断线自动重连） */
  connect: () => void;
}

let socket: WebSocket | null = null;
let reconnectTimer: ReturnType<typeof setTimeout> | null = null;

export const useTasksStore = create<TasksState>()((set, get) => ({
  tasks: [],
  wsStatus: "closed",
  expanded: false,
  setExpanded: (expanded) => set({ expanded }),

  connect: () => {
    // 避免重复连接
    if (socket && (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING)) {
      return;
    }
    set({ wsStatus: "connecting" });
    socket = connectTasksSocket();

    socket.onopen = () => set({ wsStatus: "open" });

    socket.onmessage = (event: MessageEvent<string>) => {
      const msg = JSON.parse(event.data) as TaskWsMessage;
      if (msg.type === "snapshot") {
        set({ tasks: msg.tasks });
      } else if (msg.type === "task_update") {
        const updated = msg.task;
        set((state) => {
          const idx = state.tasks.findIndex((t) => t.id === updated.id);
          if (idx >= 0) {
            const tasks = [...state.tasks];
            tasks[idx] = updated;
            return { tasks };
          }
          return { tasks: [updated, ...state.tasks] };
        });
      }
    };

    socket.onclose = () => {
      set({ wsStatus: "closed" });
      socket = null;
      // 3 秒后自动重连
      if (reconnectTimer) clearTimeout(reconnectTimer);
      reconnectTimer = setTimeout(() => get().connect(), 3000);
    };

    socket.onerror = () => {
      socket?.close();
    };
  },
}));
