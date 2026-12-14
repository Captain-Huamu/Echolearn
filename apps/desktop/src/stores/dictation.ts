/** 听写练习设置（持久化）与断点续练进度（按视频存 localStorage）。 */

import { create } from "zustand";
import { persist } from "zustand/middleware";

interface DictationSettingsState {
  /** 自动循环播放次数（进入新句自动播 N 次） */
  autoReplayTimes: number;
  /** 句间停顿（秒，提交后自动跳下一句前的等待） */
  pauseSeconds: number;
  /** 播放速度 */
  playbackRate: number;
  /** 上次练习配置（参考轨/范围/难度），断点续练与下次默认 */
  lastConfig: { referenceTrack: string; scope: string; difficulty: string };
  /** 听写界面的字幕行显示开关（默认全隐藏，用户自选） */
  subtitleVisible: Record<string, boolean>;
  /** 视频区尺寸档位：small/medium/large */
  videoSize: "small" | "medium" | "large";
  /** 提示行是否显示（关掉后听写零提示；Ctrl+H 或点击可临时唤出） */
  hintVisible: boolean;
  /** 长句分段循环：段尾播完后的停顿毫秒数 */
  chunkPauseMs: number;
  /** 长句分行显示：完整文本 / 首字母提示 */
  chunkDisplayMode: "full" | "first-letter";
  set: (patch: Partial<Omit<DictationSettingsState, "set">>) => void;
  toggleSubtitleRow: (kind: string) => void;
}

export const useDictationSettings = create<DictationSettingsState>()(
  persist(
    (set) => ({
      autoReplayTimes: 1,
      pauseSeconds: 1.5,
      playbackRate: 1,
      lastConfig: { referenceTrack: "", scope: "all", difficulty: "full" },
      // 默认全部隐藏（听写要自己听），中英行都由用户自选开启
      subtitleVisible: {
        zh_original: false,
        en_original: false,
        en_asr: false,
        en_ai_translate: false,
      },
      videoSize: "medium",
      hintVisible: true,
      chunkPauseMs: 800,
      chunkDisplayMode: "full",
      set: (patch) => set(patch),
      toggleSubtitleRow: (kind) =>
        set((s) => ({
          subtitleVisible: {
            ...s.subtitleVisible,
            [kind]: !s.subtitleVisible[kind],
          },
        })),
    }),
    { name: "echolearn-dictation-settings" }
  )
);

// ---------- 断点续练（普通 localStorage，非 Zustand） ----------

export interface SavedAnswer {
  input: string;
  result: import("@/lib/api/dictation").SubmitResponse;
}

export interface DictationProgress {
  /** 练习配置快照 */
  config: {
    referenceTrack: string;
    scope: string;
    difficulty: string;
  };
  /** 队列中当前位置（第几句，0 起） */
  queueIndex: number;
  /** 已提交答案：segment_id → 输入与完整结果（diff/得分），随断点恢复 */
  answers?: Record<number, SavedAnswer>;
  updatedAt: number;
}

const keyOf = (videoId: number) => `echolearn-dictation-progress-${videoId}`;

export function saveProgress(videoId: number, progress: DictationProgress): void {
  localStorage.setItem(keyOf(videoId), JSON.stringify(progress));
}

export function loadProgress(videoId: number): DictationProgress | null {
  try {
    const raw = localStorage.getItem(keyOf(videoId));
    return raw ? (JSON.parse(raw) as DictationProgress) : null;
  } catch {
    return null;
  }
}

export function clearProgress(videoId: number): void {
  localStorage.removeItem(keyOf(videoId));
}
