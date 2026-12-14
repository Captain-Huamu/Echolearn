export type Difficulty = "full" | "cloze" | "first-letter";

/** 生成提示文本：整句/填空/首字母三种难度；长句分行复用首字母规则。 */
export function buildHint(reference: string, difficulty: Difficulty, revealed: number): string {
  const words = reference.split(/\s+/);
  if (difficulty === "full") {
    return words.map((w, i) => (i < revealed ? w : "＿".repeat(Math.max(2, w.length)))).join(" ");
  }
  if (difficulty === "first-letter") {
    return words
      .map((w, i) => (i < revealed ? w : w[0] + "＿".repeat(Math.max(1, w.length - 1))))
      .join(" ");
  }
  return words
    .map((w, i) => {
      const blanked = (i * 7 + 3) % 10 < 3;
      if (!blanked || i < revealed) return w;
      return "＿".repeat(Math.max(2, w.length));
    })
    .join(" ");
}
