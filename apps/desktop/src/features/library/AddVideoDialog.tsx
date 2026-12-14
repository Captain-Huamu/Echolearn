/** 「添加素材」对话框：选项卡 [B站链接] / [本地文件] / [批量下载]。 */

import { Layers, Link2, Loader2, Upload } from "lucide-react";
import { type DragEvent, useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { BilibiliLoginButton } from "@/components/BilibiliLogin";
import { Input } from "@/components/ui/input";
import { downloadVideoParts, fetchVideoInfo, importLocalVideo } from "@/lib/api/videos";
import { createAlbum, createUploaderAlbum, fetchAlbums, type Album } from "@/lib/api/albums";
import { cn } from "@/lib/utils";
import { toast } from "@/stores/toast";
import type { VideoInfoPreview } from "@/types/video";
import { BatchTab } from "./BatchTab";

interface AddVideoDialogProps {
  open: boolean;
  onClose: () => void;
  /** 添加成功后刷新列表 */
  onAdded: () => void;
  /** 预填的 UP 主空间链接（素材库视频「反推 UP 主」入口；有值则打开批量下载页） */
  initialBatchSpace?: string | null;
}

type Tab = "bilibili" | "local" | "batch";

/** 格式化时长（秒 → mm:ss）。 */
export function formatDuration(seconds: number | null | undefined): string {
  if (!seconds) return "--:--";
  const m = Math.floor(seconds / 60);
  const s = Math.round(seconds % 60);
  return `${m}:${String(s).padStart(2, "0")}`;
}

export function AddVideoDialog({ open, onClose, onAdded, initialBatchSpace }: AddVideoDialogProps) {
  const [tab, setTab] = useState<Tab>("bilibili");
  // 打开对话框时：有预填空间 → 切到批量下载页
  useEffect(() => {
    if (open && initialBatchSpace) setTab("batch");
  }, [open, initialBatchSpace]);
  return (
    <Dialog open={open} onClose={onClose} title="添加素材">
      {/* 选项卡 */}
      <div className="mb-4 flex gap-1 rounded-md bg-muted p-1">
        {(
          [
            ["bilibili", "B站链接", Link2],
            ["local", "本地文件", Upload],
            ["batch", "批量下载", Layers],
          ] as const
        ).map(([key, label, Icon]) => (
          <button
            key={key}
            className={cn(
              "flex flex-1 items-center justify-center gap-2 rounded-sm px-3 py-1.5 text-sm",
              tab === key ? "bg-background shadow" : "text-muted-foreground"
            )}
            onClick={() => setTab(key)}
          >
            <Icon className="h-4 w-4" />
            {label}
          </button>
        ))}
      </div>
      {tab === "bilibili" ? (
        <BilibiliTab onClose={onClose} onAdded={onAdded} />
      ) : tab === "local" ? (
        <LocalTab onClose={onClose} onAdded={onAdded} />
      ) : (
        <BatchTab onClose={onClose} onAdded={onAdded} initialSpaceUrl={initialBatchSpace ?? ""} />
      )}
    </Dialog>
  );
}

// ---------- B 站链接选项卡 ----------

function BilibiliTab({ onClose, onAdded }: { onClose: () => void; onAdded: () => void }) {
  const [url, setUrl] = useState("");
  const [loading, setLoading] = useState(false);
  const [downloading, setDownloading] = useState(false);
  const [info, setInfo] = useState<VideoInfoPreview | null>(null);
  const [selectedParts, setSelectedParts] = useState<Set<number>>(new Set());
  const [quality, setQuality] = useState("");
  // 下载前置选专辑：null=按 UP 主自动归类；特殊值 -1=新建专辑
  const [albumId, setAlbumId] = useState<number | null>(null);
  const [albums, setAlbums] = useState<Album[]>([]);
  const navigate = useNavigate();

  // 打开时拉一次专辑列表，供下载前置选专辑
  useEffect(() => {
    fetchAlbums().then(setAlbums).catch(() => setAlbums([]));
  }, []);

  const handleFetch = async () => {
    if (!url.trim()) return;
    setLoading(true);
    setInfo(null);
    try {
      const preview = await fetchVideoInfo(url.trim());
      setInfo(preview);
      // 链接带 ?p=N 时只预选该分 P；否则默认全选（多 P 时「一键下载全部」）
      const m = url.trim().match(/[?&]p=(\d+)/);
      if (m) {
        const idx = Number(m[1]);
        setSelectedParts(new Set(
          preview.parts.some((p) => p.index === idx) ? [idx] : preview.parts.map((p) => p.index)
        ));
      } else {
        setSelectedParts(new Set(preview.parts.map((p) => p.index)));
      }
      setQuality(preview.formats[0] ?? "");
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setLoading(false);
    }
  };

  const handleDownload = async () => {
    if (!info || selectedParts.size === 0) return;
    setDownloading(true);
    try {
      const sorted = [...selectedParts].sort((a, b) => a - b);
      await downloadVideoParts(info.url, sorted, quality, info.title, info.cover ?? undefined, albumId);
      toast.info(`已创建分 P 下载任务（${sorted.length} 个，串行逐个下载），进度见任务中心`);
      onAdded();
      onClose();
      navigate("/library");
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setDownloading(false);
    }
  };

  const handleAlbumSelect = async (value: string) => {
    if (value === "") {
      setAlbumId(null);
      return;
    }
    if (value === "__new__") {
      const upName = info?.uploader_name;
      const name = window.prompt(
        upName
          ? `新建专辑名称（留空则按 UP主「${upName}」创建）：`
          : "新建专辑名称："
      );
      if (name === null) return; // 取消
      try {
        // 留空且有 UP 主信息 → 按 UP 主创建 uploader 专辑（后续该 UP 主视频自动归入）
        if (!name.trim() && info?.uploader_mid) {
          const created = await createUploaderAlbum(info.uploader_mid, info.uploader_name);
          setAlbums((prev) => prev.some((a) => a.id === created.id) ? prev : [...prev, {
            id: created.id, name: created.name, kind: "uploader",
            uploader_mid: info.uploader_mid, video_count: 0, created_at: null,
          }]);
          setAlbumId(created.id);
          toast.info(`已按 UP主 创建专辑「${created.name}」`);
        } else {
          const created = await createAlbum(name.trim());
          setAlbums((prev) => [...prev, {
            id: created.id, name: created.name, kind: "manual",
            uploader_mid: null, video_count: 0, created_at: null,
          }]);
          setAlbumId(created.id);
          toast.info(`已新建专辑「${created.name}」`);
        }
      } catch (err) {
        toast.error((err as Error).message);
      }
      return;
    }
    setAlbumId(Number(value));
  };

  const togglePart = (idx: number) => {
    setSelectedParts((s) => {
      const n = new Set(s);
      if (n.has(idx)) n.delete(idx); else n.add(idx);
      return n;
    });
  };

  const allSelected = info != null && info.parts.length > 0 && selectedParts.size === info.parts.length;
  const toggleAll = () => {
    if (!info) return;
    if (allSelected) setSelectedParts(new Set());
    else setSelectedParts(new Set(info.parts.map((p) => p.index)));
  };

  return (
    <div className="space-y-3">
      <div className="flex gap-2">
        <Input
          placeholder="粘贴 B 站链接 / BV 号 / b23.tv 短链"
          value={url}
          onChange={(e) => setUrl(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && handleFetch()}
        />
        <Button onClick={handleFetch} disabled={loading || !url.trim()}>
          {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : "解析"}
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">请仅下载你有权使用的内容（仅供个人学习）</p>

      {info && (
        <div className="space-y-3 rounded-md border p-3">
          <div className="flex gap-3">
            {info.cover && (
              <img src={info.cover} alt="封面" className="h-16 w-28 rounded object-cover" />
            )}
            <div className="min-w-0">
              <p className="truncate text-sm font-medium">{info.title}</p>
              <p className="text-xs text-muted-foreground">
                时长 {formatDuration(info.duration)} · {info.parts.length} 个分 P
              </p>
              {info.subtitles.length > 0 && (
                <p className="text-xs text-green-500">可用字幕：{info.subtitles.join("、")}</p>
              )}
              {info.notice && (
                <div className="flex items-center gap-2">
                  <p className="text-xs text-amber-500">{info.notice}</p>
                  <BilibiliLoginButton label="扫码登录" onSuccess={handleFetch} />
                </div>
              )}
            </div>
          </div>

          {/* 分 P 多选（多 P 视频；默认全选，可勾选部分） */}
          {info.parts.length > 1 && (
            <div className="space-y-1 rounded-md border p-2">
              <div className="flex items-center justify-between text-xs">
                <span className="text-muted-foreground">分 P（已选 {selectedParts.size}/{info.parts.length}）</span>
                <button type="button" className="text-blue-400 hover:underline" onClick={toggleAll}>
                  {allSelected ? "清空" : "全选"}
                </button>
              </div>
              <div className="max-h-44 space-y-1 overflow-y-auto pr-1">
                {info.parts.map((p) => (
                  <label key={p.index} className="flex cursor-pointer items-center gap-2 rounded px-1 py-0.5 text-xs hover:bg-accent">
                    <input
                      type="checkbox"
                      checked={selectedParts.has(p.index)}
                      onChange={() => togglePart(p.index)}
                    />
                    <span className="min-w-0 flex-1 truncate">P{p.index} {p.title}</span>
                    <span className="text-muted-foreground">{formatDuration(p.duration)}</span>
                  </label>
                ))}
              </div>
            </div>
          )}

          {/* 清晰度选择 */}
          <select
            className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
            value={quality}
            onChange={(e) => setQuality(e.target.value)}
          >
            <option value="">默认最佳</option>
            {info.formats.map((f) => (
              <option key={f} value={f}>
                {f}
              </option>
            ))}
          </select>

          {/* 下载前置选专辑（可下载前新建） */}
          <select
            className="h-9 w-full rounded-md border border-input bg-background px-2 text-sm"
            value={albumId === null ? "" : String(albumId)}
            onChange={(e) => handleAlbumSelect(e.target.value)}
          >
            <option value="">放入专辑：自动归类（按 UP 主）</option>
            {albums.map((a) => (
              <option key={a.id} value={a.id}>{a.name}</option>
            ))}
            <option value="__new__">＋ 新建专辑…</option>
          </select>

          <Button className="w-full" onClick={handleDownload} disabled={downloading || selectedParts.size === 0}>
            {downloading
              ? <Loader2 className="h-4 w-4 animate-spin" />
              : info.parts.length > 1
                ? `下载 ${selectedParts.size} 个分 P`
                : "下载并导入素材库"}
          </Button>
        </div>
      )}
    </div>
  );
}

// ---------- 本地文件选项卡 ----------

function LocalTab({ onClose, onAdded }: { onClose: () => void; onAdded: () => void }) {
  const [filePath, setFilePath] = useState("");
  const [copy, setCopy] = useState(true);
  const [dragOver, setDragOver] = useState(false);
  const [importing, setImporting] = useState(false);
  const navigate = useNavigate();
  const isElectron = !!window.echolearn?.selectVideoFile;

  const pickFile = async () => {
    if (!window.echolearn?.selectVideoFile) return;
    const path = await window.echolearn.selectVideoFile();
    if (path) setFilePath(path);
  };

  const handleDrop = (e: DragEvent) => {
    e.preventDefault();
    setDragOver(false);
    const file = e.dataTransfer.files[0];
    if (!file) return;
    if (window.echolearn?.getPathForFile) {
      setFilePath(window.echolearn.getPathForFile(file));
    } else {
      toast.error("浏览器模式无法获取文件真实路径，请手动输入绝对路径");
    }
  };

  const handleImport = async () => {
    if (!filePath.trim()) return;
    setImporting(true);
    try {
      const { video_id } = await importLocalVideo(filePath.trim(), copy);
      toast.info("导入成功，后处理任务已开始（任务中心可见进度）");
      onAdded();
      onClose();
      navigate(`/library/${video_id}`);
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setImporting(false);
    }
  };

  return (
    <div className="space-y-3">
      {/* 拖拽区 / 选择按钮 */}
      <div
        className={cn(
          "flex h-28 flex-col items-center justify-center gap-2 rounded-md border-2 border-dashed text-sm",
          dragOver ? "border-primary bg-accent" : "border-input text-muted-foreground"
        )}
        onDragOver={(e) => {
          e.preventDefault();
          setDragOver(true);
        }}
        onDragLeave={() => setDragOver(false)}
        onDrop={handleDrop}
      >
        <Upload className="h-6 w-6" />
        {isElectron ? (
          <>
            <span>拖拽视频文件到这里，或</span>
            <Button variant="outline" size="sm" onClick={pickFile}>
              选择文件
            </Button>
          </>
        ) : (
          <span>浏览器开发模式：请在下方手动输入视频文件绝对路径</span>
        )}
      </div>

      {!isElectron && (
        <Input
          placeholder="例如 C:\Videos\demo.mp4"
          value={filePath}
          onChange={(e) => setFilePath(e.target.value)}
        />
      )}

      {filePath && (
        <p className="break-all rounded bg-muted px-2 py-1 text-xs">{filePath}</p>
      )}

      {/* 复制 / 引用 */}
      <div className="flex gap-4 text-sm">
        <label className="flex items-center gap-2">
          <input type="radio" checked={copy} onChange={() => setCopy(true)} />
          复制到素材库（推荐，删除原文件不影响）
        </label>
        <label className="flex items-center gap-2">
          <input type="radio" checked={!copy} onChange={() => setCopy(false)} />
          引用原路径（不占磁盘空间）
        </label>
      </div>

      <Button className="w-full" onClick={handleImport} disabled={importing || !filePath.trim()}>
        {importing ? <Loader2 className="h-4 w-4 animate-spin" /> : "导入"}
      </Button>
    </div>
  );
}
