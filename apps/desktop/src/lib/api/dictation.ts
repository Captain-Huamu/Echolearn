/** 听写练习与学习相关 API。 */

import { request } from "./client";

/** 词级 diff 条目类型 */
export type DiffType = "correct" | "spelling" | "wrong" | "missing" | "extra";

export interface DiffEntry {
  type: DiffType;
  ref: string | null;
  input: string | null;
  similarity?: number;
}

export interface SubmitResponse {
  attempt_id: number;
  score: number;
  diff: DiffEntry[];
  reference: string;
}

export interface SummaryErrorWord {
  word: string;
  count: number;
  kinds: ("wrong" | "spelling" | "missing")[];
  tense: boolean;
}

/** 汇总本轮重要错词（后端本地聚合，过滤功能词并标注时态）。 */
export function fetchSummaryErrors(diffs: DiffEntry[][]): Promise<{ errors: SummaryErrorWord[] }> {
  return request("/dictation/summary/errors", {
    method: "POST",
    body: JSON.stringify({ diffs }),
  });
}

export interface SentenceAnalysis {
  pattern: string;
  structure: string[];
  difficulties: string[];
  highlights: string[];
}

export interface SentenceChunk {
  text: string;
  start: number;
  end: number;
}

export function fetchSentenceAnalysis(
  segmentId: number,
  referenceTrack: string
): Promise<{ analysis: SentenceAnalysis }> {
  return request(`/dictation/segments/${segmentId}/analysis`, {
    method: "POST",
    body: JSON.stringify({ reference_track: referenceTrack }),
  });
}

export function fetchSentenceChunks(
  segmentId: number,
  referenceTrack: string
): Promise<{ chunks: SentenceChunk[] }> {
  return request(`/dictation/segments/${segmentId}/chunks`, {
    method: "POST",
    body: JSON.stringify({ reference_track: referenceTrack }),
  });
}

export function translateDictationSentence(
  segmentId: number
): Promise<{ segment_id: number; translation: string }> {
  return request(`/dictation/segments/${segmentId}/translate`, { method: "POST" });
}

/** 提交听写结果。 */
export function submitDictation(params: {
  segment_id: number;
  user_input: string;
  reference_track: string;
  replay_count: number;
  hint_count: number;
  duration_ms: number;
}): Promise<SubmitResponse> {
  return request("/dictation/submit", { method: "POST", body: JSON.stringify(params) });
}

/** 只练错题：低分片段 id 列表。 */
export function fetchWrongSegments(
  videoId: number,
  threshold = 80
): Promise<{ segment_ids: number[] }> {
  return request(`/dictation/wrong-segments?video_id=${videoId}&threshold=${threshold}`);
}

/** 可用参考答案轨道。 */
export function fetchReferenceKinds(
  videoId: number
): Promise<{ kinds: string[]; default: string | null }> {
  return request(`/dictation/reference-kinds?video_id=${videoId}`);
}

/** 错词加入生词本。 */
export { addVocabularyWord, whichBooks } from "./learning";

/** 句子加入复习卡。 */
export function addReviewCard(segmentId: number): Promise<{ id: number }> {
  return request("/review/cards", {
    method: "POST",
    body: JSON.stringify({ segment_id: segmentId }),
  });
}
