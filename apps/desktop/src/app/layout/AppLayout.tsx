/** 主布局：顶部标题栏（无边框窗口控制）+ 左侧导航 + 右侧内容区 + 全局任务中心。 */

import {
  BookOpenText,
  ChartLine,
  GripVertical,
  Headphones,
  Library,
  PenLine,
  RotateCcw,
  Settings,
} from "lucide-react";
import { useState } from "react";
import { NavLink, Outlet } from "react-router-dom";
import { TaskCenter } from "@/components/TaskCenter";
import { ThemeToggle } from "@/components/ThemeToggle";
import { TitleBar } from "@/components/TitleBar";
import { Toaster } from "@/components/Toaster";
import { Onboarding } from "@/components/Onboarding";
import { WordLookupDialog } from "@/components/WordLookup";
import { cn } from "@/lib/utils";
import { MIDDLE_KEYS, useNavOrder } from "@/stores/navOrder";

/** 左侧导航项（key 固定；素材库固定第一、设置固定最后，中间项可拖动排序）。 */
const NAV_ITEMS: Record<string, { to: string; label: string; icon: typeof Library }> = {
  library: { to: "/library", label: "素材库", icon: Library },
  dictation: { to: "/dictation", label: "听写", icon: PenLine },
  review: { to: "/review", label: "复习", icon: RotateCcw },
  vocabulary: { to: "/vocabulary", label: "生词本", icon: BookOpenText },
  stats: { to: "/stats", label: "统计", icon: ChartLine },
  background: { to: "/background", label: "背景播放", icon: Headphones },
  settings: { to: "/settings", label: "设置", icon: Settings },
};

const FIXED_FIRST = "library";
const FIXED_LAST = "settings";

export function AppLayout() {
  const order = useNavOrder((s) => s.order);
  const setOrder = useNavOrder((s) => s.setOrder);
  const [dragKey, setDragKey] = useState<string | null>(null);

  // 中间项：自定义顺序，缺的（老版本/新增项）兜底补末尾
  const middle = order.filter((k) => NAV_ITEMS[k] && k !== FIXED_FIRST && k !== FIXED_LAST);
  const missing = MIDDLE_KEYS.filter((k) => !middle.includes(k));
  const keys = [FIXED_FIRST, ...middle, ...missing, FIXED_LAST];

  const moveBefore = (dragged: string, target: string) => {
    const full = [...middle, ...missing];
    const without = full.filter((k) => k !== dragged);
    const idx = without.indexOf(target);
    const next = [...without];
    next.splice(idx < 0 ? next.length : idx, 0, dragged);
    setOrder(next);
  };

  return (
    <div className="flex h-screen flex-col">
      {/* 顶部标题栏（无边框窗口：拖拽区 + 置顶/最小化/最大化/关闭） */}
      <TitleBar />

      <div className="flex min-h-0 flex-1">
        {/* 左侧导航 */}
        <aside className="flex w-52 flex-col border-r bg-card">
          <div className="flex items-center justify-between px-4 py-4">
            <h1 className="text-lg font-bold">EchoLearn</h1>
            <ThemeToggle />
          </div>
          <nav className="flex-1 space-y-1 px-2">
            {keys.map((key) => {
              const { to, label, icon: Icon } = NAV_ITEMS[key];
              const isMiddle = key !== FIXED_FIRST && key !== FIXED_LAST;
              return (
                <NavLink
                  key={key}
                  to={to}
                  draggable={isMiddle}
                  onDragStart={() => {
                    if (isMiddle) setDragKey(key);
                  }}
                  onDragEnd={() => setDragKey(null)}
                  onDragOver={(e) => {
                    if (isMiddle) e.preventDefault();
                  }}
                  onDrop={(e) => {
                    if (isMiddle && dragKey && dragKey !== key) {
                      e.preventDefault();
                      moveBefore(dragKey, key);
                    }
                  }}
                  title={isMiddle ? "拖动可调整导航顺序" : undefined}
                  className={({ isActive }) =>
                    cn(
                      "group flex items-center gap-3 rounded-md px-3 py-2 text-sm font-medium transition-colors",
                      isMiddle && "cursor-grab active:cursor-grabbing",
                      isActive
                        ? "bg-primary text-primary-foreground"
                        : "text-muted-foreground hover:bg-accent hover:text-accent-foreground"
                    )
                  }
                >
                  <Icon className="h-4 w-4" />
                  <span className="flex-1">{label}</span>
                  {isMiddle && (
                    <GripVertical className="h-3.5 w-3.5 opacity-0 transition-opacity group-hover:opacity-40" />
                  )}
                </NavLink>
              );
            })}
          </nav>
          <p className="px-4 py-3 text-xs text-muted-foreground">
            请仅下载你有权使用的内容
          </p>
        </aside>

        {/* 右侧内容区 */}
        <main className="flex-1 overflow-y-auto p-6">
          <Outlet />
        </main>
      </div>

      {/* 全局任务中心（右下角悬浮） */}
      <TaskCenter />
      {/* 全局 toast（右上角） */}
      <Toaster />
      {/* 双击查词弹窗 */}
      <WordLookupDialog />
      {/* 新手引导（首次启动） */}
      <Onboarding />
    </div>
  );
}
