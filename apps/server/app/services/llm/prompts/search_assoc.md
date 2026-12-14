# 联想搜索提示词（search_assoc，模块 3e）

> 可用变量：{{query}}（学习者输入的搜索词）、{{words_json}}（候选词表 [{{"word","meaning"}}]，
> meaning 可为空）。

学习者在自己的生词本里搜索「{{query}}」。下面是候选词表（都是学习者背过或正在背的词）。
你的任务：从候选词表里挑出与「{{query}}」有关联的词，帮他按联想复习记忆。

联想维度（按优先级）：
1. synonym —— 同义/近义
2. antonym —— 反义
3. similar_form —— 形近易混（拼写只差一两个字母）
4. related —— 主题/场景关联
5. root —— 共享词根、前缀或后缀

## 输出要求

严格输出 JSON 数组（最多 10 条；没有把握就输出 []，宁缺毋滥）：
```json
[
  {{"word": "candidate_word", "relation": "synonym", "reason": "都是‘放弃’的意思，abandon 更正式"}}
]
```

- word 必须**原样**来自候选词表（保持词表里的拼写与大小写）；
- relation 只能是 `synonym` / `antonym` / `similar_form` / `related` / `root`；
- reason 用**一句中文**说清关联点；
- 按关联强度从强到弱排序；不与「{{query}}」本身重复。
