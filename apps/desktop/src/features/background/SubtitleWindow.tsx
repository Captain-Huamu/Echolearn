/** 桌面字幕窗（透明置顶）：字幕背景条 + 悬停控制面板（字号/背景不透明度/语言/播放控制）。 */

import { Minus, Pause, Plus, RotateCcw, RotateCw, SkipBack, SkipForward, X } from "lucide-react";
import { useEffect, useState } from "react";

const FONT_KEY = "echolearn.subtitle.fontSize";
const BG_OPACITY_KEY = "echolearn.subtitle.bgOpacity";
const MODE_KEY = "echolearn.subtitle.mode";
const MIN_FONT = 12;
const MAX_FONT = 48;
const DEFAULT_FONT = 20;
const MIN_BG = 0.0;
const MAX_BG = 0.85;

type SubtitleMode = "off" | "en" | "zh" | "bilingual";

const MODES: { key: SubtitleMode; label: string; title: string }[] = [
  { key: "en", label: "英", title: "只显示英文" },
  { key: "bilingual", label: "中英", title: "中英双语" },
  { key: "zh", label: "中", title: "只显示中文" },
  { key: "off", label: "关", title: "关闭字幕显示" },
];

function load(key: string, fallback: number): number {
  const v = Number(localStorage.getItem(key));
  return Number.isFinite(v) ? v : fallback;
}

export function SubtitleWindow() {
  const [en, setEn] = useState("");
  const [zh, setZh] = useState("");
  const [showPanel, setShowPanel] = useState(false);
  const [canGenerateZh, setCanGenerateZh] = useState(false);
  const [translating, setTranslating] = useState(false);
  const [fontSize, setFontSize] = useState(() => {
    const v = load(FONT_KEY, DEFAULT_FONT);
    return Math.max(MIN_FONT, Math.min(MAX_FONT, v));
  });
  const [bgOpacity, setBgOpacity] = useState(() => {
    const v = load(BG_OPACITY_KEY, 0.5);
    return Math.max(MIN_BG, Math.min(MAX_BG, v));
  });
  const [mode, setMode] = useState<SubtitleMode>(() => {
    const v = localStorage.getItem(MODE_KEY);
    return (["en", "zh", "bilingual", "off"] as SubtitleMode[]).includes(v as SubtitleMode)
      ? (v as SubtitleMode)
      : "bilingual";
  });

  // 透明窗口：主应用 body 是深色主题背景，这里需清空 html/body 背景才能透出桌面
  useEffect(() => {
    document.documentElement.style.background = "transparent";
    document.body.style.background = "transparent";
    return () => {
      document.documentElement.style.background = "";
      document.body.style.background = "";
    };
  }, []);

  // 订阅迷你窗推送的当前字幕（始终同时收英/中，由本窗按 mode 过滤显示）
  useEffect(() => {
    return window.echolearn?.onSubtitleUpdate?.((payload) => {
      setEn(payload.en || "");
      setZh(payload.zh || "");
      setCanGenerateZh(!!payload.can_generate_zh);
      setTranslating(!!payload.translating);
    });
  }, []);

  // Ctrl+拖动 = 记忆窗口位置（上报 Ctrl 按住状态；普通拖动不记忆）
  useEffect(() => {
    const down = (e: KeyboardEvent) => {
      if (e.key === "Control") window.echolearn?.setSubtitleCtrl?.(true);
    };
    const up = (e: KeyboardEvent) => {
      if (e.key === "Control") window.echolearn?.setSubtitleCtrl?.(false);
    };
    const blur = () => window.echolearn?.setSubtitleCtrl?.(false);
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    window.addEventListener("blur", blur);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
      window.removeEventListener("blur", blur);
    };
  }, []);

  const ctl = (command: string) => window.echolearn?.subtitleControl?.(command);

  const adjustFont = (delta: number) => {
    setFontSize((f) => {
      const n = Math.max(MIN_FONT, Math.min(MAX_FONT, f + delta));
      localStorage.setItem(FONT_KEY, String(n));
      return n;
    });
  };

  const adjustBg = (delta: number) => {
    setBgOpacity((o) => {
      const n = Math.round(Math.max(MIN_BG, Math.min(MAX_BG, o + delta)) * 100) / 100;
      localStorage.setItem(BG_OPACITY_KEY, String(n));
      return n;
    });
  };

  const setModePersist = (m: SubtitleMode) => {
    setMode(m);
    localStorage.setItem(MODE_KEY, m);
  };

  const close = () => window.echolearn?.closeSubtitleWindow?.();

  const showEn = (mode === "en" || mode === "bilingual") && en;
  const showZh = (mode === "zh" || mode === "bilingual") && zh;

  return (
    <div
      className="relative flex h-screen w-screen select-none flex-col items-center justify-center overflow-hidden"
      onMouseEnter={() => setShowPanel(true)}
      onMouseLeave={() => setShowPanel(false)}
    >
      {/* 悬停控制面板（非拖动区）：播放控制 + 字幕选项 + 关闭 */}
      {showPanel && (
        <div className="titlebar-no-drag absolute left-1/2 top-1 z-20 flex -translate-x-1/2 items-center gap-0.5 rounded bg-black/70 p-1">
          <button type="button" className="flex h-6 w-6 items-center justify-center rounded text-white/85 hover:bg-white/20" title="上一部" onClick={() => ctl("prev")}>
            <SkipBack className="h-3.5 w-3.5" />
          </button>
          <button type="button" className="flex h-6 items-center rounded px-1 text-[10px] text-white/85 hover:bg-white/20" title="上一句" onClick={() => ctl("prev-sentence")}>
            上句
          </button>
          <button type="button" className="flex h-6 w-6 items-center justify-center rounded text-white/85 hover:bg-white/20" title="暂停 / 播放" onClick={() => ctl("toggle")}>
            <Pause className="h-3.5 w-3.5" />
          </button>
          <button type="button" className="flex h-6 items-center rounded px-1 text-[10px] text-white/85 hover:bg-white/20" title="下一句" onClick={() => ctl("next-sentence")}>
            下句
          </button>
          <button type="button" className="flex h-6 w-6 items-center justify-center rounded text-white/85 hover:bg-white/20" title="下一部" onClick={() => ctl("next")}>
            <SkipForward className="h-3.5 w-3.5" />
          </button>

          <span className="mx-0.5 h-4 w-px bg-white/20" />

          <button type="button" className="flex h-6 w-6 items-center justify-center rounded text-white/80 hover:bg-white/20" title="字号减小" onClick={() => adjustFont(-2)}>
            <Minus className="h-3 w-3" />
          </button>
          <span className="px-0.5 text-[10px] text-white/60">{fontSize}</span>
          <button type="button" className="flex h-6 w-6 items-center justify-center rounded text-white/80 hover:bg-white/20" title="字号增大" onClick={() => adjustFont(2)}>
            <Plus className="h-3 w-3" />
          </button>

          <span className="mx-0.5 h-4 w-px bg-white/20" />

          <button type="button" className="flex h-6 items-center rounded px-1 text-[10px] text-white/80 hover:bg-white/20" title="降低背景不透明度" onClick={() => adjustBg(-0.1)}>
            <RotateCcw className="h-3 w-3" />
          </button>
          <span className="px-0.5 text-[10px] text-white/60">背景{Math.round(bgOpacity * 100)}%</span>
          <button type="button" className="flex h-6 items-center rounded px-1 text-[10px] text-white/80 hover:bg-white/20" title="提高背景不透明度" onClick={() => adjustBg(0.1)}>
            <RotateCw className="h-3 w-3" />
          </button>

          <span className="mx-0.5 h-4 w-px bg-white/20" />

          {MODES.map((m) => (
            <button
              key={m.key}
              type="button"
              className={`h-6 rounded px-1.5 text-[10px] ${mode === m.key ? "bg-white/30 text-white" : "text-white/70 hover:bg-white/20"}`}
              title={m.title}
              onClick={() => setModePersist(m.key)}
            >
              {m.label}
            </button>
          ))}

          <span className="mx-0.5 h-4 w-px bg-white/20" />

          {/* 生成中文：当前视频有英文无中文时出现，点击触发翻译 */}
          {canGenerateZh && (
            <button
              type="button"
              className={`h-6 rounded px-1.5 text-[10px] ${translating ? "text-yellow-300/60" : "text-yellow-300 hover:bg-yellow-300/20"}`}
              disabled={translating}
              title="当前视频没有中文字幕，点击翻译生成"
              onClick={() => ctl("translate")}
            >
              {translating ? "翻译中…" : "生成中文"}
            </button>
          )}

          <span className="mx-0.5 h-4 w-px bg-white/20" />

          <button type="button" className="flex h-6 w-6 items-center justify-center rounded text-white/80 hover:bg-red-500/60" title="关闭桌面字幕" onClick={close}>
            <X className="h-3 w-3" />
          </button>
        </div>
      )}

      {/* 字幕内容：背景条（可拖动窗体重定位）+ 文本 */}
      {mode === "off" ? (
        <p className="text-xs text-white/40">字幕已关闭（悬停此处可重新开启）</p>
      ) : showEn || showZh ? (
        <div
          className="titlebar-drag flex max-w-[90vw] flex-col items-center gap-0.5 rounded-lg px-4 py-1.5 text-center"
          style={{ background: `rgba(0, 0, 0, ${bgOpacity})` }}
        >
          {showEn && (
            <p className="font-semibold leading-tight text-white" style={{ fontSize }}>
              {en}
            </p>
          )}
          {showZh && (
            <p className="font-medium leading-tight text-sky-200" style={{ fontSize: Math.max(MIN_FONT, fontSize - 4) }}>
              {zh}
            </p>
          )}
        </div>
      ) : (
        <p className="text-sm text-white/40">等待字幕…（从「背景播放」打开迷你窗）</p>
      )}
    </div>
  );
}
