/** 背景播放控制页：选定专辑（多选）→ 打开迷你置顶窗 + 浸泡统计。 */

import { Play } from "lucide-react";
import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { fetchImmersionSummary, type ImmersionSummary } from "@/lib/api/immersion";
import { fetchVideos } from "@/lib/api/videos";
import { fetchAlbums, type Album } from "@/lib/api/albums";

export function BackgroundPlayPage() {
  const [summary, setSummary] = useState<ImmersionSummary | null>(null);
  const [videoCount, setVideoCount] = useState(0);
  const [albums, setAlbums] = useState<Album[]>([]);
  const [selectedAlbums, setSelectedAlbums] = useState<Set<number>>(new Set());

  useEffect(() => {
    fetchImmersionSummary().then(setSummary).catch(() => {});
    fetchVideos().then((v) => setVideoCount(v.length)).catch(() => {});
    fetchAlbums().then(setAlbums).catch(() => {});
  }, []);

  const toggleAlbum = (id: number) => {
    setSelectedAlbums((s) => {
      const n = new Set(s);
      if (n.has(id)) n.delete(id); else n.add(id);
      return n;
    });
  };

  const openMini = () => window.echolearn?.openMiniPlayer?.([...selectedAlbums]);

  return (
    <div className="max-w-2xl space-y-6">
      <h2 className="text-xl font-bold">背景播放</h2>
      <p className="text-sm text-muted-foreground">
        打开一个常驻桌面的迷你置顶窗，自动连播素材库里的视频，营造英语浸泡环境、培养语感。
        不用盯屏，扫一眼即可；点迷你窗右上角 ✕ 即停止。
      </p>

      {/* 播放范围：选定专辑（多选） */}
      {albums.length > 0 && (
        <div className="space-y-2 rounded-lg border p-3">
          <p className="text-sm font-medium">播放范围（选定专辑，可多选）</p>
          <p className="text-xs text-muted-foreground">
            不勾选任何专辑 = 连播全部视频；勾选后只连播所选专辑内的视频。
          </p>
          <div className="flex flex-wrap gap-2">
            {albums.map((a) => (
              <label
                key={a.id}
                className={`flex cursor-pointer items-center gap-1.5 rounded-md border px-2 py-1 text-xs ${
                  selectedAlbums.has(a.id) ? "border-primary bg-primary/10" : "hover:bg-accent"
                }`}
              >
                <input
                  type="checkbox"
                  checked={selectedAlbums.has(a.id)}
                  onChange={() => toggleAlbum(a.id)}
                />
                {a.name}
                <span className="text-muted-foreground">（{a.video_count}）</span>
              </label>
            ))}
          </div>
        </div>
      )}

      <Button onClick={openMini} disabled={videoCount === 0} size="lg">
        <Play className="mr-2 h-4 w-4" />
        {selectedAlbums.size > 0
          ? `打开背景播放（已选 ${selectedAlbums.size} 个专辑）`
          : `打开背景播放（${videoCount} 个视频）`}
      </Button>

      {summary && (
        <div className="grid grid-cols-3 gap-3 rounded-lg border p-4 text-center">
          <div>
            <p className="text-2xl font-bold">{summary.today_minutes}</p>
            <p className="text-xs text-muted-foreground">今日浸泡（分钟）</p>
          </div>
          <div>
            <p className="text-2xl font-bold">{summary.streak_days}</p>
            <p className="text-xs text-muted-foreground">连续天数</p>
          </div>
          <div>
            <p className="text-2xl font-bold">{Math.round(summary.total_seconds / 60)}</p>
            <p className="text-xs text-muted-foreground">累计（分钟）</p>
          </div>
        </div>
      )}
    </div>
  );
}
