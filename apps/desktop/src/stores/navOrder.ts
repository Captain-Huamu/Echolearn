/** 左侧导航自定义排序：素材库固定第一、设置固定最后，中间项可拖动排序。 */

import { create } from "zustand";
import { persist } from "zustand/middleware";

/** 可排序的中间导航项 key（按默认顺序）。 */
export const MIDDLE_KEYS = ["dictation", "review", "vocabulary", "stats", "background"];

interface NavOrderState {
  /** 中间项 key 的顺序。 */
  order: string[];
  setOrder: (order: string[]) => void;
}

export const useNavOrder = create<NavOrderState>()(
  persist(
    (set) => ({
      order: [...MIDDLE_KEYS],
      setOrder: (order) => set({ order }),
    }),
    { name: "echolearn-nav-order" }
  )
);
