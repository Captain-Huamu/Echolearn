/** 一轮听写结束后的总结页：平均分、正确率、重要错词、总用时。 */

import { RotateCcw } from "lucide-react";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { fmtTime } from "@/features/player/SubtitleList";
import {
  fetchSummaryErrors,
  type DiffEntry,
  type SummaryErrorWord,
} from "@/lib/api/dictation";

export interface AttemptRecord {
  segmentIndex: number;
  score: number;
  diff: DiffEntry[];
  durationMs: number;
}

interface SummaryViewProps {
  attempts: AttemptRecord[];
  /** 跳过句数（不计分不记错题） */
  skipCount?: number;
  onRestart: () => void;
}

export function SummaryView({ attempts, skipCount = 0, onRestart }: SummaryViewProps) {
  const total = attempts.length;
  const avg = total ? attempts.reduce((s, a) => s + a.score, 0) / total : 0;
  const good = attempts.filter((a) => a.score >= 90).length;
  const totalMs = attempts.reduce((s, a) => s + a.durationMs, 0);
  const [topErrors, setTopErrors] = useState<SummaryErrorWord[]>([]);
  const [errorsLoading, setErrorsLoading] = useState(true);

  useEffect(() => {
    let active = true;
    setErrorsLoading(true);
    fetchSummaryErrors(attempts.map((a) => a.diff))
      .then((res) => {
        if (active) setTopErrors(res.errors);
      })
      .catch(() => {
        if (active) setTopErrors([]);
      })
      .finally(() => {
        if (active) setErrorsLoading(false);
      });
    return () => {
      active = false;
    };
  }, [attempts]);

  return (
    <div className="mx-auto max-w-lg space-y-6 rounded-lg border p-6">
      <h3 className="text-center text-xl font-bold">本轮练习总结</h3>
      <div className="grid grid-cols-2 gap-4 text-center">
        <div className="rounded-md bg-muted p-4">
          <p className="text-3xl font-bold">{avg.toFixed(1)}</p>
          <p className="text-xs text-muted-foreground">平均分</p>
        </div>
        <div className="rounded-md bg-muted p-4">
          <p className="text-3xl font-bold">{total ? Math.round((good / total) * 100) : 0}%</p>
          <p className="text-xs text-muted-foreground">正确率（≥90 分占比，{good}/{total}）</p>
        </div>
        <div className="rounded-md bg-muted p-4">
          <p className="text-3xl font-bold">{total}</p>
          <p className="text-xs text-muted-foreground">完成句数{skipCount > 0 ? `（另跳过 ${skipCount} 句）` : ""}</p>
        </div>
        <div className="rounded-md bg-muted p-4">
          <p className="text-3xl font-bold">{fmtTime(totalMs / 1000)}</p>
          <p className="text-xs text-muted-foreground">总用时</p>
        </div>
      </div>

      {(errorsLoading || topErrors.length > 0) && (
        <div>
          <h4 className="mb-2 text-sm font-semibold">本轮重点错词</h4>
          {errorsLoading ? (
            <p className="text-xs text-muted-foreground">正在汇总…</p>
          ) : (
            <ul className="space-y-2">
              {topErrors.map((item) => (
                <li key={item.word} className="flex items-center justify-between gap-3 text-sm">
                  <span className="flex flex-wrap items-center gap-1.5">
                    <span className="font-mono">{item.word}</span>
                    {item.kinds.includes("missing") && (
                      <span className="rounded bg-amber-500/15 px-1.5 py-0.5 text-xs text-amber-600">漏听</span>
                    )}
                    {item.kinds.some((kind) => kind === "wrong" || kind === "spelling") && (
                      <span className="rounded bg-red-500/15 px-1.5 py-0.5 text-xs text-red-500">听错</span>
                    )}
                    {item.tense && (
                      <span className="rounded bg-blue-500/15 px-1.5 py-0.5 text-xs text-blue-500">时态</span>
                    )}
                  </span>
                  <span className="shrink-0 text-muted-foreground">错 {item.count} 次</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <Button className="w-full" onClick={onRestart}>
        <RotateCcw className="h-4 w-4" />
        再练一轮
      </Button>
    </div>
  );
}
