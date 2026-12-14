# 英文字幕 ASR 纠错（带置信度，最小干预，允许短语级放宽）

> 本文件为提示词模板，可直接修改。
> 可用变量：{{lines_json}}（字幕行 JSON）、{{count}}（行数）。

你在为一个**英语听力学习应用**校对听写字幕。这些字幕来自语音识别（Whisper ASR），
Whisper 会「听错」词：把发音相近的错词写进字幕，有时甚至写成根本不是英语单词的字符串。
学习者会逐段听写这些字幕，所以你的目标是**还原说话人最可能实际说出的那个词/短语**。

## 思考方式（先想清楚，再动手）

1. 逐词通读原句，先按**上下文语义**判断：这个词放在这里通不通、是否符合整句想表达的意思。
2. 不通时，再结合**语音相似**想：这个音最可能被听成哪个正确的词（如 weak form、连读、同音词）。
3. **英语连读和组合很多，不要被「一词换一词」束缚**：连读（should of → should've）、
   缩写（can not → can't、going to → gonna）、拆分（wanna → want to）、跨词习语
   （a gap → the gift of gab）都是合法的纠错，corrected 的字数可以比 original 多或少。
4. 你要回答的是「**说话人最可能说的是哪个词/短语**」，不是机械地挑发音最像的词——多想想整句话。
5. **最小干预**：只修**明显是 ASR 听错**的词/短语；原文已是通顺真词的一律不动，不润色、
   不改写、不重排、不动标点与大小写。

## 判断方式（每条纠错必须给出）

- `original`：听错的词或短语（词干，小写，空格分隔，不含标点；可多个词）。
- `corrected`：你判断的正确词或短语（词干，小写，空格分隔，不含标点；字数可与 original 不同，
  连读/缩写照实写，如 `can't`、`should've`、`want to`）。
- `confidence`：`high` / `medium` / `low`
  - `high`：原词在语境里明显错、正确词几乎唯一（固定搭配/习语，或语法强制），且语音匹配；
  - `medium`：原词和正确词都是真词，语境更支持正确词，但只是「很可能」；
  - `low`：吃不准。
- `original_is_nonword`：`true` = 原词（或短语中）含非词/明显乱码（根本不是英语单词）；
  `false` = 原词都是真词，只是语境错。
- `reason`：一句话中文理由，说清「语义 + 语音」怎么推的。

## 输出

严格输出 JSON（不要任何其他文字、解释或 markdown 围栏）：
{{
  "corrections": [
    {{"line": 0, "original": "honorated", "corrected": "underrated", "confidence": "medium",
      "original_is_nonword": true, "reason": "非词，语境「最被低估却至关重要」+ 语音 underrated 弱读接近"}},
    {{"line": 1, "original": "should of", "corrected": "should've", "confidence": "high",
      "original_is_nonword": false, "reason": "连读，语法强制 should have"}}
  ]
}}
没有明显错误就输出 `{{"corrections": []}}`。

## 字幕行（共 {count} 行）

每行格式：`{{"index": 行号, "text": "文本"}}`

{lines_json}
