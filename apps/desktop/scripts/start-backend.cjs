/**
 * 开发模式下独立启动 Python 后端（npm run dev:backend）。
 * 优先项目内便携 Python（tools\python），其次旧 venv。
 */

const { spawn } = require("node:child_process");
const fs = require("node:fs");
const path = require("node:path");

const projectRoot = path.join(__dirname, "..", "..", "..");
const serverRoot = path.join(__dirname, "..", "..", "server");

function findPythonExe(dir) {
  const exe = process.platform === "win32" ? "python.exe" : "python";
  if (!fs.existsSync(dir)) return null;
  try {
    const entries = fs.readdirSync(dir, { withFileTypes: true });
    for (const e of entries) {
      if (e.isFile() && e.name === exe) return path.join(dir, e.name);
    }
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

function getPythonExe() {
  const portable = findPythonExe(path.join(projectRoot, "tools", "python"));
  if (portable) return portable;
  return process.platform === "win32"
    ? path.join(serverRoot, ".venv", "Scripts", "python.exe")
    : path.join(serverRoot, ".venv", "bin", "python");
}

const pythonExe = getPythonExe();

const child = spawn(
  pythonExe,
  ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8765", "--reload"],
  { cwd: serverRoot, stdio: "inherit", env: { ...process.env, PYTHONUTF8: "1" } }
);

child.on("exit", (code) => process.exit(code ?? 0));
