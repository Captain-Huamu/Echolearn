/** 「添加素材」对话框的批量下载选项卡：多行链接 / UP 主空间勾选。 */

import { Loader2 } from "lucide-react";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { fetchSettings } from "@/lib/api/settings";
import { batchDownload, fetchSpaceVideos, fetchUploaders, fetchVideoInfo, type SpaceVideo } from "@/lib/api/videos";
import { toast } from "@/stores/toast";

export function BatchTab({
  onClose,
  onAdded,
  initialSpaceUrl = "",
}: {
  onClose: () => void;
  onAdded: () => void;
  /** 预填 UP 主空间链接并自动拉取（素材库视频「反推 UP 主」入口用） */
  initialSpaceUrl?: string;
}) {
  const [mode, setMode] = useState<"links" | "space">(initialSpaceUrl ? "space" : "links");
  const [links, setLinks] = useState("");
  const [spaceUrl, setSpaceUrl] = useState(initialSpaceUrl);
  const [limit, setLimit] = useState(20);
  const [loading, setLoading] = useState(false);
  const [spaceVideos, setSpaceVideos] = useState<SpaceVideo[] | null>(null);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [albumName, setAlbumName] = useState<string | null>(null);
  // 专辑联动模式：extend（拓展素材，选前 N 个未入库）/ update（专辑更新，选最新 N 个未入库）
  const [albumMode, setAlbumMode] = useState<"extend" | "update">("extend");
  const [autoAsr, setAutoAsr] = useState(true);
  const [submitting, setSubmitting] = useState(false);

  // 「自动 Whisper」默认值读设置页「下载后自动执行」
  useEffect(() => {
    fetchSettings()
      .then((res) => setAutoAsr((res.values["pipeline.auto_asr"] ?? "on") !== "off"))
      .catch(() => undefined);
  }, []);

  const linkList = links
    .split("\n")
    .map((l) => l.trim())
    .filter(Boolean)
    .slice(0, 100);

  const handleFetchSpace = async (urlOverride?: string) => {
    setLoading(true);
    try {
      let url = (urlOverride ?? spaceUrl).trim();
      // 输入的是视频链接（非 space 链接）→ 先反推 UP 主，再拉其空间
      if (!/space\.bilibili\.com/i.test(url)) {
        const info = await fetchVideoInfo(url);
        if (!info.uploader_mid) {
          toast.error("无法从该链接反推 UP 主（确认是 B 站视频链接 / BV 号）");
          return;
        }
        url = `https://space.bilibili.com/${info.uploader_mid}`;
        toast.info(`已反推 UP 主：${info.uploader_name || info.uploader_mid}`);
      }
      const res = await fetchSpaceVideos(url, limit);
      setSpaceVideos(res.videos);
      setAlbumName(res.album_name ?? null);
      // 默认勾选前 N 个未入库（已入库的不可勾，机制上保证不重复）
      const notIn = res.videos.map((_, i) => i).filter((i) => !res.videos[i].in_library);
      setSelected(new Set(notIn.slice(0, limit)));
      if (res.videos.length === 0) toast.error("该 UP 主没有拉到投稿（可能需要 cookies 或链接有误）");
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setLoading(false);
    }
  };

  // 预填了空间链接（素材库视频「反推 UP 主」入口）→ 自动拉取
  useEffect(() => {
    if (initialSpaceUrl) handleFetchSpace(initialSpaceUrl);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const handleSubmit = async () => {
    const urls = mode === "links"
      ? linkList
      : (spaceVideos ?? []).filter((_, i) => selected.has(i)).map((v) => v.url);
    if (!urls.length) return;
    setSubmitting(true);
    try {
      await batchDownload(urls, autoAsr);
      toast.info(`批量下载任务已创建（${urls.length} 个，串行下载），进度见任务中心`);
      onAdded();
      onClose();
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setSubmitting(false);
    }
  };

  const totalUrls = mode === "links" ? linkList.length : selected.size;

  return (
    <div className="space-y-3">
      {/* 模式切换 */}
      <div className="flex gap-1 rounded-md bg-muted p-1 text-sm">
        {([["links", "多行链接"], ["space", "UP 主空间"]] as const).map(([key, label]) => (
          <button
            key={key}
            className={`flex-1 rounded-sm px-3 py-1.5 ${mode === key ? "bg-background shadow" : "text-muted-foreground"}`}
            onClick={() => setMode(key)}
          >
            {label}
          </button>
        ))}
      </div>

      {mode === "links" ? (
        <textarea
          className="min-h-32 w-full rounded-md border border-input bg-background p-3 font-mono text-xs"
          placeholder={"每行一个链接 / BV 号 / b23.tv 短链（单次最多 100 个）\nBV1xxx...\nhttps://www.bilibili.com/video/BV1yyy..."}
          value={links}
          onChange={(e) => setLinks(e.target.value)}
        />
      ) : (
        <div className="space-y-2">
          {/* 选下载过的 UP 主免输链接 */}
          <UploaderPicker onPick={(mid) => setSpaceUrl(`https://space.bilibili.com/${mid}`)} />
          <div className="flex gap-2">
            <Input
              placeholder="UP 主空间链接，或任意视频链接/BV 号（自动反推 UP 主）"
              value={spaceUrl}
              onChange={(e) => setSpaceUrl(e.target.value)}
            />
            <label className="flex items-center gap-1 text-xs text-muted-foreground whitespace-nowrap">
              前
              <Input
                type="number" min={1} max={100} value={limit}
                onChange={(e) => setLimit(Math.max(1, Math.min(100, Number(e.target.value) || 1)))}
                className="w-16 h-9"
              />
              个
            </label>
            <Button onClick={() => handleFetchSpace()} disabled={loading || !spaceUrl.trim()}>
              {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : "拉取列表"}
            </Button>
          </div>

          {spaceVideos && (
            <div className="max-h-56 space-y-1 overflow-y-auto rounded-md border p-2">
              {spaceVideos.every((v) => v.title === v.id) && (
                <p className="text-xs text-muted-foreground">
                  该接口只返回了视频编号（B 站限制），标题会在下载时自动获取。
                </p>
              )}
              {/* 专辑联动模式（该 UP 主已有专辑时） */}
              {albumName && (
                <div className="mb-1 flex flex-wrap items-center gap-1.5 text-xs">
                  <span className="text-muted-foreground">专辑《{albumName}》：</span>
                  <button
                    className={`rounded border px-2 py-0.5 ${albumMode === "extend" ? "bg-primary text-primary-foreground" : ""}`}
                    onClick={() => {
                      setAlbumMode("extend");
                      const notIn = spaceVideos.map((_, i) => i).filter((i) => !spaceVideos[i].in_library);
                      setSelected(new Set(notIn.slice(0, limit)));
                    }}
                  >
                    拓展素材（前 {limit} 个未入库）
                  </button>
                  <button
                    className={`rounded border px-2 py-0.5 ${albumMode === "update" ? "bg-primary text-primary-foreground" : ""}`}
                    onClick={() => {
                      setAlbumMode("update");
                      const notIn = spaceVideos.map((_, i) => i).filter((i) => !spaceVideos[i].in_library);
                      setSelected(new Set(notIn));  // 默认全部未入库（最新在前）
                    }}
                  >
                    专辑更新（全部未入库）
                  </button>
                </div>
              )}
              <div className="mb-1 flex gap-2 text-xs">
                <button className="text-blue-400" onClick={() => {
                  const notIn = spaceVideos.map((_, i) => i).filter((i) => !spaceVideos[i].in_library);
                  setSelected(new Set(notIn));
                }}>
                  全选未入库
                </button>
                <button className="text-blue-400" onClick={() => setSelected(new Set())}>
                  清空
                </button>
                <button
                  className="text-blue-400"
                  onClick={() => setSelected(new Set(
                    spaceVideos.map((_, i) => i).filter((i) => !spaceVideos[i].in_library && !selected.has(i))
                  ))}
                >
                  反选
                </button>
              </div>
              {spaceVideos.map((v, i) => (
                <label key={v.id} className={`flex items-center gap-2 text-xs ${v.in_library ? "opacity-50" : ""}`}>
                  <input
                    type="checkbox"
                    checked={selected.has(i)}
                    disabled={!!v.in_library}
                    onChange={() => {
                      const next = new Set(selected);
                      if (next.has(i)) next.delete(i);
                      else next.add(i);
                      setSelected(next);
                    }}
                  />
                  <span className="min-w-0 flex-1 truncate">
                    {v.title}
                    {v.in_library && <span className="ml-1 text-muted-foreground">（已入库）</span>}
                  </span>
                  <span className="text-muted-foreground">
                    {v.duration ? `${Math.round(v.duration / 60)} 分钟` : ""}
                  </span>
                </label>
              ))}
            </div>
          )}
        </div>
      )}

      <label className="flex items-center gap-2 text-sm">
        <input type="checkbox" checked={autoAsr} onChange={(e) => setAutoAsr(e.target.checked)} />
        下载后自动生成 AI 听写字幕（Whisper small，CPU 约 1x 实时）
      </label>

      <p className="text-xs text-amber-500">
        请仅下载你有权使用的内容，仅限个人学习；单次最多 100 个，串行下载。
      </p>

      <Button className="w-full" onClick={handleSubmit} disabled={submitting || totalUrls === 0}>
        {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : `开始批量下载（${totalUrls} 个）`}
      </Button>
    </div>
  );
}

/** 下载过的视频中的 UP 主下拉（非专辑名）：选中后直接填该 UP 主的空间链接。 */
function UploaderPicker({ onPick }: { onPick: (mid: string) => void }) {
  const [uploaders, setUploaders] = useState<{ uploader_mid: string; uploader_name: string }[]>([]);
  useEffect(() => {
    fetchUploaders().then(setUploaders).catch(() => setUploaders([]));
  }, []);
  if (!uploaders.length) return null;
  return (
    <label className="flex items-center gap-2 text-xs text-muted-foreground">
      或选下载过的 UP 主：
      <select
        className="h-8 rounded-md border border-input bg-background px-2"
        value=""
        onChange={(e) => {
          if (e.target.value) onPick(e.target.value);
        }}
      >
        <option value="">选择 UP 主…</option>
        {uploaders.map((u) => (
          <option key={u.uploader_mid} value={u.uploader_mid}>{u.uploader_name}</option>
        ))}
      </select>
    </label>
  );
}
