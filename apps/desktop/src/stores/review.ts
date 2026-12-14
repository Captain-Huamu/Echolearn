/** 复习页展示偏好：默认窗格总览，模式与分类跨会话记忆。 */

import { create } from "zustand";
import { persist } from "zustand/middleware";

export type ReviewViewMode = "sequence" | "grid";
export type ReviewFilter = "all" | "segment" | "word";
export type ReviewErrorFilter = "all" | "spelling" | "missing";

interface ReviewSettingsState {
  viewMode: ReviewViewMode;
  filter: ReviewFilter;
  errorFilter: ReviewErrorFilter;
  setViewMode: (viewMode: ReviewViewMode) => void;
  setFilter: (filter: ReviewFilter) => void;
  setErrorFilter: (filter: ReviewErrorFilter) => void;
}

export const useReviewSettings = create<ReviewSettingsState>()(
  persist(
    (set) => ({
      viewMode: "grid",
      filter: "all",
      errorFilter: "all",
      setViewMode: (viewMode) => set({ viewMode }),
      setFilter: (filter) => set({ filter }),
      setErrorFilter: (errorFilter) => set({ errorFilter }),
    }),
    { name: "echolearn-review-settings" }
  )
);
