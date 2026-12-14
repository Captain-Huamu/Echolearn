/** 长句视觉分行：原句仍作为一个听写单元，每段仅提供独立循环播放。 */

import { Square, Volume2 } from "lucide-react";
import { useState } from "react";
import { Button } from "@/components/ui/button";
import type { SentenceChunk } from "@/lib/api/dictation";
import { buildHint } from "./hint";

interface SentenceChunksProps {
  open: boolean;
  loading: boolean;
  chunks: SentenceChunk[];
  activeIndex: number;
  disabled?: boolean;
  pauseMs: number;
  displayMode: "full" | "first-letter";
  onPauseMsChange: (value: number) => void;
  onDisplayModeChange: (mode: "full" | "first-letter") => void;
  onToggle: () => void;
  onToggleChunk: (index: number) => void;
}

export function SentenceChunks({
  open,
  loading,
  chunks,
  activeIndex,
  disabled,
  pauseMs,
  displayMode,
  onPauseMsChange,
  onDisplayModeChange,
  onToggle,
  onToggleChunk,
}: SentenceChunksProps) {
  // 首字母提示模式下「长按看完整文本、松开恢复」的当前按压段
  const [pressedIndex, setPressedIndex] = useState(-1);

  return (
    <div className="rounded-md border">
      <div className="flex items-center justify-between px-3 py-2">
        <span className="text-xs text-muted-foreground">句子太长？按意群逐段反复听，仍按整句提交</span>
        <Button
          variant="outline"
          size="sm"
          onClick={onToggle}
          disabled={disabled || loading}
          title={open ? "收起" : "拆分细听（展开后按数字键 1~N 播放/停止对应段）"}
        >
          {loading ? "拆分中…" : open ? "收起" : "拆分细听"}
        </Button>
      </div>
      {open && chunks.length > 0 && (
        <div className="space-y-2 border-t p-2">
          <div className="flex flex-wrap items-center justify-between gap-2 text-xs text-muted-foreground">
            <div className="flex items-center gap-1">
              <Button
                variant={displayMode === "full" ? "default" : "outline"}
                size="sm"
                className="h-7 px-2 text-xs"
                onClick={() => onDisplayModeChange("full")}
              >
                完整字幕
              </Button>
              <Button
                variant={displayMode === "first-letter" ? "default" : "outline"}
                size="sm"
                className="h-7 px-2 text-xs"
                onClick={() => onDisplayModeChange("first-letter")}
              >
                首字母提示
              </Button>
              <span className="ml-1">数字键 1~{chunks.length} 播放/停止对应段{displayMode === "first-letter" ? " · 长按看全文" : ""}</span>
            </div>
            <label className="flex items-center gap-2">
              重播间隔 {pauseMs}ms
              <input
                type="range"
                min={0}
                max={3000}
                step={100}
                value={pauseMs}
                onChange={(e) => onPauseMsChange(Number(e.target.value))}
                title="段尾播完后的停顿"
              />
            </label>
          </div>
          {chunks.map((chunk, index) => (
            <div
              key={index}
              className={`flex items-start gap-2 rounded px-2 py-1.5 ${
                activeIndex === index ? "bg-primary/10" : "hover:bg-muted/60"
              }`}
            >
              <span
                className="shrink-0 pt-1 font-mono text-xs text-muted-foreground"
                title={`快捷键：数字键 ${index + 1}`}
              >
                {index + 1}
              </span>
              <Button
                variant={activeIndex === index ? "default" : "ghost"}
                size="sm"
                className="h-7 shrink-0 px-2 text-xs"
                onClick={() => onToggleChunk(index)}
                title={`${chunk.start.toFixed(2)}s ~ ${chunk.end.toFixed(2)}s；循环播放，点击停止`}
              >
                {activeIndex === index ? <Square className="h-3 w-3" /> : <Volume2 className="h-3 w-3" />}
                {activeIndex === index ? "停止" : "听这段"}
              </Button>
              <span
                className={`pt-1 font-mono text-sm leading-6 ${
                  displayMode === "first-letter" ? "cursor-pointer select-none touch-none" : ""
                }`}
                title={displayMode === "first-letter" ? "长按显示完整文本，松开恢复" : undefined}
                onPointerDown={() => {
                  if (displayMode === "first-letter") setPressedIndex(index);
                }}
                onPointerUp={() => setPressedIndex(-1)}
                onPointerLeave={() => setPressedIndex(-1)}
                onPointerCancel={() => setPressedIndex(-1)}
                onContextMenu={(e) => e.preventDefault()}
              >
                {displayMode === "full" || pressedIndex === index
                  ? chunk.text
                  : buildHint(chunk.text, "first-letter", 0)}
              </span>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
