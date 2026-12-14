/**
 * Electron 主进程（CommonJS，避免额外构建步骤）。
 *
 * 绿色便携版设计（无安装包）：
 * 1. 后端：用项目内便携 Python（tools/python）跑源码 uvicorn
 *    —— 改 Python 代码后重启即生效，无需重新打包；
 * 2. 前端：apps/desktop/dist/index.html 存在则加载构建产物（日常使用），
 *    否则回退到 Vite dev server（开发模式，需先起 vite）；
 * 3. 启动后轮询 /health 直到后端就绪再创建窗口；退出时杀掉后端子进程；
 * 4. 数据目录始终是项目内 data/（见后端 app/core/paths.py）。
 */

const { app, BrowserWindow, dialog, ipcMain } = require("electron");
const { spawn } = require("node:child_process");
const crypto = require("node:crypto");
const fs = require("node:fs");
const http = require("node:http");
const path = require("node:path");

// 后端地址（host 固定回环，端口从 data/config.json 或环境变量读取）
const BACKEND_HOST = "127.0.0.1";
const BACKEND_PORT = resolveBackendPort();
const HEALTH_URL = `http://${BACKEND_HOST}:${BACKEND_PORT}/health`;
// 传给 preload 的端口参数（renderer 进程经 process.argv 读取，避免前后端端口不一致）
const API_PORT_ARG = `--echolearn-api-port=${BACKEND_PORT}`;
// 会话令牌：每次启动随机生成，后端据此鉴权，renderer 经 preload 读取后随请求携带
const API_TOKEN = crypto.randomBytes(32).toString("hex");
const API_TOKEN_ARG = `--echolearn-api-token=${API_TOKEN}`;

/** 解析后端端口：data/config.json 的 port > 环境变量 ECHOLEARN_PORT > 默认 8765。 */
function resolveBackendPort() {
  try {
    const cfgPath = path.join(__dirname, "..", "..", "..", "data", "config.json");
    if (fs.existsSync(cfgPath)) {
      const cfg = JSON.parse(fs.readFileSync(cfgPath, "utf-8"));
      const p = Number(cfg.port);
      if (Number.isInteger(p) && p > 0 && p < 65536) return p;
    }
  } catch (err) {
    console.warn("[electron] 读取 config.json 端口失败：", err.message);
  }
  const env = Number(process.env.ECHOLEARN_PORT);
  if (Number.isInteger(env) && env > 0 && env < 65536) return env;
  return 8765;
}

const DIST_INDEX = path.join(__dirname, "..", "dist", "index.html");
const DEV_SERVER_URL = process.env.VITE_DEV_SERVER_URL || "http://127.0.0.1:5173";

/** @type {import("node:child_process").ChildProcess | null} */
let backendProcess = null;
/** @type {BrowserWindow | null} */
let mainWindow = null;
/** @type {BrowserWindow | null} */
let miniWindow = null;
/** @type {BrowserWindow | null} 桌面字幕窗（透明置顶，像 QQ 音乐桌面歌词） */
let subtitleWindow = null;
/** @type {number[]} 本次背景播放选定的专辑 id（空数组=全部视频） */
let miniPlayerAlbumIds = [];
/** @type {boolean} 字幕窗拖拽记忆：CTRL 是否按住（Ctrl+拖动=记忆位置） */
let subtitleCtrlHeld = false;

const DATA_DIR = path.join(__dirname, "..", "..", "..", "data");
const SUBTITLE_POS_FILE = path.join(DATA_DIR, "subtitle_position.json");

/** 读取上次记忆的字幕窗位置（无则 null）。 */
function loadSubtitlePosition() {
  try {
    const data = JSON.parse(fs.readFileSync(SUBTITLE_POS_FILE, "utf-8"));
    if (typeof data.x === "number" && typeof data.y === "number") return { x: data.x, y: data.y };
  } catch {
    /* 无记忆位置 */
  }
  return null;
}

/** 保存字幕窗位置（Ctrl+拖动时调用）。 */
function saveSubtitlePosition(x, y) {
  try {
    fs.mkdirSync(DATA_DIR, { recursive: true });
    fs.writeFileSync(SUBTITLE_POS_FILE, JSON.stringify({ x, y }));
  } catch (err) {
    console.error("[electron] 保存字幕窗位置失败：", err.message);
  }
}

/**
 * 决定 UI 加载方式（便携模式核心逻辑，导出供单测）：
 * - 显式指定 VITE_DEV_SERVER_URL → dev（开发模式，热更新）
 * - dist/index.html 存在 → dist（日常使用，构建产物）
 * - 否则回退 dev server 默认地址（开发者忘记构建时兜底）
 */
function resolveUiMode(env = process.env, distExists = fs.existsSync(DIST_INDEX)) {
  if (env.VITE_DEV_SERVER_URL) return "dev";
  return distExists ? "dist" : "dev";
}

/** 递归查找目录下的 python 解释器（tools\python 可能是版本子目录布局）。 */
function findPythonExe(dir) {
  const exe = process.platform === "win32" ? "python.exe" : "python";
  if (!fs.existsSync(dir)) return null;
  try {
    const entries = fs.readdirSync(dir, { withFileTypes: true });
    // 先检查本层文件（python.exe 通常在顶层，避免递归进巨大的 Lib 目录）
    for (const e of entries) {
      if (e.isFile() && e.name === exe) return path.join(dir, e.name);
    }
    // 再递归子目录
    for (const e of entries) {
      if (e.isDirectory()) {
        const found = findPythonExe(path.join(dir, e.name));
        if (found) return found;
      }
    }
  } catch {
    /* 忽略权限/读取错误 */
  }
  return null;
}

/** 解析后端 Python 解释器路径：优先项目内便携 Python（tools\python），其次旧 venv。 */
function getPythonExe() {
  const projectRoot = path.join(__dirname, "..", "..", "..");
  const portable = findPythonExe(path.join(projectRoot, "tools", "python"));
  if (portable) return portable;
  const serverRoot = path.join(__dirname, "..", "..", "server");
  return process.platform === "win32"
    ? path.join(serverRoot, ".venv", "Scripts", "python.exe")
    : path.join(serverRoot, ".venv", "bin", "python");
}

/** 启动 Python 后端子进程：用便携 Python 跑源码（改代码重启即生效）。 */
function startBackend() {
  const serverRoot = path.join(__dirname, "..", "..", "server");
  const pythonExe = getPythonExe();
  console.log(`[electron] 启动后端: ${pythonExe} (cwd=${serverRoot})`);
  backendProcess = spawn(
    pythonExe,
    // --no-access-log：关掉 uvicorn 的 HTTP 访问日志（/media 封面请求会刷屏），
    // 只保留应用自身日志（LLM 用量、下载/断句等实际操作日志）
    ["-m", "uvicorn", "app.main:app", "--host", BACKEND_HOST, "--port", String(BACKEND_PORT), "--no-access-log"],
    { cwd: serverRoot, env: { ...process.env, PYTHONUTF8: "1", PYTHONIOENCODING: "utf-8", ECHOLEARN_API_TOKEN: API_TOKEN } }
  );
  backendProcess.stdout.on("data", (d) => console.log(`[backend] ${d.toString().trim()}`));
  backendProcess.stderr.on("data", (d) => console.error(`[backend] ${d.toString().trim()}`));
  backendProcess.on("exit", (code) => {
    console.log(`[electron] 后端进程退出，code=${code}`);
    backendProcess = null;
  });
}

/** 轮询等待后端 /health 返回 ok（最长 60 秒）。 */
function waitForBackend(timeoutMs = 60000) {
  const start = Date.now();
  return new Promise((resolve, reject) => {
    const poll = () => {
      const req = http.get(HEALTH_URL, (res) => {
        if (res.statusCode === 200) {
          res.resume();
          resolve();
        } else {
          res.resume();
          retry();
        }
      });
      req.on("error", retry);
      req.setTimeout(2000, () => req.destroy(new Error("health 请求超时")));
    };
    const retry = () => {
      if (Date.now() - start > timeoutMs) {
        reject(new Error("等待后端 /health 超时（60 秒）"));
      } else {
        setTimeout(poll, 500);
      }
    };
    poll();
  });
}

/** 创建主窗口（按 resolveUiMode 决定加载构建产物或 dev server）。 */
function createWindow() {
  const uiMode = resolveUiMode();
  mainWindow = new BrowserWindow({
    width: 1280,
    height: 800,
    minWidth: 960,
    minHeight: 600,
    title: "EchoLearn 英语听写学习器",
    // 无边框：自定义标题栏提供置顶/最小化/最大化/关闭按钮与拖拽区
    frame: false,
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      additionalArguments: [API_PORT_ARG, API_TOKEN_ARG],
      contextIsolation: true,
      nodeIntegration: false,
    },
  });

  if (uiMode === "dist") {
    console.log("[electron] 便携模式：加载构建产物 dist/index.html");
    mainWindow.loadFile(DIST_INDEX);
  } else {
    console.log(`[electron] 开发模式：加载 ${DEV_SERVER_URL}`);
    mainWindow.loadURL(DEV_SERVER_URL);
  }
  mainWindow.on("closed", () => {
    mainWindow = null;
  });
  // 推送最大化状态变化给渲染进程（标题栏最大化/还原图标切换）
  mainWindow.on("maximize", () => {
    if (!mainWindow.isDestroyed()) mainWindow.webContents.send("window-maximized-change", true);
  });
  mainWindow.on("unmaximize", () => {
    if (!mainWindow.isDestroyed()) mainWindow.webContents.send("window-maximized-change", false);
  });
}

/** 创建背景播放迷你置顶窗（B 项目：常驻桌面的英语浸泡小窗）。 */
function createMiniWindow() {
  if (miniWindow && !miniWindow.isDestroyed()) {
    // 已存在（含最小化）：还原并聚焦，避免最小化后「找不到」
    if (miniWindow.isMinimized()) miniWindow.restore();
    miniWindow.focus();
    return;
  }
  miniWindow = new BrowserWindow({
    width: 440,
    height: 300,
    minWidth: 320,
    minHeight: 200,
    frame: false,
    alwaysOnTop: true,
    // 不 skipTaskbar：最小化后保留任务栏入口，用户能点任务栏恢复
    skipTaskbar: false,
    title: "EchoLearn 背景播放",
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      additionalArguments: [API_PORT_ARG, API_TOKEN_ARG],
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  const uiMode = resolveUiMode();
  if (uiMode === "dist") {
    miniWindow.loadFile(DIST_INDEX, { hash: "/mini-player" });
  } else {
    miniWindow.loadURL(`${DEV_SERVER_URL}/#/mini-player`);
  }
  miniWindow.on("closed", () => {
    miniWindow = null;
  });
}

/** 创建桌面字幕窗（透明置顶，像 QQ 音乐桌面歌词，展示在所有窗口前）。 */
function createSubtitleWindow() {
  if (subtitleWindow && !subtitleWindow.isDestroyed()) {
    subtitleWindow.show();
    return;
  }
  const saved = loadSubtitlePosition();
  subtitleWindow = new BrowserWindow({
    width: 640,
    height: 130,
    minWidth: 240,
    minHeight: 48,
    // 记忆位置：上次 Ctrl+拖动保存的位置（有则从那里打开）
    ...(saved ? { x: saved.x, y: saved.y } : {}),
    frame: false,
    transparent: true,
    alwaysOnTop: true,
    skipTaskbar: true,
    resizable: true,
    title: "EchoLearn 桌面字幕",
    webPreferences: {
      preload: path.join(__dirname, "preload.cjs"),
      additionalArguments: [API_PORT_ARG, API_TOKEN_ARG],
      contextIsolation: true,
      nodeIntegration: false,
    },
  });
  const uiMode = resolveUiMode();
  if (uiMode === "dist") {
    subtitleWindow.loadFile(DIST_INDEX, { hash: "/subtitle" });
  } else {
    subtitleWindow.loadURL(`${DEV_SERVER_URL}/#/subtitle`);
  }
  subtitleWindow.on("moved", () => {
    // Ctrl+拖动时记忆位置；普通拖动不记忆
    if (subtitleCtrlHeld && subtitleWindow && !subtitleWindow.isDestroyed()) {
      const [x, y] = subtitleWindow.getPosition();
      saveSubtitlePosition(x, y);
    }
  });
  subtitleWindow.on("closed", () => {
    subtitleWindow = null;
  });
}

/** 杀掉后端子进程。 */
function stopBackend() {
  if (backendProcess && !backendProcess.killed) {
    console.log("[electron] 关闭后端子进程");
    // Windows 上 spawn 的进程树需要 taskkill 才能连带杀掉 uvicorn 子进程
    if (process.platform === "win32") {
      spawn("taskkill", ["/pid", String(backendProcess.pid), "/f", "/t"]);
    } else {
      backendProcess.kill("SIGTERM");
    }
    backendProcess = null;
  }
}

// 应用启动引导（node 单测 require 本文件时跳过）
if (!process.env.ECHOLEARN_SKIP_BOOT) {
  app.whenReady().then(async () => {
    // IPC：本地视频文件选择对话框（素材库「本地导入」用）
    ipcMain.handle("select-video-file", async () => {
      const result = await dialog.showOpenDialog({
        title: "选择视频文件",
        properties: ["openFile"],
        filters: [
          { name: "视频文件", extensions: ["mp4", "mkv", "webm", "flv", "avi", "mov"] },
        ],
      });
      return result.canceled ? null : result.filePaths[0];
    });

    // 无边框窗口控制（标题栏按钮）
    ipcMain.handle("window-minimize", () => {
      mainWindow?.minimize();
    });
    ipcMain.handle("window-maximize-toggle", () => {
      if (!mainWindow) return false;
      if (mainWindow.isMaximized()) mainWindow.unmaximize();
      else mainWindow.maximize();
      return mainWindow.isMaximized();
    });
    ipcMain.handle("window-is-maximized", () => Boolean(mainWindow?.isMaximized()));
    ipcMain.handle("window-close", () => {
      mainWindow?.close();
    });
    ipcMain.handle("set-always-on-top", (_event, flag) => {
      if (!mainWindow) return false;
      mainWindow.setAlwaysOnTop(Boolean(flag));
      return mainWindow.isAlwaysOnTop();
    });

    // 背景播放迷你置顶窗（B 项目）：主窗传入选定专辑 id，迷你窗据此过滤播放列表
    ipcMain.handle("open-mini-player", (_event, albumIds) => {
      miniPlayerAlbumIds = Array.isArray(albumIds) ? albumIds : [];
      createMiniWindow();
    });
    ipcMain.handle("get-mini-player-albums", () => miniPlayerAlbumIds);
    ipcMain.handle("minimize-mini-player", () => {
      if (miniWindow && !miniWindow.isDestroyed()) miniWindow.minimize();
    });
    ipcMain.handle("close-mini-player", () => {
      if (miniWindow && !miniWindow.isDestroyed()) miniWindow.close();
    });

    // 桌面字幕窗（透明置顶，像 QQ 音乐桌面歌词）
    ipcMain.handle("open-subtitle-window", () => {
      createSubtitleWindow();
    });
    ipcMain.handle("close-subtitle-window", () => {
      if (subtitleWindow && !subtitleWindow.isDestroyed()) subtitleWindow.close();
    });
    // 迷你窗推送当前字幕 → 转发给桌面字幕窗
    ipcMain.on("update-subtitle", (_event, payload) => {
      if (subtitleWindow && !subtitleWindow.isDestroyed()) {
        subtitleWindow.webContents.send("subtitle-update", payload);
      }
    });
    // 桌面字幕窗的播放控制（上一部/下一部/±10秒/暂停）→ 转发给迷你窗
    ipcMain.on("subtitle-control", (_event, command) => {
      if (miniWindow && !miniWindow.isDestroyed()) {
        miniWindow.webContents.send("subtitle-control", command);
      }
    });
    // 字幕窗拖拽记忆：Ctrl 按住状态（Ctrl+拖动=记忆位置）
    ipcMain.on("set-subtitle-ctrl", (_event, held) => {
      subtitleCtrlHeld = Boolean(held);
    });

    startBackend();
    try {
      await waitForBackend();
      console.log("[electron] 后端就绪，创建窗口");
    } catch (err) {
      console.error("[electron] 后端未就绪，仍然创建窗口：", err.message);
    }
    createWindow();

    app.on("activate", () => {
      if (BrowserWindow.getAllWindows().length === 0) createWindow();
    });
  });

  app.on("window-all-closed", () => {
    if (process.platform !== "darwin") app.quit();
  });

  app.on("will-quit", stopBackend);
}

// 导出供 node 单测
module.exports = { resolveUiMode };
