"""
文字处理模块。

承载不依赖任何场景的纯文字算法，按子模块组织；带场景知识的文字处理留在上层应用包里，上层包要用这里的函数，
直接从 pykunlun 导入。

包含子模块：

  - layout: 版面处理（文字框归格与合并、从文字框估字号、按宽度断行）
  - translate: 翻译前后的规则（要不要翻的判断、术语表加载、译文对照校验）
"""

from .layout import (
    DEFAULT_TOKEN_PATTERN,
    NO_LINE_END,
    NO_LINE_START,
    TextMeasurer,
    WrapRules,
    font_size_from_box,
    group_cells,
    group_cells_by_lines,
    merge_boxes,
    wrap_text,
)
from .translate import (
    DEFAULT_FIELD_KEYS,
    DEFAULT_KEEP_PATTERNS,
    DEFAULT_PROTECT_PATTERNS,
    check_translations,
    load_glossary,
    needs_translation,
    parse_glossary,
)

__all__ = [
    "DEFAULT_FIELD_KEYS",
    "DEFAULT_KEEP_PATTERNS",
    "DEFAULT_PROTECT_PATTERNS",
    "DEFAULT_TOKEN_PATTERN",
    "NO_LINE_END",
    "NO_LINE_START",
    "TextMeasurer",
    "WrapRules",
    "check_translations",
    "font_size_from_box",
    "group_cells",
    "group_cells_by_lines",
    "load_glossary",
    "merge_boxes",
    "needs_translation",
    "parse_glossary",
    "wrap_text",
]
