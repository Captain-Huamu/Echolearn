# 图片导入 OCR 词表校验（vocabulary_ocr_review）

下面是 OCR 从词表图片识别出的英文单词。请检查是否有明显识别错误：
- 被错误插入空格或断开的词（如 su bstitute）；
- 明显不是英文单词/短语的 OCR 碎片；
- 大小写或拼写明显异常的词。

输入 JSON：
{words_json}

严格输出 JSON 数组（不要任何其他文字或 Markdown 围栏）：
```json
[
  {{"word": "su bstitute", "suggestion": "substitute", "reason": "OCR 在单词中误插空格"}}
]
```

- 只输出疑似错误的词条；全部正常则输出 []；
- word 必须原样来自输入；
- suggestion 给出最可能的正确英文单词/短语；无法可靠修正时给出空字符串；
- reason 用一句中文说明。
