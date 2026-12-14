/** 设置页：语音识别（ASR）配置区 + 大模型配置区（阶段 5 使用）。 */

import { Download, Loader2, Upload } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { API_BASE, request, withToken } from "@/lib/api/client";
import {
  fetchSettings,
  updateSettings,
  type SettingsResponse,
} from "@/lib/api/settings";
import { exportBackup, importBackup } from "@/lib/api/stats";
import { clearSpaceCache, cookiesStatus, deleteCookies, uploadCookies } from "@/lib/api/albums";
import { toast } from "@/stores/toast";

const WHISPER_MODELS = ["tiny", "base", "small", "medium", "large-v3"];
const COMPUTE_TYPES = ["int8", "float32", "float16"];
// OpenAI 官方端点默认值：开源用户选「OpenAI」后只填 API Key 即可，无需手填这两个
const OPENAI_DEFAULT_BASE_URL = "https://api.openai.com/v1";
const OPENAI_DEFAULT_MODEL = "gpt-4o-mini";
// 已识别的「默认模型」集合：base_url 识别时，只有当前模型为空或属于这些默认值才自动替换，
// 避免覆盖用户手动填写的自定义模型名
const KNOWN_DEFAULT_MODELS = new Set([
  "gpt-4o-mini",
  "gpt-4o",
  "deepseek-chat",
  "deepseek-v4-pro",
  "kimi-k2",
  "moonshot-v1-8k",
]);

/** 从 OpenAI 兼容 base_url 识别供应商，返回推荐默认模型名（无法识别返回 null）。 */
function detectModelForBaseUrl(baseUrl: string): string | null {
  const host = baseUrl
    .trim()
    .replace(/^https?:\/\//i, "")
    .split(/[/?#]/)[0]
    .toLowerCase();
  if (host.includes("api.openai.com")) return "gpt-4o-mini";
  if (host.includes("api.deepseek.com")) return "deepseek-chat";
  if (host.includes("moonshot.cn")) return "kimi-k2";
  return null;
}

// 云端 ASR 预设（OpenAI 兼容音频转写）：Groq 为默认推荐，OpenAI 为备选
const ASR_PRESETS = {
  groq: { label: "Groq（whisper-large-v3，快且省）", baseUrl: "https://api.groq.com/openai/v1", model: "whisper-large-v3" },
  openai: { label: "OpenAI（官方）", baseUrl: "https://api.openai.com/v1", model: "gpt-4o-mini-transcribe" },
} as const;

/** 从 base_url 识别云端 ASR 预设（无法识别返回 custom）。 */
function detectAsrPreset(baseUrl: string): keyof typeof ASR_PRESETS | "custom" {
  const host = baseUrl
    .trim()
    .replace(/^https?:\/\//i, "")
    .split(/[/?#]/)[0]
    .toLowerCase();
  if (host.includes("groq.com")) return "groq";
  if (host.includes("api.openai.com")) return "openai";
  return "custom";
}

export function SettingsPage() {
  const [data, setData] = useState<SettingsResponse | null>(null);
  const [values, setValues] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  const [savedAt, setSavedAt] = useState<string | null>(null);
  const loadedRef = useRef(false);
  const skipSaveRef = useRef(false);
  const saveTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const valuesRef = useRef(values);

  useEffect(() => {
    fetchSettings()
      .then((res) => {
        setData(res);
        setValues(res.values);
        loadedRef.current = true;
        skipSaveRef.current = true; // 跳过本次加载触发的自动保存
      })
      .catch((err: Error) => toast.error(`加载设置失败：${err.message}`));
  }, []);

  const set = (key: string, value: string) => setValues((v) => ({ ...v, [key]: value }));

  // 自动保存：首次加载完成后，任何字段改动都防抖 800ms 自动写入，无需手动点保存
  useEffect(() => {
    if (!loadedRef.current) return;
    if (skipSaveRef.current) {
      skipSaveRef.current = false;
      return;
    }
    if (saveTimer.current) clearTimeout(saveTimer.current);
    setSavedAt(null);
    saveTimer.current = setTimeout(async () => {
      setSaving(true);
      try {
        await updateSettings(values);
        setSavedAt(new Date().toLocaleTimeString());
      } catch (err) {
        toast.error(`自动保存失败：${(err as Error).message}`);
      } finally {
        setSaving(false);
      }
    }, 800);
    return () => {
      if (saveTimer.current) clearTimeout(saveTimer.current);
    };
  }, [values]);

  // 同步最新 values，供离开页面时 flush 使用
  useEffect(() => {
    valuesRef.current = values;
  }, [values]);

  // 离开页面时 flush 未保存的改动（防止 800ms 防抖窗口内离开导致丢失最后一次修改）
  useEffect(() => {
    return () => {
      if (saveTimer.current) {
        clearTimeout(saveTimer.current);
        updateSettings(valuesRef.current).catch(() => {});
      }
    };
  }, []);

  if (!data) return <p className="text-muted-foreground">加载中…</p>;

  const isCloud = values["asr.provider"] === "openai-whisper";
  const llmProvider = values["llm.provider"] ?? "deepseek";

  return (
    <div className="max-w-2xl space-y-6">
      <h2 className="text-xl font-bold">设置</h2>

      {/* 语音识别 */}
      <section className="space-y-4 rounded-lg border p-4">
        <h3 className="font-semibold">语音识别（AI 听写）</h3>

        <label className="block space-y-1 text-sm">
          <span className="text-muted-foreground">ASR 引擎</span>
          <select
            className="h-9 w-full rounded-md border border-input bg-background px-2"
            value={values["asr.provider"] ?? "faster-whisper"}
            onChange={(e) => set("asr.provider", e.target.value)}
          >
            {data.asr_providers.map((p) => (
              <option key={p.name} value={p.name}>
                {p.label}
              </option>
            ))}
          </select>
        </label>

        <p className="text-xs text-muted-foreground">
          推荐用本地 faster-whisper（免费、无需配置、不占流量）；云端 ASR 仅在需要更快/不占本机 CPU 时选用。
        </p>

        {!isCloud ? (
          <div className="grid grid-cols-3 gap-3">
            <label className="block space-y-1 text-sm">
              <span className="text-muted-foreground">模型大小（越大越准越慢）</span>
              <select
                className="h-9 w-full rounded-md border border-input bg-background px-2"
                value={values["asr.model"] ?? "small"}
                onChange={(e) => set("asr.model", e.target.value)}
              >
                {WHISPER_MODELS.map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
            </label>
            <label className="block space-y-1 text-sm">
              <span className="text-muted-foreground">设备（本机无显卡选 cpu）</span>
              <select
                className="h-9 w-full rounded-md border border-input bg-background px-2"
                value={values["asr.device"] ?? "cpu"}
                onChange={(e) => set("asr.device", e.target.value)}
              >
                <option value="cpu">cpu</option>
                <option value="cuda">cuda</option>
              </select>
            </label>
            <label className="block space-y-1 text-sm">
              <span className="text-muted-foreground">计算类型</span>
              <select
                className="h-9 w-full rounded-md border border-input bg-background px-2"
                value={values["asr.compute_type"] ?? "int8"}
                onChange={(e) => set("asr.compute_type", e.target.value)}
              >
                {COMPUTE_TYPES.map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>
            </label>
          </div>
        ) : (
          <div className="space-y-3">
            <label className="block space-y-1 text-sm">
              <span className="text-muted-foreground">云端供应商预设</span>
              <select
                className="h-9 w-full rounded-md border border-input bg-background px-2"
                value={detectAsrPreset(values["asr.base_url"] ?? "")}
                onChange={(e) => {
                  const p = e.target.value;
                  if (p === "groq" || p === "openai") {
                    const preset = ASR_PRESETS[p];
                    setValues((v) => ({
                      ...v,
                      "asr.base_url": preset.baseUrl,
                      "asr.cloud_model": preset.model,
                    }));
                  }
                }}
              >
                <option value="groq">{ASR_PRESETS.groq.label}</option>
                <option value="openai">{ASR_PRESETS.openai.label}</option>
                <option value="custom">自定义（其他 OpenAI 兼容端点）</option>
              </select>
            </label>
            <label className="block space-y-1 text-sm">
              <span className="text-muted-foreground">API Key（独立于大模型 key）</span>
              <Input
                type="password"
                value={values["asr.api_key"] ?? ""}
                onChange={(e) => set("asr.api_key", e.target.value)}
                placeholder="sk-..."
              />
            </label>
            <label className="block space-y-1 text-sm">
              <span className="text-muted-foreground">base_url（OpenAI 兼容）</span>
              <Input
                value={values["asr.base_url"] ?? ""}
                onChange={(e) => set("asr.base_url", e.target.value)}
                placeholder="https://api.groq.com/openai/v1"
              />
            </label>
            <label className="block space-y-1 text-sm">
              <span className="text-muted-foreground">云端模型名</span>
              <Input
                value={values["asr.cloud_model"] ?? "whisper-large-v3"}
                onChange={(e) => set("asr.cloud_model", e.target.value)}
                placeholder="whisper-large-v3"
              />
            </label>
          </div>
        )}

        <label className="block space-y-1 text-sm">
          <span className="text-muted-foreground">HF 镜像（模型下载源，首次下载模型时使用）</span>
          <Input
            value={values["asr.hf_endpoint"] ?? ""}
            onChange={(e) => set("asr.hf_endpoint", e.target.value)}
            placeholder="https://hf-mirror.com"
          />
        </label>
      </section>

      {/* 大模型（AI 翻译/查词/语义断句/OCR 清洗） */}
      <section className="space-y-4 rounded-lg border p-4">
        <h3 className="font-semibold">大模型</h3>

        <label className="block space-y-1 text-sm">
          <span className="text-muted-foreground">供应商</span>
          <select
            className="h-9 w-full rounded-md border border-input bg-background px-2"
            value={llmProvider}
            onChange={(e) => {
              const p = e.target.value;
              setValues((v) => {
                const next: Record<string, string> = { ...v, "llm.provider": p };
                // 选 OpenAI 时自动填好官方默认 base_url / model，用户只需填 API Key
                if (p === "openai") {
                  if (!next["llm.base_url"]) next["llm.base_url"] = OPENAI_DEFAULT_BASE_URL;
                  if (!next["llm.model"]) next["llm.model"] = OPENAI_DEFAULT_MODEL;
                }
                return next;
              });
            }}
          >
            <option value="deepseek">DeepSeek（推荐，默认）</option>
            <option value="openai">OpenAI / 任意 OpenAI 兼容接口</option>
          </select>
        </label>

        {llmProvider === "deepseek" ? (
          /* DeepSeek 主配置（推荐供应商）：只填 API Key */
          <div className="space-y-3 rounded-md bg-muted/40 p-3">
            <p className="text-xs text-muted-foreground">
              DeepSeek 直连官方 API：到 platform.deepseek.com 申请一个 API Key 填入即可，
              翻译/断句/释义/场景都由它完成。
            </p>
            <label className="block space-y-1 text-sm">
              <span className="text-muted-foreground">DeepSeek API Key</span>
              <Input
                type="password"
                value={values["llm.api_key"] ?? ""}
                onChange={(e) => set("llm.api_key", e.target.value)}
                placeholder="sk-..."
              />
            </label>
            <label className="block space-y-1 text-sm">
              <span className="text-muted-foreground">模型</span>
              <select
                className="h-9 w-full rounded-md border border-input bg-background px-2"
                value={values["llm.deepseek_model"] ?? "deepseek-v4-pro"}
                onChange={(e) => set("llm.deepseek_model", e.target.value)}
              >
                <option value="deepseek-v4-pro">deepseek-v4-pro（推荐）</option>
                <option value="deepseek-chat">deepseek-chat</option>
                <option value="deepseek-reasoner">deepseek-reasoner（推理，更慢更稳）</option>
                <option value="deepseek-flash">deepseek-flash（更快更省）</option>
              </select>
            </label>
            <label className="block space-y-1 text-sm">
              <span className="text-muted-foreground">断句/翻译/校对模型（结构化 JSON，推荐 deepseek-chat）</span>
              <select
                className="h-9 w-full rounded-md border border-input bg-background px-2"
                value={values["llm.segment_model"] ?? "deepseek-chat"}
                onChange={(e) => set("llm.segment_model", e.target.value)}
              >
                <option value="deepseek-chat">deepseek-chat（推荐：快、省、词忠实）</option>
                <option value="deepseek-flash">deepseek-flash</option>
                <option value="deepseek-v4-pro">deepseek-v4-pro（推理，慢且贵）</option>
              </select>
            </label>
          </div>
        ) : (
          /* OpenAI / 任意 OpenAI 兼容接口：只填 API Key；base_url 自动识别并补全模型名 */
          <div className="space-y-3 rounded-md bg-muted/40 p-3">
            <p className="text-xs text-muted-foreground">
              官方 OpenAI 只填 API Key 即可（base_url 和模型已默认填好）；
              粘贴中转/第三方 base_url（Moonshot、DeepSeek 等）时会自动识别并补全模型名，可再手动改。
            </p>
            <label className="block space-y-1 text-sm">
              <span className="text-muted-foreground">API Key（OpenAI / 中转）</span>
              <Input
                type="password"
                value={values["llm.openai_api_key"] ?? ""}
                onChange={(e) => set("llm.openai_api_key", e.target.value)}
                placeholder="sk-..."
              />
            </label>
            <label className="block space-y-1 text-sm">
              <span className="text-muted-foreground">模型名</span>
              <Input
                value={values["llm.model"] ?? ""}
                onChange={(e) => set("llm.model", e.target.value)}
                placeholder={OPENAI_DEFAULT_MODEL}
              />
            </label>
            <label className="block space-y-1 text-sm">
              <span className="text-muted-foreground">base_url（OpenAI 兼容，可自动识别）</span>
              <Input
                value={values["llm.base_url"] ?? ""}
                onChange={(e) => {
                  const url = e.target.value;
                  setValues((v) => {
                    const next: Record<string, string> = { ...v, "llm.base_url": url };
                    const detected = detectModelForBaseUrl(url);
                    const cur = (next["llm.model"] ?? "").trim();
                    // 仅当模型为空或仍是已知默认值时才自动识别覆盖，尊重用户自定义模型名
                    if (detected && (!cur || KNOWN_DEFAULT_MODELS.has(cur))) {
                      next["llm.model"] = detected;
                    }
                    return next;
                  });
                }}
                placeholder={OPENAI_DEFAULT_BASE_URL}
              />
            </label>
          </div>
        )}

        <label className="block space-y-1 text-sm">
          <span className="text-muted-foreground">AI 断句学习等级（auto=按听写历史自动）</span>
          <select
            className="h-9 w-full rounded-md border border-input bg-background px-2"
            value={values["llm.segment_level"] ?? "auto"}
            onChange={(e) => set("llm.segment_level", e.target.value)}
          >
            <option value="auto">自动（按听写历史）</option>
            <option value="1">1 新手（句子偏短）</option>
            <option value="2">2 进阶（正常长度）</option>
            <option value="3">3 熟练（可更长复合句）</option>
          </select>
        </label>
      </section>

      {/* 下载后自动执行（流水线编排） */}
      <section className="space-y-3 rounded-lg border p-4">
        <h3 className="font-semibold">下载后自动执行</h3>
        <p className="text-xs text-muted-foreground">
          下载基础处理完成后按勾选顺序串联：Whisper 听写 → AI 语义断句 → AI 翻译/校对；
          对单个下载和批量下载都生效（批量对话框的复选框默认值取自这里）。
        </p>
        {([
          ["pipeline.auto_asr", "Whisper AI 听写（建议开）"],
          ["pipeline.auto_resegment", "AI 语义断句（有缓存零成本）"],
          ["pipeline.auto_translate", "AI 翻译/校对（耗时长，自选）"],
        ] as const).map(([key, label]) => (
          <label key={key} className="flex items-center gap-2 text-sm">
            <input
              type="checkbox"
              checked={(values[key] ?? (key === "pipeline.auto_translate" ? "off" : "on")) !== "off"}
              onChange={(e) => set(key, e.target.checked ? "on" : "off")}
            />
            {label}
          </label>
        ))}
      </section>

      {/* 每日目标（阶段 8） */}
      <section className="space-y-4 rounded-lg border p-4">
        <h3 className="font-semibold">每日目标</h3>
        <div className="grid grid-cols-2 gap-3">
          <label className="block space-y-1 text-sm">
            <span className="text-muted-foreground">目标句数</span>
            <Input
              type="number" min={1} max={500}
              value={values["goal.daily_sentences"] ?? "20"}
              onChange={(e) => set("goal.daily_sentences", e.target.value)}
            />
          </label>
          <label className="block space-y-1 text-sm">
            <span className="text-muted-foreground">目标时长（分钟）</span>
            <Input
              type="number" min={1} max={600}
              value={values["goal.daily_minutes"] ?? "15"}
              onChange={(e) => set("goal.daily_minutes", e.target.value)}
            />
          </label>
        </div>
      </section>

      {/* 数据备份与恢复（阶段 8） */}
      <BackupSection />

      {/* B 站 cookies（批次 C：风控缓解 + 高清/会员字幕） */}
      <CookiesSection />

      {/* B 站扫码登录（批次 E：免手动导出 cookies） */}
      <QrLoginSection />

      <p className="flex items-center gap-2 text-sm text-muted-foreground">
        {saving ? (
          <>
            <Loader2 className="h-4 w-4 animate-spin" /> 正在保存…
          </>
        ) : savedAt ? (
          <>已自动保存（{savedAt}）</>
        ) : (
          <>改动后自动保存</>
        )}
      </p>
    </div>
  );
}

/** B 站 cookies.txt 上传区块。 */
function CookiesSection() {
  const [configured, setConfigured] = useState<boolean | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);

  const refresh = () => {
    cookiesStatus().then((s) => setConfigured(s.configured)).catch(() => setConfigured(null));
  };
  useEffect(refresh, []);

  return (
    <section className="space-y-3 rounded-lg border p-4">
      <h3 className="font-semibold">B 站 cookies.txt</h3>
      <p className="text-xs text-muted-foreground">
        登录 bilibili.com 后用浏览器扩展（如 Get cookies.txt）导出 cookies 上传，
        可避免下载/UP 主列表被风控限流（412），并获取高清/会员字幕。
        下载与空间拉取会自动使用。
      </p>
      <div className="flex flex-wrap items-center gap-2">
        <span className={`text-xs ${configured ? "text-green-500" : "text-amber-500"}`}>
          {configured === null ? "检测中…" : configured ? "已配置 cookies.txt" : "未配置"}
        </span>
        <Button variant="outline" size="sm" onClick={() => fileRef.current?.click()}>
          <Upload className="h-4 w-4" /> 上传 cookies.txt
        </Button>
        {configured && (
          <Button variant="outline" size="sm" onClick={() => deleteCookies().then(refresh)}>
            删除
          </Button>
        )}
        <Button variant="ghost" size="sm" onClick={() => clearSpaceCache().then(() => toast.info("空间列表缓存已清空"))}>
          清空空间缓存
        </Button>
        <input
          ref={fileRef}
          type="file"
          accept=".txt"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) {
              uploadCookies(f)
                .then(() => {
                  toast.info("cookies.txt 已保存，下载与空间拉取将自动使用");
                  refresh();
                })
                .catch((err: Error) => toast.error(err.message));
            }
            if (fileRef.current) fileRef.current.value = "";
          }}
        />
      </div>
    </section>
  );
}

/** 备份与恢复区块。 */
function BackupSection() {
  const [includeMedia, setIncludeMedia] = useState(false);
  const [busy, setBusy] = useState(false);
  const fileRef = useRef<HTMLInputElement>(null);

  const doExport = async () => {
    setBusy(true);
    try {
      const res = await exportBackup(includeMedia);
      // 触发下载
      const a = document.createElement("a");
      a.href = withToken(`${API_BASE}${res.download}`);
      a.download = res.download.split("/").pop() ?? "backup.zip";
      a.click();
      toast.info("备份包已生成并开始下载");
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setBusy(false);
    }
  };

  const doImport = async (file: File) => {
    if (!confirm(`确定用备份包「${file.name}」恢复数据吗？当前数据库会先自动备份。`)) return;
    setBusy(true);
    try {
      await importBackup(file);
      toast.info("恢复完成，建议刷新页面");
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setBusy(false);
      if (fileRef.current) fileRef.current.value = "";
    }
  };

  return (
    <section className="space-y-4 rounded-lg border p-4">
      <h3 className="font-semibold">数据备份与恢复</h3>
      <p className="text-xs text-amber-500">
        备份包包含数据库与配置，可能含 API Key 等敏感凭证，请勿公开分享或上传到公开位置。
      </p>
      <label className="flex items-center gap-2 text-sm">
        <input
          type="checkbox"
          checked={includeMedia}
          onChange={(e) => setIncludeMedia(e.target.checked)}
        />
        包含视频/音频文件（备份包会很大；不含则恢复后需重新下载素材）
      </label>
      <div className="flex gap-2">
        <Button variant="outline" onClick={doExport} disabled={busy}>
          <Download className="h-4 w-4" /> 导出备份
        </Button>
        <Button variant="outline" onClick={() => fileRef.current?.click()} disabled={busy}>
          <Upload className="h-4 w-4" /> 导入恢复
        </Button>
        <input
          ref={fileRef}
          type="file"
          accept=".zip"
          className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) doImport(f);
          }}
        />
      </div>
    </section>
  );
}

/** B 站扫码登录区块：生成二维码 → 轮询状态 → 成功自动写 cookies.txt。 */
function QrLoginSection() {
  const [qr, setQr] = useState<{ url: string; qrcode_key: string; qr_png_base64: string } | null>(null);
  const [status, setStatus] = useState<"idle" | "waiting" | "scanned" | "success" | "expired" | "failed">("idle");

  const start = async () => {
    try {
      const res = await request<{ url: string; qrcode_key: string; qr_png_base64: string }>(
        "/auth/bilibili/qrcode", { method: "POST" }
      );
      setQr(res);
      setStatus("waiting");
      // 轮询
      const timer = setInterval(async () => {
        try {
          const p = await request<{ status: string; configured: boolean }>(
            `/auth/bilibili/poll?qrcode_key=${encodeURIComponent(res.qrcode_key)}`
          );
          setStatus(p.status as typeof status);
          if (p.status === "success" || p.status === "expired" || p.status === "failed") {
            clearInterval(timer);
            if (p.status === "success") {
              toast.info("扫码登录成功！cookies 已自动保存");
              setQr(null);
            }
          }
        } catch {
          clearInterval(timer);
          setStatus("failed");
        }
      }, 2000);
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  return (
    <section className="space-y-3 rounded-lg border p-4">
      <h3 className="font-semibold">B 站扫码登录（免手动导出 cookies）</h3>
      <p className="text-xs text-muted-foreground">
        用手机 B 站 App 扫码确认后，cookies 自动保存到 data/cookies.txt（与上传入口同位置）。
      </p>
      {qr ? (
        <div className="space-y-2">
          <img src={`data:image/png;base64,${qr.qr_png_base64}`} alt="B 站登录二维码"
            className="h-40 w-40 rounded border" />
          <p className="text-xs">
            状态：
            {status === "waiting" && "等待扫码…"}
            {status === "scanned" && "已扫码，请在手机上确认登录…"}
            {status === "success" && "登录成功！"}
            {status === "expired" && "二维码已过期，请重新生成"}
            {status === "failed" && "登录失败，请重试"}
          </p>
        </div>
      ) : (
        <Button variant="outline" size="sm" onClick={start}>
          生成登录二维码
        </Button>
      )}
    </section>
  );
}


