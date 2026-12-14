/** 视频详情页「字幕摘取」面板：按顺序的可选步骤，每步独立按钮/任务/状态标签。 */

import { CheckCircle2, Loader2, ScanText, Sparkles, Wand2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useTasksStore } from "@/stores/tasks";
import type { TrackFlags } from "@/types/video";
import { cn } from "@/lib/utils";

interface Step {
  key: string;
  title: string;
  desc: string;
  icon: typeof ScanText;
  done: boolean;
  running: boolean;
  onRun: () => void;
}

interface SubtitleExtractionPanelProps {
  flags: TrackFlags;
  videoId: number;
  onOcr: () => void;
  onTranscribe: () => void;
  onTranslate: () => void;
  busy: { ocr: boolean; asr: boolean; translate: boolean };
}

export function SubtitleExtractionPanel({
  flags,
  videoId,
  onOcr,
  onTranscribe,
  onTranslate,
  busy,
}: SubtitleExtractionPanelProps) {
  const tasks = useTasksStore((s) => s.tasks);

  /** 本视频某关键词任务是否在进行中。 */
  const isRunning = (keyword: string) =>
    tasks.some(
      (t) =>
        (t.status === "running" || t.status === "pending") &&
        t.metadata?.video_id === videoId &&
        t.title.includes(keyword)
    );

  const steps: Step[] = [
    {
      key: "ocr",
      title: "OCR 识别烧录字幕",
      desc: "本地 CPU 识别画面中的烧录字幕，慢但免费（约 1~2 秒/帧，可随时停止/继续）",
      icon: ScanText,
      done: flags.ocr,
      running: isRunning("OCR") || busy.ocr,
      onRun: onOcr,
    },
    {
      key: "asr",
      title: "Whisper AI 听写（英文）",
      desc: "本地 faster-whisper 转写英文音频，首次需下载模型，默认 CPU + small，无需联网/key",
      icon: Sparkles,
      done: flags.asr,
      running: isRunning("转写") || busy.asr,
      onRun: onTranscribe,
    },
    {
      key: "translate",
      title: "AI 翻译/校对字幕",
      desc: "需要大模型 api_key（设置页配置）。参考中文字幕校对英文并给出修正说明",
      icon: Wand2,
      done: flags.ai_translate,
      running: isRunning("翻译") || busy.translate,
      onRun: onTranslate,
    },
  ];

  return (
    <div className="space-y-2 rounded-lg border-2 border-primary/30 bg-primary/5 p-3">
      <h3 className="text-sm font-semibold">字幕摘取（按需要逐个执行，每步完成自动对齐）</h3>
      {steps.map(({ key, title, desc, icon: Icon, done, running, onRun }) => (
        <div key={key} className="flex items-start gap-2 rounded-md bg-card p-2">
          <Icon className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" />
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <span className="text-sm font-medium">{title}</span>
              {running ? (
                <span className="flex items-center gap-1 text-xs text-blue-500">
                  <Loader2 className="h-3 w-3 animate-spin" /> 进行中
                </span>
              ) : done ? (
                <span className="flex items-center gap-1 text-xs text-green-500">
                  <CheckCircle2 className="h-3 w-3" /> 已完成
                </span>
              ) : (
                <span className="text-xs text-muted-foreground">未执行</span>
              )}
            </div>
            <p className="mt-0.5 text-xs text-muted-foreground">{desc}</p>
          </div>
          <Button
            size="sm"
            variant={done ? "outline" : "default"}
            disabled={running}
            onClick={onRun}
            className={cn("shrink-0")}
          >
            {running ? "执行中…" : done ? "重新执行" : "开始"}
          </Button>
        </div>
      ))}
    </div>
  );
}
