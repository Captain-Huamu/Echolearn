/** preload 暴露的 window.echolearn 类型声明。 */

export interface EchoLearnBridge {
  apiBase: string;
  /** 会话令牌：每次 Electron 启动随机生成，随请求头 Authorization: Bearer 携带。 */
  apiToken: string;
  platform: string;
  versions: {
    electron: string;
    chrome: string;
    node: string;
  };
  /** 打开系统对话框选择视频文件，返回绝对路径（取消返回 null）。 */
  selectVideoFile: () => Promise<string | null>;
  /** 拖拽文件时取真实路径（Electron 32+）。 */
  getPathForFile: (file: File) => string;
  /** 无边框窗口控制（纯浏览器开发模式下不存在）。 */
  windowControls?: {
    minimize: () => Promise<void>;
    toggleMaximize: () => Promise<boolean>;
    isMaximized: () => Promise<boolean>;
    close: () => Promise<void>;
    setAlwaysOnTop: (flag: boolean) => Promise<boolean>;
    /** 订阅最大化状态变化，返回取消订阅函数。 */
    onMaximizedChange: (callback: (maximized: boolean) => void) => () => void;
  };
  /** 背景播放迷你置顶窗（纯浏览器开发模式下不存在）。albumIds 为选定专辑 id（空=全部）。 */
  openMiniPlayer?: (albumIds?: number[]) => Promise<void>;
  closeMiniPlayer?: () => Promise<void>;
  /** 迷你窗最小化。 */
  minimizeMiniPlayer?: () => Promise<void>;
  /** 迷你窗读取本次背景播放选定的专辑 id（空=全部）。 */
  getMiniPlayerAlbums?: () => Promise<number[]>;
  /** 桌面字幕窗（透明置顶，像 QQ 音乐桌面歌词）。 */
  openSubtitleWindow?: () => Promise<void>;
  closeSubtitleWindow?: () => Promise<void>;
  /** 迷你窗推送当前字幕。 */
  updateSubtitle?: (
    en: string,
    zh: string,
    meta?: { video_id?: number | null; can_generate_zh?: boolean; translating?: boolean }
  ) => void;
  /** 字幕窗订阅字幕更新，返回取消订阅函数。 */
  onSubtitleUpdate?: (
    callback: (payload: {
      en: string;
      zh: string;
      video_id?: number | null;
      can_generate_zh?: boolean;
      translating?: boolean;
    }) => void
  ) => () => void;
  /** 桌面字幕窗发送播放控制（toggle/next/prev/+10/-10）。 */
  subtitleControl?: (command: string) => void;
  /** 字幕窗拖拽记忆：上报 Ctrl 是否按住。 */
  setSubtitleCtrl?: (held: boolean) => void;
  /** 迷你窗订阅播放控制，返回取消订阅函数。 */
  onSubtitleControl?: (callback: (command: string) => void) => () => void;
}

declare global {
  interface Window {
    echolearn?: EchoLearnBridge;
  }
}

export {};
