/** 复习页：今日待复习卡片。句子卡听写复习，单词卡听音拼写。 */

import {
  ArrowLeft,
  BookPlus,
  CheckCircle2,
  Languages,
  LayoutGrid,
  ListOrdered,
  PlayCircle,
  Search,
  Trash2,
  Volume2,
} from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { EmptyState } from "@/components/EmptyState";
import { ErrorBanner } from "@/components/ErrorBanner";
import { ClickableText, speak, useWordLookup } from "@/components/WordLookup";
import { API_BASE, withToken } from "@/lib/api/client";
import { submitDictation, type SubmitResponse } from "@/lib/api/dictation";
import {
  addVocabularyWord,
  answerReviewCard,
  deleteReviewCard,
  fetchDueCards,
  translateReviewSentence,
  type DueCard,
} from "@/lib/api/learning";
import { useReviewSettings } from "@/stores/review";
import { toast } from "@/stores/toast";
import { DiffView } from "@/features/dictation/DiffView";

export function ReviewPage() {
  const [cards, setCards] = useState<DueCard[]>([]);
  const [loadError, setLoadError] = useState("");
  const [idx, setIdx] = useState(0);
  const [loading, setLoading] = useState(true);
  const { viewMode, setViewMode, filter, setFilter, errorFilter, setErrorFilter } = useReviewSettings();
  const [selectedId, setSelectedId] = useState<number | null>(null);
  // 搜索（3e）：单词卡按词/释义，句子卡按句子文本；顺序复习按命中列表走
  const [q, setQ] = useState("");

  const load = useCallback(() => {
    setLoading(true);
    fetchDueCards(
      filter === "all" ? undefined : filter,
      filter === "word" && errorFilter !== "all" ? errorFilter : undefined
    )
      .then((res) => {
        setCards(res.cards);
        setIdx(0);
        setLoadError("");
      })
      .catch((err: Error) => {
        setLoadError(err.message);
        toast.error(err.message);
      })
      .finally(() => setLoading(false));
  }, [filter, errorFilter]);

  useEffect(() => {
    setSelectedId(null);
    load();
  }, [load]);

  const handleDone = () => {
    if (selectedId !== null) {
      setSelectedId(null); // 单卡复习完成回窗格，不强制进入下一张
      load();
      return;
    }
    if (idx + 1 >= filteredCards.length) {
      toast.info("今日复习完成！");
      load(); // 重新拉取（答错重置的卡会再次出现）
    } else {
      setIdx(idx + 1);
    }
  };

  const handleDelete = async (cardId: number) => {
    try {
      await deleteReviewCard(cardId);
      setCards((prev) => prev.filter((c) => c.id !== cardId));
      if (selectedId === cardId) setSelectedId(null);
      toast.info("已删除复习卡");
    } catch (err) {
      toast.error((err as Error).message);
    }
  };

  if (loading) return <p className="text-muted-foreground">加载中…</p>;

  const query = q.trim().toLowerCase();
  // 类型与 error_type 由 /review/due 查询参数过滤；搜索在前端过滤（词/释义/句子文本）
  const filteredCards = query
    ? cards.filter((c) => {
        if (c.type === "word") {
          return c.word.word.toLowerCase().includes(query)
            || (c.word.meaning ?? "").toLowerCase().includes(query);
        }
        const texts = c.segment.texts;
        return [texts.en_original, texts.en_asr, texts.en_ai_translate]
          .filter(Boolean)
          .some((t) => t.toLowerCase().includes(query));
      })
    : cards;
  const selectedCard = cards.find((c) => c.id === selectedId);
  const card = selectedCard ?? filteredCards[idx];
  const showGrid = viewMode === "grid" && selectedId === null;

  return (
    <div className={`mx-auto space-y-4 ${showGrid ? "max-w-6xl" : "max-w-2xl"}`}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2">
          <h2 className="text-xl font-bold">今日复习</h2>
          {viewMode === "grid" && selectedId !== null && (
            <Button variant="ghost" size="sm" onClick={() => setSelectedId(null)}>
              <ArrowLeft className="h-4 w-4" /> 返回窗格
            </Button>
          )}
        </div>
        <div className="flex items-center gap-2">
          <span className="text-sm text-muted-foreground">
            待复习 {cards.length} 张{query ? `（命中 ${filteredCards.length} 张）` : ""}
            {viewMode === "sequence" && card ? `（第 ${idx + 1} 张）` : ""}
          </span>
          <div className="relative w-52">
            <Search className="absolute left-2 top-2 h-3.5 w-3.5 text-muted-foreground" />
            <Input
              className="h-7 pl-7 text-xs"
              placeholder="搜索单词 / 句子…"
              value={q}
              onChange={(e) => { setQ(e.target.value); setIdx(0); setSelectedId(null); }}
            />
          </div>
          <Button
            variant={viewMode === "sequence" ? "default" : "outline"}
            size="sm"
            onClick={() => { setViewMode("sequence"); setSelectedId(null); }}
          >
            <ListOrdered className="h-4 w-4" /> 顺序复习
          </Button>
          <Button
            variant={viewMode === "grid" ? "default" : "outline"}
            size="sm"
            onClick={() => { setViewMode("grid"); setSelectedId(null); }}
          >
            <LayoutGrid className="h-4 w-4" /> 窗格总览
          </Button>
        </div>
      </div>

      {cards.length > 0 && (
        <div className="space-y-2">
          <div className="flex flex-wrap gap-1 rounded-lg bg-muted p-1">
            {(
              [["all", "全部"],
               ["segment", "错句复习"],
               ["word", "错词复习"]] as const
            ).map(([value, label]) => (
              <Button
                key={value}
                variant={filter === value ? "default" : "ghost"}
                size="sm"
                onClick={() => setFilter(value)}
              >
                {label}
              </Button>
            ))}
          </div>
          {filter === "word" && (
            <div className="flex flex-wrap items-center gap-1 rounded-lg bg-muted/60 p-1">
              <span className="px-2 text-xs text-muted-foreground">错误类型</span>
              {(
                [["all", "全部"],
                 ["spelling", "拼写错误"],
                 ["missing", "没听出来"]] as const
              ).map(([value, label]) => (
                <Button
                  key={value}
                  variant={errorFilter === value ? "default" : "ghost"}
                  size="sm"
                  onClick={() => setErrorFilter(value)}
                >
                  {label}
                </Button>
              ))}
            </div>
          )}
        </div>
      )}

      {showGrid && cards.length > 0 ? (
        <ReviewGrid cards={filteredCards} onSelect={setSelectedId} onDelete={handleDelete} />
      ) : !card ? (
        <>
          <ErrorBanner message={loadError} onRetry={load} />
          {!loadError && (
            <EmptyState
              icon={CheckCircle2}
              title="今日没有待复习的内容"
              description="低分听写句和生词会自动出现在这里。去素材库挑个视频开始练习吧。"
            />
          )}
        </>
      ) : card.type === "segment" ? (
        <SegmentReviewCard key={card.id} card={card} onDone={handleDone} />
      ) : (
        <WordReviewCard key={card.id} card={card} onDone={handleDone} />
      )}
    </div>
  );
}

function ContextLink({ context }: { context: DueCard["context"] }) {
  if (!context) return <span className="text-xs text-muted-foreground">无出处记录</span>;
  return (
    <Link
      to={`/player/${context.video_id}?seg=${context.segment_index}`}
      className="inline-flex items-center gap-1 text-xs text-blue-400 hover:underline"
      onClick={(e) => e.stopPropagation()}
    >
      <PlayCircle className="h-3 w-3" />
      出处：《{context.video_title}》第 {context.segment_index + 1} 句
    </Link>
  );
}

function ReviewGrid({
  cards,
  onSelect,
  onDelete,
}: {
  cards: DueCard[];
  onSelect: (id: number) => void;
  onDelete: (id: number) => void;
}) {
  const [confirmingId, setConfirmingId] = useState<number | null>(null);
  const openLookup = useWordLookup((s) => s.open);
  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-3">
      {cards.map((card) => {
        const title = card.type === "word"
          ? card.word.word
          : (card.segment.texts.en_original ?? card.segment.texts.en_asr ??
             card.segment.texts.en_ai_translate ?? "").split(/\s+/).slice(0, 8).join(" ");
        return (
          <div
            key={card.id}
            className="group relative rounded-xl border bg-card p-4 shadow-sm transition-all hover:-translate-y-0.5 hover:border-primary/60 hover:shadow-md"
          >
            <div className="absolute right-3 top-3">
              {confirmingId === card.id ? (
                <span className="flex gap-1">
                  <Button variant="destructive" size="sm" className="h-7 px-2" onClick={() => onDelete(card.id)}>确认</Button>
                  <Button variant="outline" size="sm" className="h-7 px-2" onClick={() => setConfirmingId(null)}>取消</Button>
                </span>
              ) : (
                <Button
                  variant="ghost"
                  size="icon"
                  className="h-8 w-8 opacity-0 transition-opacity group-hover:opacity-100"
                  title="删除复习卡"
                  onClick={() => setConfirmingId(card.id)}
                >
                  <Trash2 className="h-4 w-4" />
                </Button>
              )}
            </div>
            <div
              className="block w-full cursor-pointer text-left"
              role="button"
              tabIndex={0}
              onClick={() => onSelect(card.id)}
              onKeyDown={(e) => e.key === "Enter" && onSelect(card.id)}
            >
              <div className="mb-3 flex flex-wrap items-center gap-1.5 pr-10">
                <Badge
                  variant={card.type === "segment" ? "default" : "secondary"}
                  className={card.type === "segment" ? "bg-blue-600" : "bg-violet-600 text-white"}
                >
                  {card.type === "segment" ? "错句复习" : "错词复习"}
                </Badge>
                {card.type === "word" && (
                  <Badge
                    variant="outline"
                    className={card.error_type === "missing"
                      ? "border-amber-500/50 text-amber-600"
                      : card.error_type === "spelling"
                        ? "border-red-500/50 text-red-500"
                        : "text-muted-foreground"}
                  >
                    {card.error_type === "missing" ? "没听出来" : card.error_type === "spelling" ? "拼写错误" : "未分类"}
                  </Badge>
                )}
              </div>
              <div className="flex items-end justify-between gap-3">
                <h3 className="min-w-0 flex-1 truncate text-lg font-semibold leading-7">{title || "（无标题）"}</h3>
                <span className="shrink-0 text-2xl font-bold leading-none text-primary">
                  {card.last_score === null ? "—" : Math.round(card.last_score)}
                </span>
              </div>
              {card.type === "word" && (
                <div className="mt-2 text-sm text-muted-foreground">
                  {card.word.meaning ? (
                    <p className="line-clamp-2">{card.word.meaning}</p>
                  ) : (
                    <button
                      className="text-blue-400 hover:underline"
                      onClick={(e) => {
                        e.stopPropagation();
                        openLookup(card.word.word, card.word.context_segment_id ?? undefined);
                      }}
                    >
                      点查词获取
                    </button>
                  )}
                </div>
              )}
              <p className="mt-3 text-xs text-muted-foreground">点击开始复习</p>
            </div>
            <div className="mt-2 border-t pt-2"><ContextLink context={card.context} /></div>
          </div>
        );
      })}
    </div>
  );
}

function ReviewModeSwitch({
  mode,
  onChange,
}: {
  mode: "dictation" | "recall";
  onChange: (mode: "dictation" | "recall") => void;
}) {
  return (
    <div className="flex gap-1 rounded-md bg-muted p-1">
      <Button
        variant={mode === "dictation" ? "default" : "ghost"}
        size="sm"
        onClick={() => onChange("dictation")}
      >
        听写
      </Button>
      <Button
        variant={mode === "recall" ? "default" : "ghost"}
        size="sm"
        onClick={() => onChange("recall")}
      >
        回溯回忆
      </Button>
    </div>
  );
}

function RecallPanel({
  hint,
  answer,
  onGrade,
}: {
  hint: string;
  answer: React.ReactNode;
  onGrade: (quality: 5 | 3 | 0) => void;
}) {
  const [shown, setShown] = useState(false);
  return (
    <div className="space-y-3 rounded-md bg-muted/50 p-3">
      <p className="text-xs text-muted-foreground">提示：{hint}</p>
      {!shown ? (
        <Button variant="outline" className="w-full" onClick={() => setShown(true)}>显示答案</Button>
      ) : (
        <div className="space-y-3">
          <div className="text-lg font-medium">{answer}</div>
          <p className="text-xs text-muted-foreground">这次回忆怎么样？</p>
          <div className="grid grid-cols-3 gap-2">
            <Button onClick={() => onGrade(5)}>记住了</Button>
            <Button variant="secondary" onClick={() => onGrade(3)}>模糊</Button>
            <Button variant="outline" onClick={() => onGrade(0)}>没记住</Button>
          </div>
        </div>
      )}
    </div>
  );
}

// ---------- 句子卡：听写 / 回溯回忆 ----------

function SegmentReviewCard({ card, onDone }: { card: DueCard & { type: "segment" }; onDone: () => void }) {
  const seg = card.segment;
  const reference =
    seg.texts.en_original ?? seg.texts.en_asr ?? seg.texts.en_ai_translate ?? "";
  const refKind = seg.texts.en_original
    ? "en_original"
    : seg.texts.en_asr
      ? "en_asr"
      : "en_ai_translate";

  const videoRef = useRef<HTMLVideoElement>(null);
  const [input, setInput] = useState("");
  const [result, setResult] = useState<SubmitResponse | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [reviewMode, setReviewMode] = useState<"dictation" | "recall">("dictation");
  const [translation, setTranslation] = useState("");
  const [translating, setTranslating] = useState(false);
  const [addingWords, setAddingWords] = useState(false);
  const startRef = useRef(Date.now());

  const play = () => {
    const el = videoRef.current;
    if (!el) return;
    el.currentTime = seg.start;
    el.play().catch(() => {});
  };

  const submit = async () => {
    if (!input.trim() || submitting) return;
    setSubmitting(true);
    try {
      const res = await submitDictation({
        segment_id: seg.id,
        user_input: input,
        reference_track: refKind,
        replay_count: 0,
        hint_count: 0,
        duration_ms: Date.now() - startRef.current,
      });
      setResult(res);
      // 分数映射 quality 更新 SM-2
      await answerReviewCard(card.id, { score: res.score });
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setSubmitting(false);
    }
  };

  const gradeRecall = async (quality: 5 | 3 | 0) => {
    await answerReviewCard(card.id, { quality }).catch((e: Error) => toast.error(e.message));
    onDone();
  };

  const translate = async () => {
    setTranslating(true);
    try {
      const res = await translateReviewSentence(seg.id);
      setTranslation(res.translation);
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setTranslating(false);
    }
  };

  const wrongWords = result
    ? [...new Set(result.diff
        .filter((d) => d.type === "wrong" || d.type === "spelling" || d.type === "missing")
        .map((d) => d.ref)
        .filter(Boolean) as string[])]
    : [];
  const addWrongWords = async () => {
    setAddingWords(true);
    try {
      await Promise.all(wrongWords.map((word) => addVocabularyWord(word, seg.id)));
      toast.info(`已把 ${wrongWords.length} 个错词加入生词本`);
    } catch (err) {
      toast.error((err as Error).message);
    } finally {
      setAddingWords(false);
    }
  };

  return (
    <div className="space-y-4 rounded-lg border p-4">
      <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-muted-foreground">
        <span>句子卡（{seg.start.toFixed(1)}s）</span>
        <ContextLink context={card.context} />
      </div>
      <ReviewModeSwitch mode={reviewMode} onChange={setReviewMode} />
      <div className="flex flex-wrap gap-2">
        <Button variant="outline" size="sm" onClick={translate} disabled={translating}>
          <Languages className="h-4 w-4" /> {translating ? "翻译中…" : "AI 翻译本句"}
        </Button>
        <Button
          variant="outline"
          size="sm"
          onClick={addWrongWords}
          disabled={!wrongWords.length || addingWords}
          title={result ? undefined : "听写提交后可加入本句错词"}
        >
          <BookPlus className="h-4 w-4" /> 错词加入生词本
        </Button>
      </div>
      {translation && <p className="rounded-md bg-blue-500/10 p-3 text-sm">{translation}</p>}

      {reviewMode === "recall" ? (
        <RecallPanel
          hint={seg.texts.zh_original ?? seg.texts.zh_ai_translate ??
            `${reference.split(/\s+/).slice(0, 5).join(" ")} …（句首词提示）`}
          answer={<ClickableText text={reference} contextSegmentId={seg.id} />}
          onGrade={gradeRecall}
        />
      ) : (
        <>
          <video
            ref={videoRef}
            src={withToken(`${API_BASE}/videos/${seg.video_id}/file`)}
            className="max-h-44 w-full rounded-lg bg-black"
            style={{ objectFit: "contain" }}
            onTimeUpdate={(e) => {
              const el = e.currentTarget;
              if (el.currentTime >= seg.end) el.pause();
            }}
            onError={() => toast.error("原句音频加载失败：文件可能缺失")}
          />
          <Button variant="outline" onClick={play}>
            <Volume2 className="h-4 w-4" /> 播放原句
          </Button>
          <textarea
            className="min-h-16 w-full rounded-md border border-input bg-background p-3 text-sm"
            placeholder="听写这句…"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            disabled={!!result}
            onKeyDown={(e) => {
              if (e.ctrlKey && e.key === "Enter") {
                e.preventDefault();
                result ? onDone() : submit();
              }
            }}
          />
          {result ? (
            <div className="space-y-3">
              <p className="text-xl font-bold">{result.score} 分</p>
              <DiffView diff={result.diff} />
              <div className="text-sm text-muted-foreground">
                参考：<ClickableText text={reference} contextSegmentId={seg.id} />
              </div>
              <Button className="w-full" onClick={onDone}>完成此卡（Ctrl+Enter）</Button>
            </div>
          ) : (
            <Button className="w-full" onClick={submit} disabled={submitting || !input.trim()}>
              提交（Ctrl+Enter）
            </Button>
          )}
        </>
      )}
    </div>
  );
}

// ---------- 单词卡：听音拼写 + 看释义 ----------

function WordReviewCard({ card, onDone }: { card: DueCard & { type: "word" }; onDone: () => void }) {
  const w = card.word;
  const [input, setInput] = useState("");
  const [checked, setChecked] = useState<{ correct: boolean } | null>(null);
  const [reviewMode, setReviewMode] = useState<"dictation" | "recall">("dictation");

  const check = async () => {
    const correct = input.trim().toLowerCase() === w.word.toLowerCase();
    setChecked({ correct });
    // 拼写判定 → quality：对 5 / 错 1
    await answerReviewCard(card.id, { quality: correct ? 5 : 1 }).catch((e: Error) =>
      toast.error(e.message)
    );
  };

  const selfGrade = async (quality: number) => {
    await answerReviewCard(card.id, { quality }).catch((e: Error) => toast.error(e.message));
    onDone();
  };

  return (
    <div className="space-y-4 rounded-lg border p-4">
      <div className="flex flex-wrap items-center justify-between gap-2 text-sm text-muted-foreground">
        <span>单词卡（已复习 {card.repetitions} 次）</span>
        <ContextLink context={card.context} />
      </div>

      <ReviewModeSwitch mode={reviewMode} onChange={setReviewMode} />
      {reviewMode === "recall" ? (
        <RecallPanel
          hint={w.meaning || w.phonetic || `首字母：${w.word[0] ?? "?"}…`}
          answer={
            <span>
              {w.word} <span className="text-sm font-normal text-muted-foreground">{w.phonetic}</span>
              <span className="block mt-1 text-sm font-normal">{w.meaning}</span>
            </span>
          }
          onGrade={(quality) => selfGrade(quality)}
        />
      ) : (
        <>
          <div className="flex items-center gap-3">
            <Button variant="outline" onClick={() => speak(w.word)}>
              <Volume2 className="h-4 w-4" /> 听音
            </Button>
            {checked && (
              <p className="text-xl font-bold">
                {w.word} <span className="text-sm font-normal text-muted-foreground">{w.phonetic}</span>
              </p>
            )}
          </div>

          <input
            className="h-10 w-full rounded-md border border-input bg-background px-3 font-mono text-lg"
            placeholder="听音拼写这个单词…"
            value={input}
            onChange={(e) => setInput(e.target.value)}
            disabled={!!checked}
            onKeyDown={(e) => e.key === "Enter" && (checked ? onDone() : check())}
            autoFocus
          />

          {checked ? (
            <div className="space-y-3">
              <p className={checked.correct ? "text-green-500 font-bold" : "text-red-500 font-bold"}>
                {checked.correct ? "拼写正确！" : `拼写错误，正确拼写：${w.word}`}
              </p>
              <p className="rounded bg-muted p-2 text-sm">{w.meaning || "（暂无释义，可在生词本中生成）"}</p>
              <Button className="w-full" onClick={onDone}>完成此卡（Enter）</Button>
            </div>
          ) : (
            <div className="space-y-2">
              <Button className="w-full" onClick={check} disabled={!input.trim()}>
                检查拼写（Enter）
              </Button>
              <div className="flex items-center gap-2 text-xs text-muted-foreground">
                <span>或直接自评：</span>
                {[0, 1, 2, 3, 4, 5].map((q) => (
                  <Button key={q} variant="outline" size="sm" onClick={() => selfGrade(q)}>
                    {q}
                  </Button>
                ))}
              </div>
            </div>
          )}
        </>
      )}
    </div>
  );
}
