/** 听写结果彩色对比：正确绿 / 拼写黄 / 错词红 / 漏词下划线 / 多词灰删除线。
    bookBadges：{小写单词: [本子名...]}——命中生词本的单词下方显示小徽章（多本多标）。 */

import type { DiffEntry } from "@/lib/api/dictation";

const TYPE_CLASS: Record<string, string> = {
  correct: "text-green-500",
  spelling: "text-yellow-500",
  wrong: "text-red-500",
  missing: "text-red-400 underline decoration-dotted",
  extra: "text-muted-foreground line-through",
};

const TYPE_LABEL: Record<string, string> = {
  correct: "正确",
  spelling: "拼写接近",
  wrong: "错词",
  missing: "漏词",
  extra: "多词",
};

export function DiffView({
  diff,
  bookBadges,
}: {
  diff: DiffEntry[];
  bookBadges?: Record<string, string[]>;
}) {
  return (
    <div className="space-y-2">
      {/* 对比行：按句子顺序显示；漏词显示参考词，多词显示输入词。
          词间用真实空格字符（而非纯 CSS 间距），保证复制粘贴时带空格 */}
      <p className="text-lg leading-relaxed">
        {diff.map((d, i) => {
          const word = (d.type === "missing" ? d.ref : (d.input ?? d.ref)) ?? "";
          const badges = bookBadges?.[word.toLowerCase().replace(/[^\w'-]/g, "")] ?? [];
          return (
            <span key={i}>
              <span className="inline-flex flex-col">
                <span className={TYPE_CLASS[d.type]} title={TYPE_LABEL[d.type]}>
                  {d.type === "missing" ? d.ref : (d.input ?? d.ref)}
                </span>
                {badges.map((b) => (
                  <span key={b} className="text-[10px] leading-tight text-violet-400 select-none">
                    📖{b}
                  </span>
                ))}
              </span>
              {d.type === "spelling" && (
                <span className="text-xs opacity-70 select-none">（应为 {d.ref}）</span>
              )}
              {" "}
            </span>
          );
        })}
      </p>
      {/* 图例 */}
      <div className="flex gap-3 text-xs text-muted-foreground">
        <span className="text-green-500">■ 正确</span>
        <span className="text-yellow-500">■ 拼写接近</span>
        <span className="text-red-500">■ 错词</span>
        <span className="text-red-400 underline decoration-dotted">■ 漏词</span>
        <span className="line-through">■ 多词</span>
        <span className="text-violet-400">📖 已在生词本</span>
      </div>
    </div>
  );
}
