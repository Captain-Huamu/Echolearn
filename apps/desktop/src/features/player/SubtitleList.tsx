/** 右侧字幕列表：顶部多轨开关（带来源徽章），当前句高亮处并排显示所选各轨文本。
    支持：双击单词查词、划选文本弹出「翻译」键做划句翻译（投喂上下文）。 */

import { memo, useEffect, useRef, useState } from "react";
import { GripVertical, Languages, Loader2, X } from "lucide-react";
import { createPortal } from "react-dom";
import { useWordLookup } from "@/components/WordLookup";
import { analyzeSelection, type SelectionAnalysis } from "@/lib/api/learning";
import { friendlyError } from "@/lib/friendlyError";
import type { SegmentOut } from "@/lib/api/subtitles";
import { cn } from "@/lib/utils";

/** 秒 → mm:ss */
export function fmtTime(seconds: number): string {
  const m = Math.floor(seconds / 60);
  const s = Math.floor(seconds % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
}

/** 轨 kind → 中文名 */
export const TRACK_KIND_LABELS: Record<string, string> = {
  zh_original: "中文原字幕",
  en_original: "英文原字幕",
  en_asr: "AI 听写",
  en_ai_translate: "AI 翻译",
  zh_ocr: "中文 OCR",
  en_ocr: "英文 OCR",
};

/** 轨 source → 来源徽章（AI/LLM 标签只挂在实际用了 LLM 的产出上）。 */
export function sourceBadge(source: string): { label: string; llm: boolean } {
  const llm = source.includes("llm") || source.includes("kimi");
  if (source.startsWith("ocr+llm")) return { label: "OCR+AI", llm: true };
  if (source.startsWith("llm")) return { label: "AI", llm: true };
  switch (source) {
    case "cc":
      return { label: "CC", llm: false };
    case "embedded":
      return { label: "内嵌", llm: false };
    case "ocr":
      return { label: "OCR", llm: false };
    case "faster-whisper":
      return { label: "ASR", llm: false };
    default:
      return { label: source || "?", llm };
  }
}

/** 英文轨优先级（划句翻译投喂上下文用英文）。 */
const EN_KINDS = ["en_original", "en_asr", "en_ai_translate", "en_ocr"];

function enText(seg: SegmentOut): string {
  for (const k of EN_KINDS) if (seg.texts[k]) return seg.texts[k];
  return Object.values(seg.texts)[0] ?? "";
}

interface TrackInfo {
  kind: string;
  source: string;
}

interface SubtitleListProps {
  segments: SegmentOut[];
  currentIndex: number;
  /** 该视频实际存在的轨（kind + source） */
  tracks: TrackInfo[];
  /** 已选中的轨 kind（持久化由父组件负责） */
  selectedKinds: string[];
  onToggleKind: (kind: string) => void;
  onSeek: (seconds: number) => void;
  /** 拖动排序后回调（传入新的轨 kind 顺序）。 */
  onReorder: (orderedKinds: string[]) => void;
}

/** 单词渲染：单击查词（延迟以区分双击）、双击取消查词（播放由 li 的 onDoubleClick 处理）。 */
function ClickableWord({
  text,
  segmentId,
  className,
}: {
  text: string;
  segmentId: number;
  className?: string;
}) {
  const open = useWordLookup((s) => s.open);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const words = text.split(/(\s+)/);
  return (
    <span className={className}>
      {words.map((w, i) =>
        /^\s+$/.test(w) ? (
          <span key={i}>{w}</span>
        ) : (
          <span
            key={i}
            className="cursor-pointer rounded hover:bg-white/10"
            title="单击查词，双击播放本句"
            onClick={() => {
              const clean = w.replace(/[^\w'-]/g, "");
              if (!clean) return;
              if (timer.current) clearTimeout(timer.current);
              timer.current = setTimeout(() => {
                open(clean, segmentId, false);
                timer.current = null;
              }, 250);
            }}
            onDoubleClick={() => {
              if (timer.current) {
                clearTimeout(timer.current);
                timer.current = null;
              }
            }}
          >
            {w}
          </span>
        )
      )}
    </span>
  );
}

export const SubtitleList = memo(function SubtitleList({
  segments,
  currentIndex,
  tracks,
  selectedKinds,
  onToggleKind,
  onSeek,
  onReorder,
}: SubtitleListProps) {
  const listRef = useRef<HTMLUListElement>(null);
  const [dragKind, setDragKind] = useState<string | null>(null);

  // 划句翻译状态：选区 / 加载中 / 结果 / 错误
  const [selection, setSelection] = useState<{
    text: string;
    x: number;
    y: number;
    segIdx: number;
  } | null>(null);
  const [analyzing, setAnalyzing] = useState(false);
  const [analysis, setAnalysis] = useState<SelectionAnalysis | null>(null);
  const [analyzeError, setAnalyzeError] = useState("");
  // 结果浮卡的锚点（贴近选区，非模态，不遮挡字幕）
  const [resultPos, setResultPos] = useState<{ x: number; y: number } | null>(null);
  const reqSeq = useRef(0);

  // 芯片顺序：已选轨按 selectedKinds 顺序在前，未选轨在后（保持 tracks 原顺序）
  const trackByKind = new Map(tracks.map((t) => [t.kind, t]));
  const orderedChips = [
    ...selectedKinds.filter((k) => trackByKind.has(k)).map((k) => trackByKind.get(k)!),
    ...tracks.filter((t) => !selectedKinds.includes(t.kind)),
  ];

  /** 把 dragKind 移到 targetKind 之前。 */
  const handleDrop = (targetKind: string) => {
    if (!dragKind || dragKind === targetKind) return;
    const without = selectedKinds.filter((k) => k !== dragKind);
    const idx = without.indexOf(targetKind);
    const next = [...without];
    next.splice(idx < 0 ? next.length : idx, 0, dragKind);
    setDragKind(null);
    onReorder(next);
  };

  // 当前句变化时滚动到列表中央，避免高亮句总贴在底部
  useEffect(() => {
    const el = listRef.current?.querySelector<HTMLLIElement>(`li[data-idx="${currentIndex}"]`);
    el?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [currentIndex]);

  /** 划选文本：多词/短语/句子选区 → 弹出翻译键（单词选区交给双击查词）。
      同步读选区（不 setTimeout），避免被随后的 click→seek 重渲染清掉。 */
  const handleMouseUp = () => {
    const sel = window.getSelection();
    if (!sel || sel.isCollapsed || !sel.toString().trim()) {
      setSelection(null);
      return;
    }
    const text = sel.toString().trim();
    // 单词级选区（无空格）走双击查词，划句翻译只对多词/短语/句子生效
    if (!/\s/.test(text)) {
      setSelection(null);
      return;
    }
    const node = sel.anchorNode;
    const li = node?.parentElement?.closest?.("li[data-idx]") as HTMLElement | null;
    if (!li || !listRef.current?.contains(li)) {
      setSelection(null);
      return;
    }
    const segIdx = Number(li.getAttribute("data-idx"));
    const rect = sel.getRangeAt(0).getBoundingClientRect();
    setSelection({ text, x: rect.left, y: rect.bottom, segIdx });
  };

  /** 上下文：选区所在句 + 前后句英文，投喂给 LLM 求准确翻译。 */
  const buildContext = (segIdx: number) => {
    const parts: string[] = [];
    if (segIdx > 0) parts.push(enText(segments[segIdx - 1]));
    parts.push(enText(segments[segIdx]));
    if (segIdx < segments.length - 1) parts.push(enText(segments[segIdx + 1]));
    return parts.filter(Boolean).join("\n");
  };

  const handleTranslate = async () => {
    if (!selection) return;
    const { text, segIdx, x, y } = selection;
    const context = buildContext(segIdx);
    window.getSelection()?.removeAllRanges();
    setSelection(null);
    // 结果浮卡贴近选区显示，非模态，不遮字幕、不打断后续选择
    setResultPos({ x, y });
    const seq = ++reqSeq.current;
    setAnalyzing(true);
    setAnalysis(null);
    setAnalyzeError("");
    try {
      const r = await analyzeSelection(text, context);
      if (seq !== reqSeq.current) return;
      setAnalysis(r);
    } catch (e) {
      if (seq !== reqSeq.current) return;
      setAnalyzeError(friendlyError((e as Error).message));
    } finally {
      if (seq === reqSeq.current) setAnalyzing(false);
    }
  };

  const closeAnalyze = () => {
    reqSeq.current++;
    setAnalyzing(false);
    setAnalysis(null);
    setAnalyzeError("");
    setResultPos(null);
  };

  return (
    <div className="flex h-full flex-col">
      {/* 多轨开关（带来源徽章；已选轨可拖动排序，顺序即展示顺序） */}
      <div className="mb-2 flex flex-wrap gap-1.5 border-b pb-2">
        {orderedChips.map((t) => {
          const badge = sourceBadge(t.source);
          const active = selectedKinds.includes(t.kind);
          return (
            <button
              key={t.kind}
              draggable={active}
              onDragStart={() => setDragKind(t.kind)}
              onDragEnd={() => setDragKind(null)}
              onDragOver={(e) => {
                if (active) e.preventDefault();
              }}
              onDrop={(e) => {
                if (active) {
                  e.preventDefault();
                  handleDrop(t.kind);
                }
              }}
              onClick={() => onToggleKind(t.kind)}
              title={active ? "拖动可调整字幕展示顺序" : undefined}
              className={cn(
                "flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs transition-colors",
                active
                  ? "cursor-grab border-primary bg-primary text-primary-foreground active:cursor-grabbing"
                  : "text-muted-foreground hover:bg-accent"
              )}
            >
              {active && <GripVertical className="h-3 w-3 opacity-60" />}
              {TRACK_KIND_LABELS[t.kind] ?? t.kind}
              <span
                className={cn(
                  "rounded px-1 text-[10px]",
                  active
                    ? "bg-primary-foreground/20"
                    : badge.llm
                      ? "bg-violet-500/20 text-violet-400"
                      : "bg-muted text-muted-foreground"
                )}
              >
                {badge.label}
              </span>
            </button>
          );
        })}
      </div>

      {/* 列表：当前句高亮处并排显示所选各轨；双击单词查词，划选多词可翻译 */}
      <ul
        ref={listRef}
        onMouseUp={handleMouseUp}
        className="flex-1 select-text space-y-1 overflow-y-auto pr-1"
      >
        {segments.map((seg) => {
          const isCurrent = seg.index === currentIndex;
          // 非当前行显示第一条所选轨的文本（无则任一轨）
          const selectedTexts = selectedKinds
            .map((k) => seg.texts[k])
            .filter(Boolean) as string[];
          const primary = selectedTexts[0] ?? Object.values(seg.texts)[0] ?? "";
          return (
            <li
              key={seg.index}
              data-idx={seg.index}
              className={cn(
                "cursor-pointer rounded-md px-3 py-2 text-sm transition-colors",
                isCurrent ? "bg-primary/15 ring-1 ring-primary" : "hover:bg-accent"
              )}
              title="双击播放本句"
              onDoubleClick={() => onSeek(seg.start)}
            >
              <span className="mr-2 text-xs opacity-60">{fmtTime(seg.start)}</span>
              {isCurrent ? (
                <span className="space-y-1">
                  {selectedKinds.map((kind) => {
                    const text = seg.texts[kind];
                    if (!text) return null;
                    const track = tracks.find((t) => t.kind === kind);
                    const badge = sourceBadge(track?.source ?? "");
                    return (
                      <span key={kind} className="flex items-start gap-1.5">
                        <span
                          className={cn(
                            "mt-0.5 shrink-0 rounded px-1 text-[10px]",
                            badge.llm
                              ? "bg-violet-500/20 text-violet-400"
                              : "bg-muted text-muted-foreground"
                          )}
                        >
                          {TRACK_KIND_LABELS[kind] ?? kind}·{badge.label}
                        </span>
                        <ClickableWord text={text} segmentId={seg.id} className="flex-1" />
                      </span>
                    );
                  })}
                </span>
              ) : (
                <ClickableWord text={primary} segmentId={seg.id} />
              )}
            </li>
          );
        })}
      </ul>

      {/* 划选后浮出的「翻译」键（贴近选区右下角） */}
      {selection &&
        createPortal(
          <button
            type="button"
            className="fixed z-50 flex items-center gap-1 rounded-md bg-primary px-2.5 py-1.5 text-xs font-medium text-primary-foreground shadow-lg hover:bg-primary/90"
            style={{ left: selection.x, top: selection.y + 6 }}
            onClick={handleTranslate}
          >
            <Languages className="h-3.5 w-3.5" /> 翻译
          </button>,
          document.body
        )}

      {/* 划句翻译结果：非模态浮卡（贴近选区，不遮字幕、不打断后续选择） */}
      {resultPos &&
        createPortal(
          <div
            className="fixed z-50 max-h-[60vh] w-96 max-w-[90vw] overflow-y-auto rounded-lg border bg-card p-4 shadow-lg"
            style={{
              left: Math.min(resultPos.x, window.innerWidth - 400),
              top: Math.min(resultPos.y + 6, window.innerHeight - 300),
            }}
          >
            <div className="mb-2 flex items-center justify-between">
              <h3 className="text-sm font-semibold">划句翻译</h3>
              <button
                type="button"
                className="rounded p-1 text-muted-foreground hover:bg-accent"
                onClick={closeAnalyze}
                aria-label="关闭"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            {analyzing && (
              <p className="flex items-center gap-2 text-sm text-muted-foreground">
                <Loader2 className="h-4 w-4 animate-spin" /> 解析中…
              </p>
            )}
            {analyzeError && <p className="text-sm text-red-400">{analyzeError}</p>}
            {analysis && (
              <div className="space-y-3 text-sm">
                <div>
                  <p className="font-semibold text-primary">翻译</p>
                  <p className="mt-1">{analysis.translation}</p>
                </div>
                {analysis.pattern && (
                  <div>
                    <p className="font-semibold text-primary">句型</p>
                    <p className="mt-1">{analysis.pattern}</p>
                  </div>
                )}
                {analysis.structure.length > 0 && (
                  <div>
                    <p className="font-semibold text-primary">结构</p>
                    <ul className="mt-1 list-disc space-y-0.5 pl-5">
                      {analysis.structure.map((s, i) => (
                        <li key={i}>{s}</li>
                      ))}
                    </ul>
                  </div>
                )}
                {analysis.difficulties.length > 0 && (
                  <div>
                    <p className="font-semibold text-primary">难点</p>
                    <ul className="mt-1 list-disc space-y-0.5 pl-5">
                      {analysis.difficulties.map((s, i) => (
                        <li key={i}>{s}</li>
                      ))}
                    </ul>
                  </div>
                )}
                {analysis.highlights.length > 0 && (
                  <div>
                    <p className="font-semibold text-primary">亮点</p>
                    <ul className="mt-1 list-disc space-y-0.5 pl-5">
                      {analysis.highlights.map((s, i) => (
                        <li key={i}>{s}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            )}
          </div>,
          document.body
        )}
    </div>
  );
});
