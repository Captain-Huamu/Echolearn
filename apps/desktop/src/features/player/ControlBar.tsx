/** 播放器自定义控制条：播放/暂停、进度、倍速、A-B 循环、单句循环、遮挡模式。 */

import { Pause, Play, Repeat1 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { usePlayerSettings } from "@/stores/playerSettings";
import { fmtTime } from "./SubtitleList";

/** 倍速档位（S 键循环） */
export const RATE_STEPS = [0.5, 0.75, 1, 1.25, 1.5, 2];

interface ControlBarProps {
  playing: boolean;
  currentTime: number;
  duration: number;
  abA: number | null;
  abB: number | null;
  sentenceLoop: boolean;
  onTogglePlay: () => void;
  onSeekRatio: (ratio: number) => void;
  onSetA: () => void;
  onSetB: () => void;
  onClearAB: () => void;
  onToggleSentenceLoop: () => void;
}

export function ControlBar(props: ControlBarProps) {
  const { playbackRate, setPlaybackRate } = usePlayerSettings();
  const ratio = props.duration > 0 ? props.currentTime / props.duration : 0;

  return (
    <div className="space-y-2">
      {/* 进度条 */}
      <input
        type="range"
        min={0}
        max={1000}
        value={Math.round(ratio * 1000)}
        onChange={(e) => props.onSeekRatio(Number(e.target.value) / 1000)}
        className="w-full accent-primary"
        aria-label="播放进度"
      />
      <div className="flex items-center gap-2 text-sm">
        <Button variant="ghost" size="icon" onClick={props.onTogglePlay} title="播放/暂停（空格）">
          {props.playing ? <Pause className="h-4 w-4" /> : <Play className="h-4 w-4" />}
        </Button>
        <span className="text-xs text-muted-foreground">
          {fmtTime(props.currentTime)} / {fmtTime(props.duration)}
        </span>

        <div className="flex-1" />

        {/* 倍速 */}
        <select
          className="h-8 rounded-md border border-input bg-background px-2 text-xs"
          value={playbackRate}
          onChange={(e) => setPlaybackRate(Number(e.target.value))}
          title="倍速（S 键循环）"
        >
          {RATE_STEPS.map((r) => (
            <option key={r} value={r}>
              {r}x
            </option>
          ))}
        </select>

        {/* A-B 循环 */}
        <Button variant={props.abA !== null ? "secondary" : "outline"} size="sm" onClick={props.onSetA} title="设置 A 点">
          A{props.abA !== null ? ` ${fmtTime(props.abA)}` : ""}
        </Button>
        <Button variant={props.abB !== null ? "secondary" : "outline"} size="sm" onClick={props.onSetB} title="设置 B 点">
          B{props.abB !== null ? ` ${fmtTime(props.abB)}` : ""}
        </Button>
        {(props.abA !== null || props.abB !== null) && (
          <Button variant="ghost" size="sm" onClick={props.onClearAB}>
            清除
          </Button>
        )}

        {/* 单句循环 */}
        <Button
          variant={props.sentenceLoop ? "secondary" : "outline"}
          size="icon"
          onClick={props.onToggleSentenceLoop}
          title="单句循环"
        >
          <Repeat1 className="h-4 w-4" />
        </Button>
      </div>
    </div>
  );
}
