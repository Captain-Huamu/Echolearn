/** 路由配置：左侧导航对应的模块页面 + 素材库详情页。 */

import { createHashRouter, Navigate } from "react-router-dom";
import { LibraryPage } from "@/features/library/LibraryPage";
import { VideoDetailPage } from "@/features/library/VideoDetailPage";
import { DictationPage } from "@/features/dictation/DictationPage";
import { PlayerPage } from "@/features/player/PlayerPage";
import { ReviewPage } from "@/features/review/ReviewPage";
import { SettingsPage } from "@/features/settings/SettingsPage";
import { StatsPage } from "@/features/stats/StatsPage";
import { VocabularyPage } from "@/features/vocabulary/VocabularyPage";
import { BackgroundPlayPage } from "@/features/background/BackgroundPlayPage";
import { MiniPlayerPage } from "@/features/background/MiniPlayerPage";
import { SubtitleWindow } from "@/features/background/SubtitleWindow";
import { AppLayout } from "./layout/AppLayout";

// 使用 HashRouter：Electron 生产模式以 file:// 加载时 BrowserRouter 无法工作
export const router = createHashRouter([
  {
    path: "/",
    element: <AppLayout />,
    children: [
      { index: true, element: <Navigate to="/library" replace /> },
      { path: "library", element: <LibraryPage /> },
      { path: "library/:id", element: <VideoDetailPage /> },
      { path: "player/:id", element: <PlayerPage /> },
      { path: "dictation", element: <Navigate to="/library" replace /> },
      { path: "dictation/:videoId", element: <DictationPage /> },
      { path: "review", element: <ReviewPage /> },
      { path: "vocabulary", element: <VocabularyPage /> },
      { path: "stats", element: <StatsPage /> },
      { path: "settings", element: <SettingsPage /> },
      { path: "background", element: <BackgroundPlayPage /> },
    ],
  },
  {
    path: "/mini-player",
    element: <MiniPlayerPage />,
  },
  {
    path: "/subtitle",
    element: <SubtitleWindow />,
  },
]);
