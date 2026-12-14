/** 播放器偏好：选中的字幕轨（持久化）与播放速度。 */

import { create } from "zustand";
import { persist } from "zustand/middleware";

interface PlayerSettingsState {
  /** 字幕列表中要显示的轨 kind（全局偏好；实际显示与视频已有轨取交集） */
  selectedKinds: string[];
  playbackRate: number;
  toggleKind: (kind: string) => void;
  setPlaybackRate: (rate: number) => void;
  /** 覆盖选中轨及其展示顺序（拖动排序用）。 */
  setSelectedKinds: (kinds: string[]) => void;
}

export const usePlayerSettings = create<PlayerSettingsState>()(
  persist(
    (set) => ({
      // 默认显示中文原字幕 + 英文原字幕/听写
      selectedKinds: ["zh_original", "en_original", "en_asr"],
      playbackRate: 1,
      toggleKind: (kind) =>
        set((s) => ({
          selectedKinds: s.selectedKinds.includes(kind)
            ? s.selectedKinds.filter((k) => k !== kind)
            : [...s.selectedKinds, kind],
        })),
      setPlaybackRate: (rate) => set({ playbackRate: rate }),
      setSelectedKinds: (kinds) => set({ selectedKinds: kinds }),
    }),
    { name: "echolearn-player-settings" }
  )
);
