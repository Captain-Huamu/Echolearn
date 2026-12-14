/** 双击查词：全局状态 + 弹窗。字幕文本经 ClickableText 渲染后可双击单词触发。 */

import { Loader2, Volume2 } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";
import { create } from "zustand";
import { Button } from "@/components/ui/button";
import { Dialog } from "@/components/ui/dialog";
import {
  addVocabularyWord,
  addWordToBook,
  fetchVocabBooks,
  lookupWord,
  type LookupResult,
  type VocabBook,
} from "@/lib/api/learning";
import { friendlyError } from "@/lib/friendlyError";
import { toast } from "@/stores/toast";

interface WordLookupState {
  word: string | null;
  contextSegmentId: number | undefined;
  fromDictation: boolean;
  open: (word: string, contextSegmentId?: number, fromDictation?: boolean) => void;
  close: () => void;
}

export const useWordLookup = create<WordLookupState>()((set) => ({
  word: null,
  contextSegmentId: undefined,
  fromDictation: false,
  open: (word, contextSegmentId, fromDictation = false) =>
    set({ word, contextSegmentId, fromDictation }),
  close: () => set({ word: null }),
}));

/** 可双击查词的文本：双击单词弹出释义卡片。 */
export function ClickableText({
  text,
  contextSegmentId,
  fromDictation = false,
  className,
}: {
  text: string;
  contextSegmentId?: number;
  /** 听写场景加词时自动归入系统本「听写生词本」 */
  fromDictation?: boolean;
  className?: string;
}) {
  const open = useWordLookup((s) => s.open);
  const words = text.split(/(\s+)/); // 保留空白
  return (
    <span className={className}>
      {words.map((w, i) =>
        /^\s+$/.test(w) ? (
          <span key={i}>{w}</span>
        ) : (
          <span
            key={i}
            className="cursor-pointer rounded hover:bg-white/10"
            title="双击查词"
            onDoubleClick={() => {
              const clean = w.replace(/[^\w'-]/g, "");
              if (clean) open(clean, contextSegmentId, fromDictation);
            }}
          >
            {w}
          </span>
        )
      )}
    </span>
  );
}

/** 场景句子：`**词**` 加粗 + 单词单击查词（本地优先，未命中走 LLM）。
    onWordClick：可选回调，点击单词时把清理后的词回传（灯泡提示按词联动用）。 */
export function ClickableSentence({
  text,
  className,
  onWordClick,
}: {
  text: string;
  className?: string;
  onWordClick?: (word: string) => void;
}) {
  const open = useWordLookup((s) => s.open);
  const parts = text.split(/\*\*(.+?)\*\*/g); // 奇数索引 = ** 内加粗内容
  return (
    <span className={className}>
      {parts.map((part, i) => (
        <span key={i} className={i % 2 === 1 ? "font-semibold text-primary" : ""}>
          {part.split(/(\s+)/).map((w, j) =>
            /^\s+$/.test(w) ? (
              <span key={j}>{w}</span>
            ) : (
              <span
                key={j}
                className="cursor-pointer rounded hover:bg-white/10"
                title="点击查词"
                onClick={() => {
                  const clean = w.replace(/[^\w'-]/g, "");
                  if (clean) {
                    open(clean);
                    onWordClick?.(clean);
                  }
                }}
              >
                {w}
              </span>
            )
          )}
        </span>
      ))}
    </span>
  );
}

/** 浏览器朗读（听音拼写用）。 */
export function speak(text: string): void {
  if ("speechSynthesis" in window) {
    const utter = new SpeechSynthesisUtterance(text);
    utter.lang = "en-US";
    window.speechSynthesis.cancel();
    window.speechSynthesis.speak(utter);
  }
}

/** 查词弹窗（全局，挂在 AppLayout）。 */
export function WordLookupDialog() {
  const { word, contextSegmentId, fromDictation, close } = useWordLookup();
  const [result, setResult] = useState<LookupResult | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [added, setAdded] = useState(false);
  // 子生词本列表（查词后可选加入哪个本子）
  const [books, setBooks] = useState<VocabBook[]>([]);
  // 请求序号：只接受最后一次请求的结果（竞态防护，问题 1）
  const reqSeq = useRef(0);

  // 打开时拉一次本子列表，供「加入本子」下拉使用
  useEffect(() => {
    fetchVocabBooks().then(setBooks).catch(() => setBooks([]));
  }, []);

  // 查词：缓存优先，未命中调 LLM；听写环境下查词后默认加入「听写生词本」
  const doLookup = useCallback(
    async (w: string, cid: number | undefined) => {
      const seq = ++reqSeq.current;
      setLoading(true);
      setError("");
      setResult(null);
      setAdded(false);
      try {
        const r = await lookupWord(w, cid, false);
        if (seq !== reqSeq.current) return;
        setResult(r);
        if (fromDictation) {
          try {
            await addVocabularyWord(r.word, cid, true);
            if (seq === reqSeq.current) {
              setAdded(true);
              toast.info(`已自动加入听写生词本：${r.word}`);
            }
          } catch (e) {
            if (seq === reqSeq.current) toast.error((e as Error).message);
          }
        }
      } catch (e) {
        if (seq === reqSeq.current) setError(friendlyError((e as Error).message));
      } finally {
        if (seq === reqSeq.current) setLoading(false);
      }
    },
    [fromDictation]
  );

  // word 变化时查询（旧的请求结果直接作废）
  useEffect(() => {
    if (!word) return;
    doLookup(word, contextSegmentId);
  }, [word, contextSegmentId, doLookup]);

  const handleClose = () => {
    setResult(null);
    setError("");
    setAdded(false);
    close();
  };

  return (
    <Dialog open={!!word} onClose={handleClose} title={`查词：${word ?? ""}`}>
      {loading && (
        <p className="flex items-center gap-2 text-sm text-muted-foreground">
          <Loader2 className="h-4 w-4 animate-spin" /> LLM 查询中…
        </p>
      )}
      {error && (
        <div className="space-y-2">
          <p className="text-sm text-red-400">{error}</p>
          <Button
            variant="outline" size="sm"
            onClick={() => {
              // 重试：重新触发同词查询（作废旧请求序号）
              if (!word) return;
              doLookup(word, contextSegmentId);
            }}
          >
            重试
          </Button>
        </div>
      )}
      {result && (
        <div className="space-y-3">
          <div>
            <p className="text-2xl font-bold">
              {result.word}
              <span className="ml-2 text-sm font-normal text-muted-foreground">
                {result.phonetic}
              </span>
            </p>
            {/* 多义项逐条显示；无多义项回退单条释义 */}
            {result.meanings && result.meanings.length > 0 ? (
              <ul className="mt-2 space-y-1.5">
                {result.meanings.map((m, i) => (
                  <li key={i} className="text-sm">
                    <span className="font-mono text-muted-foreground">{m.pos}</span> {m.meaning}
                    {m.example && (
                      <p className="mt-0.5 text-xs italic text-muted-foreground">
                        {m.example}
                        {m.example_zh && <span className="not-italic">（{m.example_zh}）</span>}
                      </p>
                    )}
                  </li>
                ))}
              </ul>
            ) : (
              <p className="mt-1 text-sm">{result.meaning}</p>
            )}
            {result.cached && <p className="text-xs text-muted-foreground">（缓存结果）</p>}
          </div>
          <div className="flex gap-2">
            <Button variant="outline" size="sm" onClick={() => speak(result.word)}>
              <Volume2 className="h-4 w-4" /> 朗读
            </Button>
            <Button
              size="sm"
              disabled={added}
              onClick={() => {
                addVocabularyWord(result.word, contextSegmentId, fromDictation)
                  .then(() => {
                    setAdded(true);
                    toast.info(`已加入生词本：${result.word}`);
                  })
                  .catch((e: Error) => toast.error(e.message));
              }}
            >
              {added ? "已加入" : "加入生词本"}
            </Button>
            <select
              className="h-8 max-w-32 rounded-md border border-input bg-background px-1 text-xs"
              value=""
              title="把该词加入某个子生词本"
              onChange={(e) => {
                const bid = Number(e.target.value);
                if (!bid || !result.word_id) return;
                addWordToBook(bid, result.word_id)
                  .then((r) =>
                    toast.info(r.added ? `已加入本子：${result.word}` : `「${result.word}」已在该本子中`)
                  )
                  .catch((err: Error) => toast.error(err.message));
              }}
            >
              <option value="">加入本子…</option>
              {books.map((b) => (
                <option key={b.id} value={b.id}>{b.name}</option>
              ))}
            </select>
          </div>
        </div>
      )}
    </Dialog>
  );
}
