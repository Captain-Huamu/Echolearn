/** 生词本页：列表（音标/释义/出处例句/掌握程度）、搜索、删除、导出；归类靠子生词本徽章。 */

import { BookOpenText, BookPlus, Download, Pencil, PlayCircle, Search, Star, Trash2, Volume2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { EmptyState } from "@/components/EmptyState";
import { ErrorBanner } from "@/components/ErrorBanner";
import { ClickableSentence, speak } from "@/components/WordLookup";
import { API_BASE, withToken } from "@/lib/api/client";
import {
  addWordToBook,
  analyzeBook,
  assocSearch,
  createVocabBook,
  deleteVocabBook,
  deleteWord,
  fetchBookAnalysis,
  fetchVocabBooks,
  fetchVocabulary,
  favoriteCustomScene,
  unfavoriteScene,
  generateBookScenes,
  generateCustomScenes,
  generateGroupScenes,
  importImageConfirm,
  importImagePreview,
  lookupWord,
  renameVocabBook,
  vocabularyExportUrl,
  type AssocSuggestion,
  type BookAnalysisResult,
  type ImportPreviewItem,
  type VocabularyEntry,
  type VocabBook,
} from "@/lib/api/learning";
import { useTasksStore } from "@/stores/tasks";
import { toast } from "@/stores/toast";

/** 掌握程度颜色 */
const MASTERY_VARIANT: Record<string, "success" | "secondary" | "muted"> = {
  熟练: "success",
  学习中: "secondary",
  新词: "muted",
};

/** 分析组类型 → 标签/颜色（分析区与场景来源标签共用） */
const GROUP_TYPES = [
  ["similar_spelling", "🔤 拼写相近", "bg-blue-500/10 text-blue-500"],
  ["similar_meaning", "≈ 同义易混", "bg-green-500/10 text-green-500"],
  ["related", "🔗 主题关联", "bg-violet-500/10 text-violet-500"],
] as const;

/** 联想搜索关系 → 标签 */
const ASSOC_LABELS: Record<AssocSuggestion["relation"], string> = {
  synonym: "同义",
  antonym: "反义",
  similar_form: "形近",
  related: "主题",
  root: "词根",
};

type BookSection = "words" | "analysis" | "scenes" | "custom" | "favorites";

/** 场景卡片（全量场景与自定义场景共用同一格式）：头部 词+类型+组号 → 英文 → 中译 → 点拨 */
function SceneCard({
  sc,
  groupType,
  groupMap,
  query,
  wordMates,
}: {
  sc: { kind?: "sentence" | "passage"; words: string[]; sentence_en: string; sentence_zh: string; tip: string; group_id?: string; group_ids?: string[]; word_analysis?: Record<string, string>; phrases?: { phrase: string; meaning: string; related: string }[] };
  groupType: string | null;
  /** gid → type：聚合场景（group_ids）按覆盖组逐个标注类型 */
  groupMap?: Map<string, string>;
  query?: string;
  /** word(lower) → 同组其它词：点击单词时展示该词及同组词的场景解析 */
  wordMates?: Map<string, string[]>;
}) {
  const q = (query ?? "").trim().toLowerCase();
  const gids = sc.group_ids ?? (sc.group_id ? [sc.group_id] : []);
  const [selectedWord, setSelectedWord] = useState<string | null>(null);
  const mates = selectedWord ? (wordMates?.get(selectedWord.toLowerCase()) ?? []) : [];
  const waLower: Record<string, string> = {};
  for (const [k, v] of Object.entries(sc.word_analysis ?? {})) waLower[k.toLowerCase()] = v;
  const groupParts = selectedWord
    ? [selectedWord.toLowerCase(), ...mates]
        .filter((w) => waLower[w])
        .map((w) => ({ word: w, analysis: waLower[w] }))
    : [];
  return (
    <article className="rounded-xl border bg-card p-4 text-sm shadow-sm">
      <div className="mb-2 flex flex-wrap items-center gap-1.5">
        {sc.words.map((w) => (
          <Badge key={w} variant="secondary"
            className={q && w.toLowerCase().includes(q) ? "border-primary ring-1 ring-primary/40" : ""}>
            {w}
          </Badge>
        ))}
        {gids.map((gid) => {
          const type = groupMap?.get(gid) ?? groupType;
          const [, label, color] = GROUP_TYPES.find(([t]) => t === type) ?? [];
          return (
            <span key={gid} className={`flex items-center gap-1 rounded-md border px-2 py-0.5 text-xs font-semibold ${color ?? "text-muted-foreground"}`}>
              {label && <span>{label}</span>}
              <span className="font-normal text-muted-foreground">{gid}</span>
            </span>
          );
        })}
        {!gids.length && groupType && (() => {
          const [, label, color] = GROUP_TYPES.find(([t]) => t === groupType) ?? [];
          return label ? (
            <span className={`rounded-md border px-2 py-0.5 text-xs font-semibold ${color}`}>
              {label}
            </span>
          ) : null;
        })()}
        {sc.kind === "passage" && (
          <Badge variant="outline" className="border-violet-500/50 text-violet-500">段落场景</Badge>
        )}
      </div>
      <p className={sc.kind === "passage" ? "leading-7" : "leading-6"}>
        <ClickableSentence text={sc.sentence_en} onWordClick={(w) => setSelectedWord(w)} />
      </p>
      <p
        className="mt-3 border-t pt-3 text-sm leading-6 text-muted-foreground"
        dangerouslySetInnerHTML={{ __html: sc.sentence_zh.replace(/\*\*(.+?)\*\*/g, "<strong class=\"text-primary\">$1</strong>") }}
      />
      <div className="mt-3 rounded-md bg-violet-500/10 p-2 text-xs leading-5 text-violet-500">
        {selectedWord ? (
          <>
            {groupParts.length > 0 ? (
              <ul className="space-y-1">
                {groupParts.map((p) => (
                  <li key={p.word}>
                    💡 <span className="font-semibold">{p.word}</span>：{p.analysis}
                  </li>
                ))}
              </ul>
            ) : (
              <>
                <p>
                  💡 <span className="font-semibold">{selectedWord}</span>
                  {mates.length ? `（同组：${mates.join("、")}）` : ""}
                </p>
                <p className="mt-1">📖 场景解析：{sc.tip}</p>
              </>
            )}
            <button
              type="button"
              className="mt-1 text-[0.65rem] opacity-80 hover:underline"
              onClick={() => setSelectedWord(null)}
            >
              收起 · 恢复整句点拨
            </button>
          </>
        ) : (
          <p>💡 {sc.tip}</p>
        )}
      </div>
      {/* 词组 / 固定搭配（3c 词组含量）：绿色区块列出，related 点明与目标词的近义对比 */}
      {sc.phrases && sc.phrases.length > 0 && (
        <div className="mt-2 rounded-md bg-emerald-500/10 p-2 text-xs leading-5">
          <p className="font-medium text-emerald-500">词组 / 固定搭配</p>
          <ul className="mt-1 space-y-0.5">
            {sc.phrases.map((p, i) => (
              <li key={i} className="text-emerald-400">
                <span className="font-semibold">{p.phrase}</span>
                {p.meaning && <span className="text-muted-foreground">：{p.meaning}</span>}
                {p.related && <span className="text-amber-500">（{p.related}）</span>}
              </li>
            ))}
          </ul>
        </div>
      )}
    </article>
  );
}

/** 本子工具面板（模块 B/C）：按子视图展示导入图片、词汇分析或单词场景。 */
function BookToolsPanel({
  bookId,
  section,
  onChanged,
  enrichState = {},
  vocabVersion = 0,
}: {
  bookId: number;
  section: BookSection;
  onChanged: () => void;
  /** 页面级释义补齐状态（词块「获取失败」标记用） */
  enrichState?: Record<number, string>;
  /** 词表刷新信号（补齐成功后递增，面板据此重拉词表） */
  vocabVersion?: number;
}) {
  const [analysis, setAnalysis] = useState<BookAnalysisResult | null>(null);
  const [preview, setPreview] = useState<ImportPreviewItem[] | null>(null);
  const [checked, setChecked] = useState<Set<number>>(new Set());
  const [aiReview, setAiReview] = useState(true);
  // 识别模式：local=两列解析（免费）/ llm=任意布局 LLM 抽取
  const [ocrMode, setOcrMode] = useState<"local" | "llm">("local");
  const [busy, setBusy] = useState<string | null>(null);
  // 场景类型筛选（3a）+ 分析/场景区按组搜索（3e）
  const [sceneType, setSceneType] = useState<string | null>(null);
  const [searchQ, setSearchQ] = useState("");
  // 自定义场景（3c）：组数 / 类型配比（默认 同义40·主题40·拼写20）/ 必含组
  // 组数/词组含量用字符串状态，避免数字输入框在清空时被 || 1 拉回、无法自由输入
  const [customCountStr, setCustomCountStr] = useState("6");
  const [customRatios, setCustomRatios] = useState<Record<string, number>>({
    similar_meaning: 40,
    related: 40,
    similar_spelling: 20,
  });
  const [customRequired, setCustomRequired] = useState<Set<string>>(new Set());
  const [requiredOpen, setRequiredOpen] = useState(false);
  // 3c：词组/固定搭配含量（0 = 不引入）
  const [customPhraseCountStr, setCustomPhraseCountStr] = useState("0");
  // 派生的数值（供提交/比较/显示用，输入框本身用字符串）
  const customCount = Math.max(1, Math.min(60, Number(customCountStr) || 1));
  const customPhraseCount = Math.max(0, Math.min(20, Number(customPhraseCountStr) || 0));
  const fileRef = useRef<HTMLInputElement>(null);
  const tasks = useTasksStore((s) => s.tasks);
  const watchRef = useRef<string | null>(null);
  const analysisSeq = useRef(0);
  // 词表映射：词 → 词条（分析组词块释义 / 详情层用）
  const [vocabMap, setVocabMap] = useState<Map<string, VocabularyEntry>>(new Map());
  const [detailWord, setDetailWord] = useState<string | null>(null);

  // 快速切换本子时只接受最后一次分析结果，避免旧响应覆盖新本子
  const loadAnalysis = useCallback(() => {
    const seq = ++analysisSeq.current;
    fetchBookAnalysis(bookId)
      .then((res) => {
        if (seq === analysisSeq.current) setAnalysis(res);
      })
      .catch(() => {
        if (seq === analysisSeq.current) setAnalysis(null);
      });
  }, [bookId]);

  useEffect(loadAnalysis, [loadAnalysis]);

  // 词表：按本子拉取全部词条建 Map；换本/补齐刷新/卸载时丢弃旧结果
  useEffect(() => {
    let cancelled = false;
    fetchVocabulary("", "", bookId)
      .then((list) => {
        if (!cancelled) setVocabMap(new Map(list.map((w) => [w.word, w])));
      })
      .catch(() => {
        if (!cancelled) setVocabMap(new Map());
      });
    return () => {
      cancelled = true;
    };
  }, [bookId, vocabVersion]);

  // 分析/场景任务完成监听 → 刷新结果
  useEffect(() => {
    if (!watchRef.current) return;
    const t = tasks.find((x) => x.id === watchRef.current);
    if (t?.status === "succeeded") {
      watchRef.current = null;
      setBusy(null);
      loadAnalysis();
      onChanged();
      toast.info("已完成");
    } else if (t?.status === "failed") {
      watchRef.current = null;
      setBusy(null);
      toast.error(t.error ?? "任务失败");
    }
  }, [tasks, loadAnalysis, onChanged]);

  const onPickImage = async (f: File) => {
    setBusy("ocr");
    setPreview(null);
    try {
      const res = await importImagePreview(bookId, f, aiReview, ocrMode);
      setPreview(res.items);
      setChecked(new Set(res.items.map((_, i) => i)));
      if (res.ai_review_error) toast.error(res.ai_review_error);
      if (!res.items.length) toast.error("未识别到词条（可换更清晰的图片）");
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setBusy(null);
    }
  };

  const confirmImport = async () => {
    if (!preview) return;
    const items = preview.filter((_, i) => checked.has(i));
    try {
      const res = await importImageConfirm(bookId, items);
      toast.info(`导入完成：新增 ${res.added} 词，重复 ${res.duplicates} 词`);
      setPreview(null);
      onChanged();
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  const applyAiSuggestions = () => {
    setPreview((prev) => prev?.map((item) =>
      item.ai_suspicious && item.ai_suggestion
        ? { ...item, word: item.ai_suggestion, ai_suspicious: false }
        : item
    ) ?? null);
  };

  const runTask = async (kind: "analyze" | "scenes") => {
    setBusy(kind);
    try {
      const res = kind === "analyze" ? await analyzeBook(bookId) : await generateBookScenes(bookId);
      watchRef.current = res.task_id;
      toast.info("任务已创建，进度见任务中心");
    } catch (err) {
      setBusy(null);
      toast.error((err as Error).message);
    }
  };

  /** 3b：组卡片按钮 —— 只为该组 id 生成场景并追加 */
  const runGroupScenes = async (groupId: string) => {
    setBusy(`group:${groupId}`);
    try {
      const res = await generateGroupScenes(bookId, [groupId]);
      watchRef.current = res.task_id;
      toast.info("场景造句任务已创建，进度见任务中心");
    } catch (err) {
      setBusy(null);
      toast.error((err as Error).message);
    }
  };

  const groups = analysis?.analysis
    ? [...analysis.analysis.spelling, ...analysis.analysis.llm]
    : [];
  const scenes = analysis?.scenes ?? [];
  // gid → type：聚合场景按覆盖组逐个标注类型（3c）
  const groupTypeMap = new Map(
    groups.filter((g) => g.id).map((g) => [g.id!, g.type])
  );
  // word(lower) → 同组其它词：灯泡提示按点击词展示同组词场景解析
  const wordMates = new Map<string, string[]>();
  for (const g of groups) {
    const ws = (g.words ?? []).map((w) => w.toLowerCase());
    for (const w of ws) {
      wordMates.set(w, ws.filter((x) => x !== w));
    }
  }

  /** 场景来源组：sc.words 与该类型任一组词有交集即命中一次 */
  const sourceLabels = (words: string[]) =>
    GROUP_TYPES.filter(([type]) =>
      groups.some((g) => g.type === type && g.words.some((w) => words.includes(w)))
    );

  /** 场景类型归属：优先 group_id，旧场景退回按词重叠度推断 */
  const sceneTypes = (sc: (typeof scenes)[number]): string[] => {
    if (sc.group_id) {
      const g = groups.find((x) => x.id === sc.group_id);
      if (g) return [g.type];
    }
    return sourceLabels(sc.words).map(([type]) => type);
  };

  // 3a：场景类型筛选 + 3e：按组搜索（组内任一词命中即整组/整场景露出）
  const q = searchQ.trim().toLowerCase();
  const matchedGroups = q
    ? groups.filter((g) => g.words.some((w) => w.toLowerCase().includes(q)))
    : groups;
  const filteredScenes = scenes.filter((sc) => {
    if (sceneType === "passage") {
      if (sc.kind !== "passage") return false;
    } else if (sceneType && !sceneTypes(sc).includes(sceneType)) {
      return false;
    }
    return !q || sc.words.some((w) => w.toLowerCase().includes(q));
  });

  // 3c：自定义场景表单派生值
  const custom = analysis?.custom_scenes ?? null;
  const ratioSum = Object.values(customRatios).reduce((a, b) => a + b, 0);
  // 聚合场景覆盖缺口：LLM 未用其词的组如实露出（必含组缺口单独提示）
  const customUncovered = custom?.coverage?.uncovered_group_ids ?? [];
  const customRequiredUncovered = custom?.coverage?.required_uncovered ?? [];

  /** 3c：生成自定义场景 */
  const runCustomScenes = async () => {
    const ratios = Object.fromEntries(
      Object.entries(customRatios).filter(([, v]) => v > 0)
    );
    if (Object.values(ratios).reduce((a, b) => a + b, 0) !== 100) {
      toast.error("组类型配比合计必须为 100");
      return;
    }
    setBusy("custom");
    try {
      const res = await generateCustomScenes(bookId, {
        group_count: customCount,
        ratios,
        required_group_ids: [...customRequired],
        phrase_count: customPhraseCount,
      });
      watchRef.current = res.task_id;
      toast.info("自定义场景任务已创建，进度见任务中心");
    } catch (err) {
      setBusy(null);
      toast.error((err as Error).message);
    }
  };

  // 收藏（3c 收藏）：收藏当前自定义场景 / 取消收藏
  const [favoriting, setFavoriting] = useState(false);
  const favorites = analysis?.favorites ?? [];

  const handleFavorite = async () => {
    setFavoriting(true);
    try {
      const res = await favoriteCustomScene(bookId);
      toast.info(res.favorited ? "已收藏该场景" : "该场景已收藏过");
      loadAnalysis();
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setFavoriting(false);
    }
  };

  const handleUnfavorite = async (index: number) => {
    try {
      await unfavoriteScene(bookId, index);
      loadAnalysis();
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  /** 词块释义：优先词表 meaning，其次首个义项，都没有则提示待获取 */
  const firstMeaning = (word: string) => {
    const e = vocabMap.get(word);
    return e?.meaning ?? e?.meanings?.[0]?.meaning ?? "释义待获取";
  };

  /** 词块释义展示：补齐失败的词明确标「获取失败」（琥珀色），区别于从未尝试的「待获取」 */
  const chipMeaning = (word: string): { text: string; failed: boolean } => {
    const e = vocabMap.get(word);
    const failed = !!e && !e.meaning && !(e.meanings?.length) && enrichState[e.id] === "failed";
    return { text: failed ? "释义获取失败" : firstMeaning(word), failed };
  };

  /** 未覆盖组：把组 id（如 g125）换成组内单词 + 释义，让提示一目了然 */
  const groupContent = (id: string) => {
    const g = groups.find((x) => x.id === id);
    if (!g) return id;
    return g.words
      .map((w) => {
        const m = firstMeaning(w);
        return m && m !== "释义待获取" ? `${w}（${m}）` : w;
      })
      .join("、");
  };

  return (
    <div className="space-y-3 rounded-lg border p-3 text-sm">
      <div className="flex flex-wrap items-center gap-2">
        <span className="font-medium">本子工具</span>
        {section === "words" && (
          <>
            <Button size="sm" variant="outline" disabled={busy !== null}
              onClick={() => fileRef.current?.click()}>
              {busy === "ocr" ? "识别中…" : "导入图片"}
            </Button>
            <label className="flex items-center gap-1 text-xs text-muted-foreground">
              <input
                type="checkbox"
                checked={aiReview}
                onChange={(e) => setAiReview(e.target.checked)}
              />
              AI 校验识别结果
            </label>
            <label
              className="flex items-center gap-1 text-xs text-muted-foreground"
              title="非两列词表（词典、上下排版、照片等）勾选此项，走 LLM 抽取"
            >
              <input
                type="checkbox"
                checked={ocrMode === "llm"}
                onChange={(e) => setOcrMode(e.target.checked ? "llm" : "local")}
              />
              AI 识别（任意布局）
            </label>
          </>
        )}
        <input ref={fileRef} type="file" accept="image/*" className="hidden"
          onChange={(e) => {
            const f = e.target.files?.[0];
            if (f) onPickImage(f);
            e.target.value = "";
          }} />
        {section === "analysis" && (
          <Button size="sm" variant="outline" disabled={busy !== null}
            onClick={() => runTask("analyze")}>
            {busy === "analyze" ? "分析中…" : "词汇分析"}
          </Button>
        )}
        {section === "scenes" && (
          <Button size="sm" variant="outline" disabled={busy !== null || !groups.length}
            title={groups.length ? "" : "先做词汇分析"}
            onClick={() => runTask("scenes")}>
            {busy === "scenes" ? "生成中…" : "单词场景"}
          </Button>
        )}
        {analysis?.analyzed_at && (
          <span className="text-xs text-muted-foreground">
            上次分析：{analysis.analyzed_at.slice(0, 16).replace("T", " ")}
          </span>
        )}
      </div>

      {/* OCR 预览：可勾选编辑后确认导入 */}
      {section === "words" && preview && (
        <div className="space-y-2 rounded-md border border-dashed p-2">
          <p className="text-xs text-muted-foreground">
            识别到 {preview.length} 条（红色=AI 疑似误识，黄色=低置信度建议核对）
          </p>
          <ul className="max-h-48 space-y-1 overflow-y-auto">
            {preview.map((it, i) => (
              <li key={i} className="flex items-center gap-2 text-xs">
                <input type="checkbox" checked={checked.has(i)}
                  onChange={() => setChecked((s) => {
                    const n = new Set(s);
                    if (n.has(i)) n.delete(i); else n.add(i);
                    return n;
                  })} />
                <span className={it.ai_suspicious ? "font-medium text-red-500" : it.low_confidence ? "text-amber-500" : ""}>
                  {it.word}
                </span>
                <span className="text-muted-foreground">{it.meaning}</span>
                <span className="text-muted-foreground">{Math.round(it.confidence * 100)}%</span>
                {it.ai_suspicious && (
                  <span className="text-red-500" title={it.ai_reason}>
                    → {it.ai_suggestion || "待人工确认"}
                  </span>
                )}
              </li>
            ))}
          </ul>
          <div className="flex gap-2">
            <Button size="sm" onClick={confirmImport} disabled={!checked.size}>确认导入（{checked.size}）</Button>
            <Button
              size="sm"
              variant="outline"
              onClick={applyAiSuggestions}
              disabled={!preview.some((it) => it.ai_suspicious && it.ai_suggestion)}
            >
              采纳 AI 修正
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setPreview(null)}>取消</Button>
          </div>
        </div>
      )}

      {/* 分析结果：按类型分组卡片（支持按组搜索：组内任一词命中即整组露出） */}
      {section === "analysis" && groups.length > 0 && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-2">
            <p className="text-xs font-medium text-muted-foreground">词组分析（{groups.length} 组）</p>
            <div className="relative w-56">
              <Search className="absolute left-2 top-1.5 h-3.5 w-3.5 text-muted-foreground" />
              <Input
                className="h-7 pl-7 text-xs"
                placeholder="搜索词组（命中词所在整组露出）…"
                value={searchQ}
                onChange={(e) => setSearchQ(e.target.value)}
              />
            </div>
            {q && (
              <span className="text-xs text-muted-foreground">
                命中 {matchedGroups.length} 组
              </span>
            )}
          </div>
          {matchedGroups.length === 0 ? (
            <p className="rounded-md bg-muted/40 p-3 text-xs text-muted-foreground">没有词组包含「{searchQ}」</p>
          ) : (
            <div className="grid gap-2 lg:grid-cols-3">
              {GROUP_TYPES.map(([type, label, color]) => {
                const typed = matchedGroups.filter((g) => g.type === type);
                if (!typed.length) return null;
                return (
                  <section key={type} className="rounded-lg border bg-muted/30 p-3">
                    <h4 className={`mb-2 text-xs font-semibold ${color}`}>{label}（{typed.length}）</h4>
                    <div className="space-y-2">
                      {typed.map((g, i) => (
                        <div key={i} className="rounded-md bg-background p-2 text-xs shadow-sm" title={g.note}>
                          <div className="flex flex-wrap gap-1.5">
                            {g.words.map((word) => {
                              const cm = chipMeaning(word);
                              return (
                              <button
                                key={word}
                                type="button"
                                onClick={() => setDetailWord(word)}
                                className={`max-w-36 rounded-md border bg-muted/40 px-2 py-1 text-left shadow-sm transition-colors hover:bg-accent ${q && word.toLowerCase().includes(q) ? "border-primary ring-1 ring-primary/40" : ""}`}
                                title={`${word}：${cm.text}`}
                              >
                                <span className="block font-medium">{word}</span>
                                <span className={`block truncate text-[0.65rem] leading-4 ${cm.failed ? "text-amber-500" : "text-muted-foreground"}`}>
                                  {cm.text}
                                </span>
                              </button>
                              );
                            })}
                          </div>
                          <p className="mt-1 leading-relaxed text-muted-foreground">{g.note}</p>
                          {/* 3b：按组场景造句（组 id 由增量/重分析后稳定提供） */}
                          <div className="mt-1.5 flex items-center justify-between gap-2">
                            {g.id ? (
                              <span className="text-[0.65rem] text-muted-foreground">{g.id}</span>
                            ) : (
                              <span className="text-[0.65rem] text-muted-foreground" title="重新运行词汇分析后获得组编号">
                                组编号待生成
                              </span>
                            )}
                            <Button
                              size="sm"
                              variant="outline"
                              className="h-6 px-2 text-xs"
                              disabled={busy !== null || !g.id}
                              title={g.id ? `为组 ${g.id} 生成场景并追加` : "先重新运行词汇分析以获得组编号"}
                              onClick={() => g.id && runGroupScenes(g.id)}
                            >
                              {busy === `group:${g.id}` ? "生成中…" : "场景造句"}
                            </Button>
                          </div>
                        </div>
                      ))}
                    </div>
                  </section>
                );
              })}
            </div>
          )}
        </div>
      )}

      {/* 场景卡片：单栏行式，自上而下 头部（目标词+来源组）→ 英文 → 中译 → 点拨
          3a：按类型/标签筛选；3e：搜索（命中词所在场景整条露出） */}
      {section === "scenes" && scenes.length > 0 && (
        <div className="space-y-2">
          <div className="flex flex-wrap items-center gap-1.5">
            <p className="mr-1 text-xs font-medium text-muted-foreground">单词场景（{filteredScenes.length}/{scenes.length}）</p>
            <button
              type="button"
              className={`rounded-full border px-2.5 py-0.5 text-xs ${sceneType === null ? "border-primary bg-primary/10 text-primary" : "hover:bg-accent"}`}
              onClick={() => setSceneType(null)}
            >
              全部（{scenes.length}）
            </button>
            {GROUP_TYPES.map(([type, label]) => {
              const count = scenes.filter((sc) => sceneTypes(sc).includes(type)).length;
              if (!count) return null;
              return (
                <button
                  key={type}
                  type="button"
                  className={`rounded-full border px-2.5 py-0.5 text-xs ${sceneType === type ? "border-primary bg-primary/10 text-primary" : "hover:bg-accent"}`}
                  onClick={() => setSceneType(sceneType === type ? null : type)}
                >
                  {label}（{count}）
                </button>
              );
            })}
            {scenes.some((sc) => sc.kind === "passage") && (
              <button
                type="button"
                className={`rounded-full border px-2.5 py-0.5 text-xs ${sceneType === "passage" ? "border-primary bg-primary/10 text-primary" : "hover:bg-accent"}`}
                onClick={() => setSceneType(sceneType === "passage" ? null : "passage")}
              >
                📖 段落场景（{scenes.filter((sc) => sc.kind === "passage").length}）
              </button>
            )}
            <div className="relative ml-auto w-48">
              <Search className="absolute left-2 top-1.5 h-3.5 w-3.5 text-muted-foreground" />
              <Input
                className="h-7 pl-7 text-xs"
                placeholder="搜索场景单词…"
                value={searchQ}
                onChange={(e) => setSearchQ(e.target.value)}
              />
            </div>
          </div>
          {filteredScenes.length === 0 ? (
            <p className="rounded-md bg-muted/40 p-3 text-xs text-muted-foreground">
              没有匹配的场景（类型筛选：{sceneType ?? "全部"}；搜索：{q || "无"}）
            </p>
          ) : (
          <div className="flex flex-col gap-3">
            {filteredScenes.map((sc, i) => (
              <SceneCard key={i} sc={sc} groupType={sceneTypes(sc)[0] ?? null} query={q} wordMates={wordMates} />
            ))}
          </div>
          )}
        </div>
      )}

      {/* 自定义场景（3c）：组数+类型配比+必含组表单；结果与全量场景同卡片格式 */}
      {section === "custom" && (
        <div className="space-y-3">
          {!groups.length ? (
            <p className="rounded-md bg-muted/40 p-3 text-xs text-muted-foreground">
              先做「词汇分析」才有组可选（本工具上方按钮）。
            </p>
          ) : (
            <form
              className="space-y-2 rounded-lg border p-3 text-xs"
              onSubmit={(e) => { e.preventDefault(); runCustomScenes(); }}
            >
              <div className="flex flex-wrap items-center gap-4">
                <label className="flex items-center gap-2">
                  组数
                  <Input
                    type="number"
                    min={1}
                    max={60}
                    className="h-7 w-16"
                    value={customCountStr}
                    onChange={(e) => setCustomCountStr(e.target.value)}
                  />
                  <span className="text-muted-foreground">（1~60，聚合为 1 个场景）</span>
                </label>
                <span className="text-muted-foreground">类型配比（合计须 100）：</span>
                {GROUP_TYPES.map(([type, label]) => (
                  <label key={type} className="flex items-center gap-1.5">
                    {label}
                    <Input
                      type="number"
                      min={0}
                      max={100}
                      className="h-7 w-14"
                      value={customRatios[type] ?? 0}
                      onChange={(e) =>
                        setCustomRatios((r) => ({
                          ...r,
                          [type]: Math.max(0, Math.min(100, Number(e.target.value) || 0)),
                        }))
                      }
                    />
                  </label>
                ))}
                <span className={ratioSum === 100 ? "font-medium text-green-500" : "font-medium text-amber-500"}>
                  合计 {ratioSum}{ratioSum === 100 ? " ✓" : "（须为 100）"}
                </span>
                <label className="flex items-center gap-2">
                  词组含量
                  <Input
                    type="number"
                    min={0}
                    max={20}
                    className="h-7 w-14"
                    value={customPhraseCountStr}
                    onChange={(e) => setCustomPhraseCountStr(e.target.value)}
                  />
                  <span className="text-muted-foreground">（0~20 个常用搭配/固定短语，编入场景）</span>
                </label>
              </div>
              <p className="text-muted-foreground">
                选中的组聚合进同一个场景（每组至少 1 个词出镜），比「每组一景」少得多；未覆盖的组会如实提示。
              </p>
              <div>
                <div className="mb-1 flex flex-wrap items-center gap-2">
                  <p className="text-muted-foreground">
                    必含组（可选，已选 {customRequired.size}/{customCount} 个）：
                  </p>
                  <button
                    type="button"
                    className="text-xs text-blue-400 hover:underline"
                    onClick={() => setRequiredOpen((o) => !o)}
                  >
                    {requiredOpen
                      ? "收起"
                      : `展开选择（${groups.filter((g) => g.id).length} 组，按类型聚合）`}
                  </button>
                </div>
                {requiredOpen && (
                  <div className="space-y-2">
                    {GROUP_TYPES.map(([type, label, color]) => {
                      const typed = groups.filter((g) => g.id && g.type === type);
                      if (!typed.length) return null;
                      return (
                        <div key={type}>
                          <p className={`mb-1 text-[0.65rem] font-semibold ${color}`}>
                            {label}（{typed.length}）
                          </p>
                          <div className="flex flex-wrap gap-1">
                            {typed.map((g) => (
                              <button
                                key={g.id}
                                type="button"
                                className={`rounded-full border px-2 py-0.5 ${
                                  customRequired.has(g.id!)
                                    ? "border-primary bg-primary/10 text-primary"
                                    : "hover:bg-accent"
                                }`}
                                title={g.words.join("、")}
                                onClick={() =>
                                  setCustomRequired((s) => {
                                    const n = new Set(s);
                                    if (n.has(g.id!)) n.delete(g.id!);
                                    else n.add(g.id!);
                                    return n;
                                  })
                                }
                              >
                                {g.id} · {g.words[0]}
                              </button>
                            ))}
                          </div>
                        </div>
                      );
                    })}
                  </div>
                )}
              </div>
              <Button
                size="sm"
                type="submit"
                disabled={busy !== null || ratioSum !== 100 || customRequired.size > customCount}
                title={
                  customRequired.size > customCount
                    ? "必含组不能超过组数"
                    : ratioSum !== 100
                      ? "配比合计须为 100"
                      : undefined
                }
              >
                {busy === "custom" ? "生成中…" : "生成自定义场景"}
              </Button>
            </form>
          )}

          {custom && (
            <div className="space-y-2">
              <p className="text-xs text-muted-foreground">
                上次生成：{custom.generated_at?.replace("T", " ") ?? ""}
                {" · "}选组 {custom.config.group_ids.length} 个
                {" · "}必含 {custom.config.required_group_ids.join("、") || "无"}
                {" · "}聚合场景覆盖{" "}
                {custom.coverage?.covered_group_ids.length ?? 0}
                /{custom.config.group_ids.length} 组
              </p>
              {customUncovered.length > 0 && (
                <p className="text-xs text-amber-500">
                  ⚠️ 未覆盖组：{customUncovered.map(groupContent).join("；")}
                  {customRequiredUncovered.length > 0 &&
                    `（其中必含组：${customRequiredUncovered.map(groupContent).join("；")}）`}
                  {" —— LLM 未用其词，如实记录"}
                </p>
              )}
              {custom.scene && (
                <Button size="sm" variant="outline" onClick={handleFavorite} disabled={favoriting}>
                  <Star className="mr-1 h-3.5 w-3.5" />
                  {favoriting ? "收藏中…" : "收藏"}
                </Button>
              )}
              {custom.scene ? (
                <SceneCard sc={custom.scene} groupType={null} groupMap={groupTypeMap} wordMates={wordMates} />
              ) : (
                <p className="rounded-md bg-muted/40 p-3 text-xs text-muted-foreground">
                  本次没有合格场景（LLM 输出未通过校验）。
                </p>
              )}
            </div>
          )}
        </div>
      )}

      {/* 收藏的自定义场景（收藏标签页） */}
      {section === "favorites" && (
        <div className="space-y-2">
          <p className="text-xs font-medium text-muted-foreground">
            收藏的场景（{favorites.length}）
          </p>
          {favorites.length === 0 ? (
            <p className="rounded-md bg-muted/40 p-3 text-xs text-muted-foreground">
              还没有收藏的场景——在「自定义场景」里生成后点「收藏」即可在这里看到。
            </p>
          ) : (
            <div className="flex flex-col gap-3">
              {favorites.map((sc, i) => (
                <div key={i} className="relative">
                  <SceneCard sc={sc} groupType={null} groupMap={groupTypeMap} wordMates={wordMates} />
                  <button
                    type="button"
                    className="absolute right-2 top-2 rounded p-1 text-muted-foreground hover:text-red-500"
                    title="取消收藏"
                    onClick={() => handleUnfavorite(i)}
                  >
                    <Trash2 className="h-3.5 w-3.5" />
                  </button>
                </div>
              ))}
            </div>
          )}
        </div>
      )}

      {/* 词块详情层：单词 / 音标 / 朗读 / 全部义项 / 出处例句 */}
      <Dialog
        open={detailWord !== null}
        onClose={() => setDetailWord(null)}
        title={detailWord ?? ""}
        className="max-w-xl"
      >
        {detailWord !== null && (() => {
          const word = detailWord;
          const entry = vocabMap.get(word);
          return (
            <div className="space-y-3 text-sm">
              <div className="flex items-center gap-2">
                <span className="font-mono text-muted-foreground">{entry?.phonetic ?? "—"}</span>
                <Button size="sm" variant="outline" onClick={() => speak(word)}>
                  <Volume2 className="mr-1 h-4 w-4" />
                  朗读
                </Button>
              </div>
              {entry ? (
                <>
                  {entry.meanings.length > 0 ? (
                    <ul className="max-h-72 space-y-2 overflow-y-auto">
                      {entry.meanings.map((m, j) => (
                        <li key={j} className="rounded-md bg-muted/40 p-2 text-xs">
                          <p>
                            <span className="font-mono text-muted-foreground">{m.pos}</span>{" "}
                            {m.meaning}
                          </p>
                          {m.example && (
                            <p className="mt-1 italic text-muted-foreground">
                              {m.example}
                              {m.example_zh && <span className="not-italic">（{m.example_zh}）</span>}
                            </p>
                          )}
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="text-muted-foreground">{entry.meaning ?? "释义待获取"}</p>
                  )}
                  {entry.context && (
                    <p className="text-xs italic text-muted-foreground">例句：{entry.context}</p>
                  )}
                </>
              ) : (
                <p className="text-muted-foreground">释义待获取</p>
              )}
            </div>
          );
        })()}
      </Dialog>
    </div>
  );
}

export function VocabularyPage() {
  const [words, setWords] = useState<VocabularyEntry[]>([]);
  const [loadError, setLoadError] = useState("");
  const [q, setQ] = useState("");
  // 释义补齐状态：word_id → "loading" | "failed"
  const [enrichState, setEnrichState] = useState<Record<number, string>>({});
  // 词表版本号：补齐成功时递增，驱动分析面板重拉词表
  const [vocabVersion, setVocabVersion] = useState(0);
  // 子生词本（模块 A）：0 = 全部生词
  const [books, setBooks] = useState<VocabBook[]>([]);
  const [bookId, setBookId] = useState<number>(0);
  const [activeSection, setActiveSection] = useState<BookSection>("words");
  const [newBookName, setNewBookName] = useState("");
  const [renamingId, setRenamingId] = useState<number | null>(null);
  const [renameInput, setRenameInput] = useState("");
  // 联想搜索（3e）：Fable 从生词表挑关联词；q 变化即清空避免陈旧结果
  const [assoc, setAssoc] = useState<AssocSuggestion[] | null>(null);
  const [assocBusy, setAssocBusy] = useState(false);
  const loadSeq = useRef(0);

  // 只接受最后一次词表响应，避免连续切本时旧请求覆盖新状态
  const load = useCallback(() => {
    const seq = ++loadSeq.current;
    fetchVocabulary(q, "", bookId || undefined)
      .then((w) => {
        if (seq !== loadSeq.current) return;
        setWords(w);
        setLoadError("");
      })
      .catch((err: Error) => {
        if (seq !== loadSeq.current) return;
        setWords([]);
        setLoadError(err.message);
        toast.error(err.message);
      });
  }, [q, bookId]);

  const loadBooks = useCallback(() => {
    fetchVocabBooks().then(setBooks).catch(() => undefined);
  }, []);

  const selectBook = (id: number) => {
    setBookId(id);
    setActiveSection("words");
  };

  useEffect(() => {
    loadBooks();
  }, [loadBooks]);

  useEffect(() => {
    const t = setTimeout(load, 300); // 搜索防抖
    return () => clearTimeout(t);
  }, [load]);

  // 释义补齐：meaning 为空的词逐个后台查词（节流，一次一个，间隔 1s）；
  // 失败不躺平：按 30s/2min/5min 退避自动重试（本会话每词最多 3 次），
  // 超过预算仍失败才转被动（保持「获取失败」标记，可手动点重试，手动会重置重试预算）
  const enrichTries = useRef<Record<number, number>>({});
  const enrichNextAt = useRef<Record<number, number>>({});
  const [enrichTick, setEnrichTick] = useState(0);
  const ENRICH_BACKOFF_MS = [30_000, 120_000, 300_000];

  // 退避重试的心跳（30s 一次，到点的失败词会被重新纳入补齐）
  useEffect(() => {
    const timer = setInterval(() => setEnrichTick((t) => t + 1), 30_000);
    return () => clearInterval(timer);
  }, []);

  useEffect(() => {
    const now = Date.now();
    const missing = words.filter((w) => {
      if (w.meaning) return false;
      const st = enrichState[w.id];
      if (st === "loading") return false;
      if (st === "failed") {
        const tries = enrichTries.current[w.id] ?? 0;
        if (tries >= ENRICH_BACKOFF_MS.length) return false; // 预算用尽 → 转人工
        if (now < (enrichNextAt.current[w.id] ?? 0)) return false; // 退避中
      }
      return true;
    });
    if (!missing.length) return;
    let cancelled = false;
    const run = async () => {
      for (const w of missing) {
        if (cancelled) return;
        setEnrichState((s) => ({ ...s, [w.id]: "loading" }));
        try {
          // 批量补齐是 non-essential（项目 L）：额度进储备区即停
          await lookupWord(w.word, w.context_segment_id ?? undefined, true);
          setEnrichState((s) => ({ ...s, [w.id]: "ok" }));
          delete enrichTries.current[w.id];
          delete enrichNextAt.current[w.id];
        } catch {
          const tries = (enrichTries.current[w.id] ?? 0) + 1;
          enrichTries.current[w.id] = tries;
          enrichNextAt.current[w.id] =
            Date.now() + ENRICH_BACKOFF_MS[Math.min(tries - 1, ENRICH_BACKOFF_MS.length - 1)];
          setEnrichState((s) => ({ ...s, [w.id]: "failed" }));
        }
        await new Promise((r) => setTimeout(r, 1000)); // 节流
      }
      if (!cancelled) {
        load();
        setVocabVersion((v) => v + 1); // 通知分析面板重拉词表
      }
    };
    run();
    return () => {
      cancelled = true;
    };
    // 只在 words 变化/退避心跳到点且存在缺释义词时触发
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [words, enrichTick]);

  const runAssoc = () => {
    const query = q.trim();
    if (!query) {
      toast.error("先输入要联想的单词");
      return;
    }
    setAssocBusy(true);
    assocSearch(query, bookId || undefined)
      .then((res) => {
        setAssoc(res.suggestions);
        if (!res.suggestions.length) toast.info("生词表中没有找到关联词");
      })
      .catch((e: Error) => toast.error(e.message))
      .finally(() => setAssocBusy(false));
  };

  const retryEnrich = (w: (typeof words)[number]) => {
    // 手动重试：重置自动重试预算（再失败也会重新获得 3 次自动重试）
    delete enrichTries.current[w.id];
    delete enrichNextAt.current[w.id];
    setEnrichState((s) => ({ ...s, [w.id]: "loading" }));
    lookupWord(w.word, w.context_segment_id ?? undefined, true)
      .then(() => {
        setEnrichState((s) => ({ ...s, [w.id]: "ok" }));
        load();
        setVocabVersion((v) => v + 1);
      })
      .catch((e: Error) => {
        setEnrichState((s) => ({ ...s, [w.id]: "failed" }));
        toast.error(e.message);
      });
  };

  return (
    <div className="flex gap-4">
      {/* 左侧：子生词本列表（模块 A） */}
      <aside className="w-44 shrink-0 space-y-1">
        <button
          className={`w-full rounded-md px-3 py-2 text-left text-sm ${bookId === 0 ? "bg-accent font-medium" : "hover:bg-accent/50"}`}
          onClick={() => selectBook(0)}
        >
          全部生词
        </button>
        {books.map((b) => (
          <div key={b.id} className="group flex items-center">
            <button
              className={`flex-1 truncate rounded-md px-3 py-2 text-left text-sm ${bookId === b.id ? "bg-accent font-medium" : "hover:bg-accent/50"}`}
              onClick={() => selectBook(b.id)}
              title={b.name}
            >
              {b.name}
              <span className="ml-1 text-xs text-muted-foreground">（{b.word_count}）</span>
            </button>
            {!b.is_system && (
              <span className="hidden gap-0.5 group-hover:flex">
                <button
                  className="p-1 text-muted-foreground hover:text-foreground"
                  title="重命名"
                  onClick={() => {
                    setRenamingId(b.id);
                    setRenameInput(b.name);
                  }}
                >
                  <Pencil className="h-3 w-3" />
                </button>
                <button
                  className="p-1 text-muted-foreground hover:text-red-500"
                  title="删除本子（不删词）"
                  onClick={() => {
                    if (confirm(`删除本子「${b.name}」？（词条保留在全部生词中）`)) {
                      deleteVocabBook(b.id)
                        .then(() => {
                          if (bookId === b.id) selectBook(0);
                          loadBooks();
                          load();
                        })
                        .catch((e: Error) => toast.error(e.message));
                    }
                  }}
                >
                  <Trash2 className="h-3 w-3" />
                </button>
              </span>
            )}
          </div>
        ))}
        {renamingId !== null && (
          <div className="space-y-1 px-1 pt-1">
            <Input
              className="h-7 text-xs"
              value={renameInput}
              onChange={(e) => setRenameInput(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter" && renamingId) {
                  renameVocabBook(renamingId, renameInput.trim())
                    .then(() => { setRenamingId(null); loadBooks(); })
                    .catch((err: Error) => toast.error(err.message));
                }
              }}
            />
            <div className="flex gap-1">
              <Button size="sm" className="h-6 text-xs" onClick={() => {
                renameVocabBook(renamingId, renameInput.trim())
                  .then(() => { setRenamingId(null); loadBooks(); })
                  .catch((err: Error) => toast.error(err.message));
              }}>保存</Button>
              <Button size="sm" variant="ghost" className="h-6 text-xs" onClick={() => setRenamingId(null)}>取消</Button>
            </div>
          </div>
        )}
        <div className="flex gap-1 pt-2">
          <Input
            className="h-7 text-xs"
            placeholder="新建本子…"
            value={newBookName}
            onChange={(e) => setNewBookName(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && newBookName.trim()) {
                createVocabBook(newBookName.trim())
                  .then(() => { setNewBookName(""); loadBooks(); })
                  .catch((err: Error) => toast.error(err.message));
              }
            }}
          />
          <Button
            size="sm" variant="outline" className="h-7 px-2"
            disabled={!newBookName.trim()}
            onClick={() => {
              createVocabBook(newBookName.trim())
                .then(() => { setNewBookName(""); loadBooks(); })
                .catch((err: Error) => toast.error(err.message));
            }}
          >
            <BookPlus className="h-3 w-3" />
          </Button>
        </div>
      </aside>

      {/* 右侧：子视图导航 + 对应内容 */}
      <div className="min-w-0 flex-1 space-y-4">
        <div className="flex flex-wrap gap-1 rounded-lg bg-muted p-1">
          {(
            [["words", "生词列表"],
             ["analysis", "词汇分析"],
             ["scenes", "单词场景"],
             ["custom", "自定义场景"],
             ["favorites", "收藏"]] as const
          ).map(([section, label]) => (
            <Button
              key={section}
              variant={activeSection === section ? "default" : "ghost"}
              size="sm"
              disabled={section !== "words" && bookId === 0}
              title={section !== "words" && bookId === 0 ? "请先选择一个子生词本" : undefined}
              onClick={() => setActiveSection(section)}
            >
              {label}
            </Button>
          ))}
        </div>
        {bookId !== 0 && (
          <BookToolsPanel
            key={bookId}
            bookId={bookId}
            section={activeSection}
            onChanged={() => { loadBooks(); load(); }}
            enrichState={enrichState}
            vocabVersion={vocabVersion}
          />
        )}
        {activeSection === "words" && (
          <>
      <div className="flex items-center gap-3">
        <h2 className="text-xl font-bold">生词本（{words.length}）</h2>
        <div className="relative flex-1">
          <Search className="absolute left-3 top-2.5 h-4 w-4 text-muted-foreground" />
          <Input className="pl-9" placeholder="搜索单词…" value={q}
            onChange={(e) => { setQ(e.target.value); setAssoc(null); }} />
        </div>
        <Button variant="outline" size="sm" className="gap-1" disabled={assocBusy || !q.trim()}
          onClick={runAssoc} title="Fable 从生词表中找同义/反义/形近/主题/词根关联词">
          {assocBusy ? "联想中…" : "✨ 联想"}
        </Button>
        <a
          href={withToken(`${API_BASE}${vocabularyExportUrl("csv")}`)}
          download
          className="inline-flex h-9 items-center gap-2 rounded-md border border-input px-4 text-sm hover:bg-accent"
        >
          <Download className="h-4 w-4" /> CSV
        </a>
        <a
          href={withToken(`${API_BASE}${vocabularyExportUrl("anki")}`)}
          download
          className="inline-flex h-9 items-center gap-2 rounded-md border border-input px-4 text-sm hover:bg-accent"
        >
          <Download className="h-4 w-4" /> Anki
        </a>
      </div>

      {/* 联想搜索结果（3e）：chips 可点击回填搜索词 */}
      {assoc !== null && (
        <div className="flex flex-wrap items-center gap-1.5 rounded-md border border-dashed p-2">
          <span className="text-xs text-muted-foreground">联想「{q}」：</span>
          {assoc.length === 0 ? (
            <span className="text-xs text-muted-foreground">生词表中无关联词</span>
          ) : (
            assoc.map((s) => (
              <button
                key={s.word}
                type="button"
                title={`${ASSOC_LABELS[s.relation]}：${s.reason}`}
                className="rounded-full border px-2.5 py-0.5 text-xs hover:bg-accent"
                onClick={() => { setQ(s.word); setAssoc(null); }}
              >
                {s.word}
                <span className="ml-1 text-muted-foreground">·{ASSOC_LABELS[s.relation]}</span>
              </button>
            ))
          )}
        </div>
      )}

      <ErrorBanner message={loadError} onRetry={load} />
      {words.length === 0 && !loadError ? (
        <EmptyState
          icon={BookOpenText}
          title="生词本为空"
          description="听写提交后可把错词加入生词本；播放器或听写结果中双击单词也能查词加入。"
        />
      ) : (
        <ul className="grid gap-4 md:grid-cols-2 2xl:grid-cols-3">
          {words.map((w) => (
            <li key={w.id} className="rounded-xl border bg-card p-4 shadow-sm transition-shadow hover:shadow-md">
              <div className="flex flex-wrap items-center gap-2">
                <span className="text-xl font-bold tracking-tight">{w.word}</span>
                <span className="font-mono text-sm text-muted-foreground">{w.phonetic}</span>
                <Button variant="ghost" size="icon" onClick={() => speak(w.word)} title="朗读">
                  <Volume2 className="h-4 w-4" />
                </Button>
                <Badge variant={MASTERY_VARIANT[w.mastery] ?? "muted"}>{w.mastery}</Badge>
                {w.book_names.map((name) => (
                  <Badge key={name} variant="outline" className="max-w-28 truncate">{name}</Badge>
                ))}
                <div className="flex-1" />
                <select
                  className="h-7 max-w-28 rounded-md border border-input bg-background px-1 text-xs"
                  value=""
                  title="把该词加入某个子生词本"
                  onChange={(e) => {
                    const bid = Number(e.target.value);
                    if (!bid) return;
                    addWordToBook(bid, w.id)
                      .then((r) => {
                        toast.info(r.added ? `已加入本子：${w.word}` : `「${w.word}」已在该本子中`);
                        loadBooks();
                        load();
                      })
                      .catch((err: Error) => toast.error(err.message));
                  }}
                >
                  <option value="">加入本子…</option>
                  {books.map((b) => (
                    <option key={b.id} value={b.id}>{b.name}</option>
                  ))}
                </select>
                <Button
                  variant="ghost" size="icon" title="删除"
                  onClick={() => {
                    if (confirm(`删除生词「${w.word}」？`)) {
                      deleteWord(w.id).then(load).catch((e: Error) => toast.error(e.message));
                    }
                  }}
                >
                  <Trash2 className="h-4 w-4" />
                </Button>
              </div>
              {w.meaning && <p className="mt-1 text-sm">{w.meaning}</p>}
              {/* 缺释义：自动补齐状态显示 / 失败可重试 */}
              {!w.meaning && (
                <p className="mt-1 text-xs">
                  {enrichState[w.id] === "loading" ? (
                    <span className="text-muted-foreground">释义获取中…</span>
                  ) : enrichState[w.id] === "failed" ? (
                    <button className="text-amber-500 hover:underline" onClick={() => retryEnrich(w)}>
                      释义获取失败，点击重试
                    </button>
                  ) : (
                    <button
                      className="text-blue-400 hover:underline"
                      onClick={() => retryEnrich(w)}
                      title="通过 LLM 获取释义"
                    >
                      释义待获取，点击获取
                    </button>
                  )}
                </p>
              )}
              {/* 多义项展开 */}
              {w.meanings.length > 1 && (
                <details className="mt-1">
                  <summary className="cursor-pointer text-xs text-muted-foreground">
                    全部 {w.meanings.length} 个义项
                  </summary>
                  <ul className="mt-1 space-y-1.5 pl-2">
                    {w.meanings.map((m, i) => (
                      <li key={i} className="text-xs">
                        <span className="font-mono text-muted-foreground">{m.pos}</span> {m.meaning}
                        {m.example && (
                          <p className="mt-0.5 italic text-muted-foreground">
                            {m.example}
                            {m.example_zh && <span className="not-italic">（{m.example_zh}）</span>}
                          </p>
                        )}
                      </li>
                    ))}
                  </ul>
                </details>
              )}
              {/* 出处：视频标题 + 原句，点击跳转播放器定位重听 */}
              {w.context && (
                <p className="mt-1 text-xs italic text-muted-foreground">例句：{w.context}</p>
              )}
              {w.context_video_id != null && w.context_segment_index != null && (
                <Link
                  to={`/player/${w.context_video_id}?seg=${w.context_segment_index}`}
                  className="mt-1 inline-flex items-center gap-1 text-xs text-blue-400 hover:underline"
                >
                  <PlayCircle className="h-3 w-3" />
                  出处：《{w.context_video_title}》第 {(w.context_segment_index ?? 0) + 1} 句（点击重听）
                </Link>
              )}
            </li>
          ))}
        </ul>
      )}
          </>
        )}
      </div>
    </div>
  );
}
