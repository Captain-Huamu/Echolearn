/**
 * Electron preload 脚本：以 contextBridge 暴露最小 API 给渲染进程。
 * 渲染进程不直接获得 Node 能力，只能通过 window.echolearn 访问。
 */

const { contextBridge, ipcRenderer, webUtils } = require("electron");

/** 从主进程传入的参数解析 API 端口（默认 8765）。 */
function resolveApiPort() {
  const arg = process.argv.find((a) => a.startsWith("--echolearn-api-port="));
  return arg ? arg.split("=")[1] : "8765";
}

/** 从主进程传入的参数解析会话令牌（每次启动随机，鉴权用）。 */
function resolveApiToken() {
  const arg = process.argv.find((a) => a.startsWith("--echolearn-api-token="));
  return arg ? arg.split("=")[1] : "";
}

contextBridge.exposeInMainWorld("echolearn", {
  // 后端 API 基础地址（端口由主进程经 additionalArguments 传入）
  apiBase: `http://127.0.0.1:${resolveApiPort()}`,
  // 会话令牌：渲染进程发起 HTTP/WebSocket 请求时携带（Authorization: Bearer）
  apiToken: resolveApiToken(),
  platform: process.platform,
  versions: {
    electron: process.versions.electron,
    chrome: process.versions.chrome,
    node: process.versions.node,
  },
  /** 打开系统对话框选择视频文件，返回绝对路径（取消返回 null）。 */
  selectVideoFile: () => ipcRenderer.invoke("select-video-file"),
  /** 拖拽文件时取真实路径（Electron 32+ 的 File 对象不再带 path）。 */
  getPathForFile: (file) => webUtils.getPathForFile(file),
  /** 无边框窗口控制（置顶/最小化/最大化/关闭）。 */
  windowControls: {
    minimize: () => ipcRenderer.invoke("window-minimize"),
    toggleMaximize: () => ipcRenderer.invoke("window-maximize-toggle"),
    isMaximized: () => ipcRenderer.invoke("window-is-maximized"),
    close: () => ipcRenderer.invoke("window-close"),
    setAlwaysOnTop: (flag) => ipcRenderer.invoke("set-always-on-top", flag),
    onMaximizedChange: (callback) => {
      const listener = (_event, value) => callback(value);
      ipcRenderer.on("window-maximized-change", listener);
      return () => ipcRenderer.removeListener("window-maximized-change", listener);
    },
  },
  /** 背景播放迷你置顶窗（B 项目）。albumIds 为选定的专辑 id（空数组=全部）。 */
  openMiniPlayer: (albumIds) => ipcRenderer.invoke("open-mini-player", albumIds),
  closeMiniPlayer: () => ipcRenderer.invoke("close-mini-player"),
  /** 迷你窗最小化。 */
  minimizeMiniPlayer: () => ipcRenderer.invoke("minimize-mini-player"),
  /** 迷你窗读取本次背景播放选定的专辑 id（空数组=全部）。 */
  getMiniPlayerAlbums: () => ipcRenderer.invoke("get-mini-player-albums"),
  /** 桌面字幕窗（透明置顶，像 QQ 音乐桌面歌词）。 */
  openSubtitleWindow: () => ipcRenderer.invoke("open-subtitle-window"),
  closeSubtitleWindow: () => ipcRenderer.invoke("close-subtitle-window"),
  /** 迷你窗推送当前字幕（en/zh + 生成中文相关元信息）。 */
  updateSubtitle: (en, zh, meta) => ipcRenderer.send("update-subtitle", { en, zh, ...(meta || {}) }),
  /** 字幕窗订阅字幕更新（返回取消订阅函数）。 */
  onSubtitleUpdate: (callback) => {
    const listener = (_event, payload) => callback(payload);
    ipcRenderer.on("subtitle-update", listener);
    return () => ipcRenderer.removeListener("subtitle-update", listener);
  },
  /** 桌面字幕窗发送播放控制（上一部/下一部/±10秒/暂停）。 */
  subtitleControl: (command) => ipcRenderer.send("subtitle-control", command),
  /** 字幕窗拖拽记忆：上报 Ctrl 是否按住（Ctrl+拖动=记忆位置）。 */
  setSubtitleCtrl: (held) => ipcRenderer.send("set-subtitle-ctrl", held),
  /** 迷你窗订阅播放控制，返回取消订阅函数。 */
  onSubtitleControl: (callback) => {
    const listener = (_event, command) => callback(command);
    ipcRenderer.on("subtitle-control", listener);
    return () => ipcRenderer.removeListener("subtitle-control", listener);
  },
});
