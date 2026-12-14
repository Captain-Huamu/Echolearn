/** 极简全局 toast（Zustand 实现，供占位提示与操作反馈使用）。 */

import { create } from "zustand";
import { friendlyError } from "@/lib/friendlyError";

export interface Toast {
  id: number;
  message: string;
  kind: "info" | "error" | "warning";
}

interface ToastState {
  toasts: Toast[];
  push: (message: string, kind?: Toast["kind"]) => void;
  dismiss: (id: number) => void;
}

let nextId = 1;

export const useToastStore = create<ToastState>()((set) => ({
  toasts: [],
  push: (message, kind = "info") => {
    const id = nextId++;
    set((s) => ({ toasts: [...s.toasts, { id, message, kind }] }));
    // 3.5 秒后自动消失
    setTimeout(() => {
      set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) }));
    }, 3500);
  },
  dismiss: (id) => set((s) => ({ toasts: s.toasts.filter((t) => t.id !== id) })),
}));

/** 非组件环境也可调用 */
export const toast = {
  info: (message: string) => useToastStore.getState().push(message, "info"),
  error: (message: string) => useToastStore.getState().push(friendlyError(message), "error"),
  warning: (message: string) => useToastStore.getState().push(message, "warning"),
};
