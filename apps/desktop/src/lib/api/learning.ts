/** 复习与生词本 API。 */

import { API_BASE, request, authHeaders } from "./client";

// ---------- 复习 ----------

export interface ReviewContext {
  video_id: number;
  video_title: string;
  segment_id: number;
  segment_index: number;
}

export interface DueSegmentCard {
  id: number;
  type: "segment";
  segment: {
    id: number;
    video_id: number;
    index: number;
    start: number;
    end: number;
    texts: Record<string, string>;
  };
  repetitions: number;
  interval: number;
  due_at: string | null;
  /** 句子卡最近一次听写分数；单词卡自评无百分制，为 null */
  last_score: number | null;
  context: ReviewContext | null;
}

export interface DueWordCard {
  id: number;
  type: "word";
  word: {
    id: number;
    word: string;
    phonetic: string | null;
    meaning: string | null;
    context_segment_id: number | null;
  };
  repetitions: number;
  interval: number;
  due_at: string | null;
  /** 句子卡最近一次听写分数；单词卡自评无百分制，为 null */
  last_score: number | null;
  context: ReviewContext | null;
  error_type: "spelling" | "missing" | "unknown";
}

export type DueCard = DueSegmentCard | DueWordCard;

export function fetchDueCards(
  type?: "segment" | "word",
  errorType?: "spelling" | "missing"
): Promise<{ total: number; cards: DueCard[] }> {
  const params = new URLSearchParams();
  if (type) params.set("type", type);
  if (errorType) params.set("error_type", errorType);
  const query = params.toString();
  return request(`/review/due${query ? `?${query}` : ""}`);
}

/** 复习答题（score 或 quality 二选一）。 */
export function answerReviewCard(
  cardId: number,
  params: { score?: number; quality?: number }
): Promise<{ id: number; interval: number; repetitions: number; due_at: string | null }> {
  return request(`/review/${cardId}/answer`, { method: "POST", body: JSON.stringify(params) });
}

export function translateReviewSentence(
  segmentId: number
): Promise<{ segment_id: number; translation: string }> {
  return request(`/review/segments/${segmentId}/translate`, { method: "POST" });
}

/** 划句翻译结果：中文翻译 + 句型 + 结构/难点/亮点（投喂上下文求准确）。 */
export interface SelectionAnalysis {
  translation: string;
  pattern?: string;
  structure: string[];
  difficulties: string[];
  highlights: string[];
}

/** 划句翻译：翻译选中的英文片段并解析句型/难点。context 为上下文（前后句）。 */
export function analyzeSelection(text: string, context: string): Promise<SelectionAnalysis> {
  return request("/analyze-selection", {
    method: "POST",
    body: JSON.stringify({ text, context }),
  });
}

export function deleteReviewCard(cardId: number): Promise<{ deleted: number }> {
  return request(`/review/cards/${cardId}`, { method: "DELETE" });
}

export function backfillReviewErrorTypes(): Promise<{
  total: number;
  changed: number;
  spelling: number;
  missing: number;
  unknown: number;
}> {
  return request("/review/cards/backfill-error-types", { method: "POST" });
}

// ---------- 生词本 ----------

/** 多义项（LLM 释义） */
export interface WordMeaning {
  pos: string;
  meaning: string;
  example: string;
  example_zh: string;
}

export interface VocabularyEntry {
  id: number;
  word: string;
  phonetic: string | null;
  meaning: string | null;
  /** 多义项（LLM 生成） */
  meanings: WordMeaning[];
  tags: string[];
  context: string;
  context_segment_id: number | null;
  /** 出处视频（跳转重听用） */
  context_video_id: number | null;
  context_video_title: string | null;
  context_segment_index: number | null;
  mastery: string;
  /** 所属子生词本（卡片徽章用） */
  book_names: string[];
  /** 释义来源（llm 等；空为手动） */
  source: string;
  created_at: string | null;
}

export function fetchVocabulary(q = "", tag = "", bookId?: number): Promise<VocabularyEntry[]> {
  const params = new URLSearchParams();
  if (q) params.set("q", q);
  if (tag) params.set("tag", tag);
  if (bookId) params.set("book_id", String(bookId));
  return request(`/vocabulary?${params}`);
}

export function updateWordTags(wordId: number, tags: string[]): Promise<VocabularyEntry> {
  return request(`/vocabulary/${wordId}`, {
    method: "PUT",
    body: JSON.stringify({ tags }),
  });
}

export function deleteWord(wordId: number): Promise<{ deleted: number }> {
  return request(`/vocabulary/${wordId}`, { method: "DELETE" });
}

export interface LookupResult {
  word: string;
  phonetic: string | null;
  meaning: string | null;
  /** 多义项（LLM 生成） */
  meanings?: WordMeaning[];
  cached: boolean;
  in_vocabulary: boolean;
  word_id: number;
}

/** 错词加入生词本（同时创建单词复习卡）。fromDictation=true 归入系统本「听写生词本」。 */
export function addVocabularyWord(
  word: string,
  contextSegmentId?: number,
  fromDictation = false
): Promise<{ id: number; word: string; card_id: number }> {
  return request("/vocabulary", {
    method: "POST",
    body: JSON.stringify({
      word, context_segment_id: contextSegmentId ?? null, from_dictation: fromDictation,
    }),
  });
}

/** 双击查词（LLM 释义，缓存）。bulk=true 为批量补齐场景（项目 L non-essential，储备区即停）。
    每次查词都会记入系统本「查词历史」（只要查过就留痕）。 */
export function lookupWord(
  word: string,
  contextSegmentId?: number,
  bulk = false
): Promise<LookupResult> {
  return request("/vocabulary/lookup", {
    method: "POST",
    body: JSON.stringify({
      word, context_segment_id: contextSegmentId ?? null, bulk,
    }),
  });
}

/** 导出生词本下载链接（/media/exports/ 前缀由调用方加 API_BASE）。 */
export function vocabularyExportUrl(format: "csv" | "anki"): string {
  return `/vocabulary/export?format=${format}`;
}

// ---------- 子生词本（模块 A） ----------

export interface VocabBook {
  id: number;
  name: string;
  is_system: boolean;
  word_count: number;
}

export function fetchVocabBooks(): Promise<VocabBook[]> {
  return request<VocabBook[]>("/vocabulary/books");
}

export function createVocabBook(name: string): Promise<{ id: number; name: string }> {
  return request("/vocabulary/books", { method: "POST", body: JSON.stringify({ name }) });
}

export function renameVocabBook(bookId: number, name: string): Promise<{ id: number; name: string }> {
  return request(`/vocabulary/books/${bookId}`, { method: "PUT", body: JSON.stringify({ name }) });
}

export function deleteVocabBook(bookId: number): Promise<{ deleted: number }> {
  return request(`/vocabulary/books/${bookId}`, { method: "DELETE" });
}

export function fetchVocabWords(bookId?: number): Promise<unknown[]> {
  return request(bookId ? `/vocabulary?book_id=${bookId}` : "/vocabulary");
}

/** 词入本（本内去重）。 */
export function addWordToBook(bookId: number, wordId: number): Promise<{ added: boolean }> {
  return request(`/vocabulary/books/${bookId}/words`, {
    method: "POST",
    body: JSON.stringify({ word_id: wordId }),
  });
}

/** 词移出本（不删词）。 */
export function removeWordFromBook(bookId: number, wordId: number): Promise<{ removed: boolean }> {
  return request(`/vocabulary/books/${bookId}/words/${wordId}`, { method: "DELETE" });
}

/** 批量查词归本（听写页徽章）：{word: [本名...]} */
export function whichBooks(words: string[]): Promise<Record<string, string[]>> {
  return request("/vocabulary/which-books", {
    method: "POST",
    body: JSON.stringify({ words }),
  });
}

// ---------- 子生词本工具（模块 B/C） ----------

export interface ImportPreviewItem {
  word: string;
  meaning: string;
  confidence: number;
  low_confidence: boolean;
  ai_suspicious?: boolean;
  ai_suggestion?: string;
  ai_reason?: string;
}

/** 上传长图 → OCR 识别预览（不落库）。mode=local 两列解析 / llm 任意布局 LLM 抽取。multipart 不能走 request()（其强制 JSON header）。 */
export async function importImagePreview(
  bookId: number,
  file: File,
  aiReview = true,
  mode: "local" | "llm" = "local"
): Promise<{ count: number; items: ImportPreviewItem[]; ai_review_error: string }> {
  const fd = new FormData();
  fd.append("file", file);
  const resp = await fetch(
    `${API_BASE}/vocabulary/books/${bookId}/import-image?ai_review=${aiReview ? "true" : "false"}&mode=${mode}`,
    { method: "POST", body: fd, headers: authHeaders() }
  );
  if (!resp.ok) {
    const text = await resp.text().catch(() => "");
    throw new Error(`上传失败 ${resp.status}：${text || resp.statusText}`);
  }
  return resp.json();
}

/** 确认导入：本内去重，返回新增/重复计数。 */
export function importImageConfirm(
  bookId: number,
  items: { word: string; meaning: string }[]
): Promise<{ added: number; duplicates: number }> {
  return request(`/vocabulary/books/${bookId}/import-confirm`, {
    method: "POST",
    body: JSON.stringify({ items }),
  });
}

export interface BookAnalysisGroup {
  type: "similar_spelling" | "similar_meaning" | "related";
  words: string[];
  note: string;
  /** 稳定组编号（g1..gn），增量合并后不变；旧分析结果可能缺省 */
  id?: string;
}

export interface BookScene {
  /** sentence=单句对照 / passage=短段落场景 */
  kind?: "sentence" | "passage";
  words: string[];
  sentence_en: string;
  sentence_zh: string;
  tip: string;
  /** 场景来源组编号（按与分组词重叠度归属）；旧场景可能缺省 */
  group_id?: string;
  /** 聚合场景覆盖的组编号（自定义场景：一个场景容纳多个组）；缺省即单组场景 */
  group_ids?: string[];
  /** 逐词场景解析（word → 一句话中文）；点击句中单词时展示该词及同组词的解析 */
  word_analysis?: Record<string, string>;
  /** 场景里引入的词组/固定搭配（模块 3c 词组含量）；related 点明与某目标词的意义对比 */
  phrases?: { phrase: string; meaning: string; related: string }[];
}

export interface CustomScenesResult {
  config: {
    group_count: number;
    ratios: Record<string, number>;
    required_group_ids: string[];
    group_ids: string[];
    picked_counts: Record<string, number>;
  };
  /** 聚合场景（一个场景容纳全部选中组）；LLM 输出未通过校验时为 null */
  scene: BookScene | null;
  coverage: {
    covered_group_ids: string[];
    uncovered_group_ids: string[];
    required_uncovered: string[];
  };
  generated_at: string | null;
}

export interface BookAnalysisResult {
  analysis: { spelling: BookAnalysisGroup[]; llm: BookAnalysisGroup[] } | null;
  analyzed_at: string | null;
  scenes: BookScene[] | null;
  custom_scenes: CustomScenesResult | null;
  /** 收藏的自定义场景（收藏标签页） */
  favorites: BookScene[];
}

export function analyzeBook(bookId: number): Promise<{ task_id: string }> {
  return request(`/vocabulary/books/${bookId}/analyze`, { method: "POST" });
}

export function generateBookScenes(bookId: number): Promise<{ task_id: string }> {
  return request(`/vocabulary/books/${bookId}/scenes`, { method: "POST" });
}

/** 单组/多组场景造句（分析页组卡片按钮）：只为指定组 id 生成，追加到已有场景。 */
export function generateGroupScenes(bookId: number, groupIds: string[]): Promise<{ task_id: string }> {
  return request(`/vocabulary/books/${bookId}/group-scenes`, {
    method: "POST",
    body: JSON.stringify({ group_ids: groupIds }),
  });
}

/** 自定义场景：选组（必含+配比贪心）→ 一个聚合场景容纳全部选中组，存 custom_scenes_json（与全量场景分存）。 */
export function generateCustomScenes(
  bookId: number,
  body: { group_count: number; ratios: Record<string, number>; required_group_ids: string[]; phrase_count: number }
): Promise<{ task_id: string }> {
  return request(`/vocabulary/books/${bookId}/custom-scenes`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export function fetchBookAnalysis(bookId: number): Promise<BookAnalysisResult> {
  return request(`/vocabulary/books/${bookId}/analysis`);
}

/** 收藏当前自定义场景（幂等去重）。 */
export function favoriteCustomScene(
  bookId: number
): Promise<{ favorited: boolean; count: number; favorites: BookScene[] }> {
  return request(`/vocabulary/books/${bookId}/custom-scenes/favorite`, { method: "POST" });
}

/** 取消收藏（按索引）。 */
export function unfavoriteScene(
  bookId: number,
  index: number
): Promise<{ count: number; favorites: BookScene[] }> {
  return request(`/vocabulary/books/${bookId}/favorite-scenes/${index}`, { method: "DELETE" });
}

export interface AssocSuggestion {
  word: string;
  relation: "synonym" | "antonym" | "similar_form" | "related" | "root";
  reason: string;
}

/** Fable 联想搜索：候选词限定本子（bookId 缺省=全部生词），只返回词表内真实存在的词。 */
export function assocSearch(
  query: string,
  bookId?: number
): Promise<{ query: string; suggestions: AssocSuggestion[] }> {
  return request("/vocabulary/assoc-search", {
    method: "POST",
    body: JSON.stringify({ query, book_id: bookId ?? null }),
  });
}
