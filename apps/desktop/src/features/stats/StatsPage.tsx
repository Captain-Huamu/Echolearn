/** 统计页：今日进度 + 连续打卡 + 趋势折线图 + 打卡热力图 + 易错词排行（recharts）。 */

import { Flame, Target } from "lucide-react";
import { useEffect, useState } from "react";
import { ErrorBanner } from "@/components/ErrorBanner";
import {
  Bar,
  BarChart,
  CartesianGrid,
  Line,
  LineChart,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import { fetchStatsOverview, type StatsOverview } from "@/lib/api/stats";
import { toast } from "@/stores/toast";

/** 打卡热力图：近 12 周（84 天），按句数分档着色。 */
function Heatmap({ trend }: { trend: StatsOverview["trend"] }) {
  const days = trend.slice(-84);
  const colorOf = (sentences: number): string => {
    if (sentences === 0) return "bg-muted";
    if (sentences < 5) return "bg-green-900";
    if (sentences < 15) return "bg-green-700";
    if (sentences < 30) return "bg-green-500";
    return "bg-green-300";
  };
  return (
    <div>
      <div
        className="grid gap-1"
        style={{ gridTemplateRows: "repeat(7, 1fr)", gridAutoFlow: "column" }}
      >
        {days.map((d) => (
          <div
            key={d.date}
            className={`h-3 w-3 rounded-sm ${colorOf(d.sentences)}`}
            title={`${d.date}：${d.sentences} 句 / ${d.minutes} 分钟`}
          />
        ))}
      </div>
      <div className="mt-2 flex items-center gap-1 text-xs text-muted-foreground">
        少
        <span className="h-3 w-3 rounded-sm bg-muted" />
        <span className="h-3 w-3 rounded-sm bg-green-900" />
        <span className="h-3 w-3 rounded-sm bg-green-700" />
        <span className="h-3 w-3 rounded-sm bg-green-500" />
        <span className="h-3 w-3 rounded-sm bg-green-300" />
        多
      </div>
    </div>
  );
}

export function StatsPage() {
  const [data, setData] = useState<StatsOverview | null>(null);
  const [loadError, setLoadError] = useState("");
  const [days, setDays] = useState(30);

  const load = () => {
    setLoadError("");
    fetchStatsOverview(days)
      .then((res) => {
        setData(res);
        // 当天首次达标时鼓励（localStorage 每天只提示一次）
        const t = res.today;
        const flagKey = `echolearn-goal-toast-${new Date().toISOString().slice(0, 10)}`;
        if (
          (t.sentences_done || t.minutes_done) &&
          !localStorage.getItem(flagKey)
        ) {
          localStorage.setItem(flagKey, "1");
          toast.info("🎉 今日目标已达成，太棒了！");
        }
      })
      .catch((err: Error) => {
        setData(null);
        setLoadError(err.message);
        toast.error(err.message);
      });
  };

  useEffect(() => {
    load();
  }, [days]);

  if (loadError) {
    return <ErrorBanner message={loadError} onRetry={load} />;
  }

  if (!data) {
    // 骨架屏
    return (
      <div className="space-y-4">
        <div className="h-8 w-40 animate-pulse rounded bg-muted" />
        <div className="grid grid-cols-3 gap-4">
          {[0, 1, 2].map((i) => (
            <div key={i} className="h-24 animate-pulse rounded-lg bg-muted" />
          ))}
        </div>
        <div className="h-64 animate-pulse rounded-lg bg-muted" />
      </div>
    );
  }

  const t = data.today;
  const sentencePct = Math.min(100, (t.sentences / Math.max(1, t.goal_sentences)) * 100);
  const minutePct = Math.min(100, (t.minutes / Math.max(1, t.goal_minutes)) * 100);

  return (
    <div className="space-y-6">
      <div className="flex items-center gap-3">
        <h2 className="text-xl font-bold">学习统计</h2>
        <select
          className="h-8 rounded-md border border-input bg-background px-2 text-sm"
          value={days}
          onChange={(e) => setDays(Number(e.target.value))}
        >
          <option value={14}>近 14 天</option>
          <option value={30}>近 30 天</option>
          <option value={90}>近 90 天</option>
        </select>
      </div>

      {/* 今日目标 + 连续打卡 */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="rounded-lg border p-4">
          <p className="flex items-center gap-1 text-sm text-muted-foreground">
            <Target className="h-4 w-4" /> 今日目标
          </p>
          <div className="mt-2 space-y-2 text-sm">
            <div>
              <div className="mb-1 flex justify-between">
                <span>句数</span>
                <span>{t.sentences}/{t.goal_sentences}</span>
              </div>
              <div className="h-2 overflow-hidden rounded-full bg-secondary">
                <div className="h-full bg-green-500 transition-all" style={{ width: `${sentencePct}%` }} />
              </div>
            </div>
            <div>
              <div className="mb-1 flex justify-between">
                <span>时长</span>
                <span>{t.minutes}/{t.goal_minutes} 分钟</span>
              </div>
              <div className="h-2 overflow-hidden rounded-full bg-secondary">
                <div className="h-full bg-blue-500 transition-all" style={{ width: `${minutePct}%` }} />
              </div>
            </div>
          </div>
        </div>
        <div className="rounded-lg border p-4">
          <p className="flex items-center gap-1 text-sm text-muted-foreground">
            <Flame className="h-4 w-4 text-orange-500" /> 连续打卡
          </p>
          <p className="mt-2 text-3xl font-bold">{data.streak_days} 天</p>
        </div>
        <div className="rounded-lg border p-4">
          <p className="text-sm text-muted-foreground">近 {data.days} 天合计</p>
          <p className="mt-2 text-2xl font-bold">{data.total_sentences} 句</p>
          <p className="text-sm text-muted-foreground">{data.total_minutes} 分钟</p>
        </div>
      </div>

      {/* 平均分趋势 */}
      <div className="rounded-lg border p-4">
        <h3 className="mb-3 text-sm font-semibold">平均分趋势</h3>
        <ResponsiveContainer width="100%" height={220}>
          <LineChart data={data.trend}>
            <CartesianGrid strokeDasharray="3 3" opacity={0.3} />
            <XAxis dataKey="date" tick={{ fontSize: 10 }} tickFormatter={(d: string) => d.slice(5)} />
            <YAxis domain={[0, 100]} tick={{ fontSize: 10 }} />
            <Tooltip />
            <Line type="monotone" dataKey="avg_score" name="平均分" stroke="#4ade80" dot={false} connectNulls />
          </LineChart>
        </ResponsiveContainer>
      </div>

      {/* 每日句数柱状图 */}
      <div className="rounded-lg border p-4">
        <h3 className="mb-3 text-sm font-semibold">每日听写句数 / 时长</h3>
        <ResponsiveContainer width="100%" height={200}>
          <BarChart data={data.trend}>
            <CartesianGrid strokeDasharray="3 3" opacity={0.3} />
            <XAxis dataKey="date" tick={{ fontSize: 10 }} tickFormatter={(d: string) => d.slice(5)} />
            <YAxis tick={{ fontSize: 10 }} />
            <Tooltip />
            <Bar dataKey="sentences" name="句数" fill="#60a5fa" />
            <Bar dataKey="minutes" name="分钟" fill="#f59e0b" />
          </BarChart>
        </ResponsiveContainer>
      </div>

      {/* 打卡热力图 + 易错词 */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <div className="rounded-lg border p-4">
          <h3 className="mb-3 text-sm font-semibold">打卡日历（近 12 周）</h3>
          <Heatmap trend={data.trend} />
        </div>
        <div className="rounded-lg border p-4">
          <h3 className="mb-3 text-sm font-semibold">易错词排行</h3>
          {data.top_wrong_words.length === 0 ? (
            <p className="text-sm text-muted-foreground">暂无错词记录</p>
          ) : (
            <ul className="space-y-1">
              {data.top_wrong_words.map((w, i) => (
                <li key={w.word} className="flex items-center gap-2 text-sm">
                  <span className="w-5 text-muted-foreground">{i + 1}.</span>
                  <span className="font-mono">{w.word}</span>
                  <span className="ml-auto text-muted-foreground">错 {w.count} 次</span>
                </li>
              ))}
            </ul>
          )}
        </div>
      </div>
    </div>
  );
}
