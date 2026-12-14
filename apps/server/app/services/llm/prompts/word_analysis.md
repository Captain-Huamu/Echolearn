# 词汇分析提示词（word_analysis，模块 C）

> 可用变量：{{words_json}}（[{{"word":…,"meaning":…}}]，meaning 可缺省）、{{count}}。

你在为一位英语学习者整理生词本。下面是本子内的全部单词（部分带释义，缺省即未知）。

任务：找出**意思相近**和**有关联**的词组，帮助学习者对比记忆（参考「背下 100 句」式记忆法：
对比记忆——易混词放一起；场景串联——同主题词编在一起）。

## 输入（共 {count} 词）

{words_json}

## 输出要求

严格输出 JSON 数组（不要任何其他文字）：
```json
[
  {{"type": "similar_meaning", "words": ["affect", "effect"], "note": "影响：affect 多作动词，effect 多作名词"}},
  {{"type": "related", "words": ["hatch", "incubate"], "note": "孵化主题：hatch 孵出，incubate 孵育"}}
]
```

- type 只能是 `similar_meaning`（意思相近易混）或 `related`（主题/场景关联）；
- 每组 2~5 个词，词必须来自输入（原样拼写）；
- note 用**一句中文**说清关系或区分点；
- 没有关系硬的词不要硬凑；没有合适分组就输出空数组 []；
- 拼写相近的组不要管（拼写相似组由本地算法负责，你只负责意思与关联）。
