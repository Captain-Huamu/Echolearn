/** 无边框窗口的自定义标题栏：拖拽区 + 置顶/最小化/最大化/关闭按钮。 */

import { Copy, Minus, Pin, PinOff, Square, X } from "lucide-react";
import { useEffect, useState } from "react";
import { cn } from "@/lib/utils";

/** 取窗口控制桥（纯浏览器开发模式下为 null，按钮静默失效）。 */
function getControls() {
  return window.echolearn?.windowControls ?? null;
}

export function TitleBar() {
  const controls = getControls();
  const [pinned, setPinned] = useState(false);
  const [maximized, setMaximized] = useState(false);

  useEffect(() => {
    if (!controls) return;
    controls.isMaximized().then(setMaximized).catch(() => {});
    return controls.onMaximizedChange(setMaximized);
  }, [controls]);

  const togglePin = async () => {
    if (!controls) return;
    try {
      setPinned(await controls.setAlwaysOnTop(!pinned));
    } catch {
      /* 无窗口控制时静默 */
    }
  };

  const btn =
    "titlebar-no-drag flex h-8 w-8 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-accent";

  return (
    <div className="titlebar-drag flex h-10 shrink-0 select-none items-center gap-0.5 border-b bg-card pl-3">
      <span className="text-xs font-semibold text-muted-foreground">EchoLearn</span>
      <div className="flex-1" />

      {/* 置顶：固定在最前方（最小化按钮左侧） */}
      <button
        type="button"
        onClick={togglePin}
        title={pinned ? "取消窗口置顶" : "窗口置顶"}
        className={cn(
          btn,
          pinned ? "bg-primary/15 text-primary hover:bg-primary/20" : "hover:bg-accent"
        )}
      >
        {pinned ? <Pin className="h-4 w-4" /> : <PinOff className="h-4 w-4" />}
      </button>

      {/* 最小化 */}
      <button type="button" onClick={() => controls?.minimize()} title="最小化" className={btn}>
        <Minus className="h-4 w-4" />
      </button>

      {/* 最大化 / 还原 */}
      <button
        type="button"
        onClick={() => controls?.toggleMaximize()}
        title={maximized ? "还原" : "最大化"}
        className={btn}
      >
        {maximized ? <Copy className="h-4 w-4" /> : <Square className="h-4 w-4" />}
      </button>

      {/* 关闭 */}
      <button
        type="button"
        onClick={() => controls?.close()}
        title="关闭"
        className={cn(btn, "hover:bg-destructive hover:text-destructive-foreground")}
      >
        <X className="h-4 w-4" />
      </button>
    </div>
  );
}
