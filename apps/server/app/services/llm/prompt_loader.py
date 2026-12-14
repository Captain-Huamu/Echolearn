"""提示词模板加载：文件管理 + 简单变量替换（{var} 格式）。

模板文件放在本模块同级的 prompts/ 目录，用户可直接修改。
模板中的字面 JSON 花括号需写成 {{ }}（Python format 转义）。
"""

import logging
import re
from pathlib import Path

logger = logging.getLogger(__name__)

PROMPTS_DIR = Path(__file__).parent / "prompts"

# 锚点摘要区块标记（项目 L 会话模式：规则锚点重发用；正文渲染时剥离，不重复发给模型）
_ANCHOR_RE = re.compile(r"\n*<!-- ANCHOR_START -->\n?(.*?)\n?<!-- ANCHOR_END -->\n?", re.DOTALL)


def extract_anchor(template_name: str) -> str:
    """从模板提取锚点摘要原文（去掉标记与外围注释，反转义 {{ }} → { }）；无则空串。"""
    path = PROMPTS_DIR / f"{template_name}.md"
    if not path.exists():
        return ""
    raw = path.read_text(encoding="utf-8")
    m = _ANCHOR_RE.search(raw)
    if not m:
        return ""
    text = m.group(1).strip()
    return text.replace("{{", "{").replace("}}", "}")


def render_prompt(template_name: str, **variables: object) -> str:
    """加载 prompts/{template_name}.md 并做变量替换（锚点摘要区块从正文中剥离）。

    Raises:
        RuntimeError: 模板文件不存在。
    """
    path = PROMPTS_DIR / f"{template_name}.md"
    if not path.exists():
        raise RuntimeError(f"提示词模板不存在：{path}")
    template = path.read_text(encoding="utf-8")
    # 剥离锚点区块及其后注（含标记行本身）
    template = re.sub(_ANCHOR_RE, "\n", template)
    template = re.sub(r"（以上锚点摘要供任务级会话[^\n]*）\n?", "", template)
    try:
        return template.format(**variables)
    except KeyError as exc:
        raise RuntimeError(f"提示词模板 {template_name} 缺少变量：{exc}") from exc
