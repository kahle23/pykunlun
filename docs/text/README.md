# text — 不依赖场景的纯文字算法

> 本文档记录 `pykunlun.text` 包的使用方法。

`pykunlun.text` 是不依赖任何场景的纯文字算法，只依赖标准库。带场景知识的文字处理留在上层应用包里
（比如 baibao 的乱码修复命令）；baibao 不转发本包，要用就直接 `from pykunlun.text import ...`。

矩形的外接框、取整是几何，不在本包里，在 [math](../math/README.md) 的 `pykunlun.math.geometry`。

## 快速上手

```python
from pykunlun.text import merge_boxes

items = [{"bbox": [10, 10, 30, 20], "text": "Washing"},
         {"bbox": [33, 10, 60, 20], "text": "chip"}]
blocks = merge_boxes(items)
blocks[0]["text"]             # 'Washing chip' —— 同一行里挨得近的两段并成一段
blocks[0]["item_indices"]     # [0, 1] —— 记着每个成员来自哪里
```

## layout - 版面处理

把文字框归进表格格子、把零碎文字并成段、从文字框高度估字号、按宽度断行。文字项只要带 `bbox` 和 `text`，从 OCR、PDF 文字层、看图识别来都行。

矩形写作 `[x0, y0, x1, y1]`，按左上角原点、y 向下的坐标理解（谁在上、谁在右、谁先读）；单位不限，和间距、行宽参数一致即可。

### API 一览

| 函数 / 类 | 说明 |
|------|------|
| `group_cells(items, grid, *, anchor="center", joiner=" ", min_lines=2, edge_tol=1.0, round_to=1)` | 按行列边界把文字项归进表格格子 |
| `group_cells_by_lines(items, hlines, vlines, *, joiner=" ", tol=0.5, round_to=1)` | 按表格线段归进各自真实的格子（同页多张表、合并单元格也准） |
| `merge_boxes(items, *, gap_x=6.0, gap_y=3.0, align_tol=3.0, overlap_ratio=0.5, joiner=" ", row_joiner="\n")` | 零碎文字先并成行、再并成段；侧排文字按自己的方向合并 |
| `font_size_from_box(height, lines=1, *, box="line", round_to=2)` | 从文字框高度估字号（OCR、看图识别的结果没有字号） |
| `wrap_text(text, measurer, font_size, max_width, *, rules=None)` | 按宽度断行，照顾中英混排的阅读习惯 |
| `TextMeasurer` | 量宽器协议：有 `text_length(text, fontsize=...)` 方法就算 |
| `WrapRules` | 断行规则：`token_pattern`（分词正则）、`no_start`（不能落行首的字符）、`no_end`（不能留行尾的字符） |

### 归格

有行列边界（表格线）时，把文字项按位置归进各自的格子：

```python
from pykunlun.text import group_cells

grid = {"x": [0.0, 10.0, 20.0], "y": [0.0, 10.0, 20.0]}   # 列边界、行边界，各是升序列表
items = [{"bbox": [0, 0, 10, 10], "text": "甲"}, {"bbox": [12, 1, 19, 10], "text": "乙"},
         {"bbox": [40, 40, 50, 50], "text": "丁"}]

result = group_cells(items, grid)
result["cells"][1]["row"], result["cells"][1]["col"], result["cells"][1]["text"]   # 0, 1, '乙'
result["cells"][1]["rect"]                      # [10.0, 0.0, 20.0, 10.0] —— 格子的边界
[f["text"] for f in result["free"]]             # ['丁'] —— 不在任何格里的文字项
```

| 参数 | 说明 |
|------|------|
| `items` | 文字项，每项至少含 `bbox`、`text` |
| `grid` | 行列边界：`x` 列边界、`y` 行边界，都是升序列表 |
| `anchor` | 用文字框的哪个点定位格子：`center` 中心点 / `topleft` 左上角 |
| `joiner` | 同一格内多段文字的连接符 |
| `min_lines` | 成网格所需的最少列线数与行线数，不足则不归格、全部算散文字 |
| `edge_tol` | 最外侧格子向外放宽的容差，容忍贴边的文字 |
| `round_to` | 坐标保留的小数位 |

返回 `{"cells": [...], "free": [...], "grid": 传入的边界}`。`cells` 按行列排序，每项含 `row` / `col`（第几行、第几列）、
`rect`（格子边界）、`bbox`（格内文字的外接框）、`text`、`item_indices`（成员在 `items` 里的下标）。
只认横排的表格线；侧排（转了 90° 印）的表格里，文字会全部落在 `free` 里。

`group_cells` 适合线已经归并成行列边界的情况。手里是表格线的原始线段、而同一页上有几张列宽不同的表格或有合并单元格时，
用 `group_cells_by_lines`：它给每个文字项各找"围着它的那四条线"，归进各自真实的格子，不会被别的表格的线切碎；
四周缺线的（标题、正文）和压在线上的，进 `free`。

```python
from pykunlun.text import group_cells_by_lines

hlines = [[0, 0, 60], [0, 10, 60], [0, 20, 60], [0, 30, 60], [0, 40, 60], [0, 50, 60]]
vlines = [[0, 0, 20], [20, 0, 20], [40, 0, 20], [60, 0, 20], [0, 30, 50], [60, 30, 50]]
items = [{"bbox": [22, 2, 38, 8], "text": "乙"}, {"bbox": [5, 32, 30, 38], "text": "宽格里的字"},
         {"bbox": [5, 23, 30, 28], "text": "表间标题"}]

result = group_cells_by_lines(items, hlines, vlines)
[(c["rect"], c["text"]) for c in result["cells"]]   # [([20.0, 0.0, 40.0, 10.0], '乙'), ([0.0, 30.0, 60.0, 40.0], '宽格里的字')]
[f["text"] for f in result["free"]]                 # ['表间标题']
```

`cells` 里每项的字段和 `group_cells` 一样（`row` / `col` 是上边界、左边界在各自方向所有线里的排位），按先上后左排序。
`tol` 是"线够不够得着文字、文字是不是压在线上"的容差。找格子的算法在 [math](../math/README.md) 的 `enclosing_rect`。

### 合并

没有表格线的地方，把零碎的文字框并成行、再并成段，才好整句处理：

```python
from pykunlun.text import merge_boxes

items = [{"bbox": [10, 10, 30, 20], "text": "Washing"},
         {"bbox": [33, 10, 60, 20], "text": "chip"},
         {"bbox": [10, 23, 90, 33], "text": "second line"}]

blocks = merge_boxes(items)
blocks[0]["text"], blocks[0]["bbox"], blocks[0]["item_indices"]   # 'Washing chip\nsecond line', [10, 10, 90, 33], [0, 1, 2]
```

同一行：上下有重叠（重叠高度不低于较矮者的一半）且水平间距不超过 `gap_x`。
同一段：上一行的底边与下一行的顶边间距不超过 `gap_y`，并且水平方向有重叠或左边界对齐。

| 参数 | 说明 |
|------|------|
| `items` | 文字项，每项至少含 `bbox`、`text`；带 `dir`（书写方向，单位向量，横排是 `[1, 0]`）时，侧排的文字转到自己的方向上合并，合并完再转回原坐标 |
| `gap_x` | 同一行相邻两段的最大水平间距 |
| `gap_y` | 相邻两行的最大竖直间距 |
| `align_tol` | 判定左边界对齐的容差 |
| `overlap_ratio` | 判定同一行所需的最小上下重叠比例（占较矮者的高度） |
| `joiner` | 同一行内各段的连接符 |
| `row_joiner` | 行与行之间的连接符 |

返回块列表，按先上后左排序，每项含 `bbox`、`text`、`item_indices`（成员在 `items` 里的下标，按阅读顺序记）。

### 字号估算

OCR、看图识别的结果只有位置没有字号。要在原文旁边写同等大小的字，先从框高估一个：

```python
from pykunlun.text import font_size_from_box

font_size_from_box(13.0)                 # 10.0   —— OCR 的行框，高度约为字号的 1.3 倍
font_size_from_box(39.0, lines=3)        # 10.0   —— 三行的框先按行数摊成一行
font_size_from_box(8.5, box="ink")       # 10.0   —— 贴着墨迹的紧框
```

| 参数 | 说明 |
|------|------|
| `height` | 文字框的高度 |
| `lines` | 框里有几行文字；不大于 1 按 1 行算 |
| `box` | 框的种类：`line` OCR 行框（连同行高方向上的留白一起框进来）、`ink` 贴墨迹的紧框（只有大写、数字的行偏矮，带降部的行偏高，取均值） |
| `round_to` | 结果保留的小数位 |

两个倍数（`BOX_RATIOS`）是常见印刷体下的经验值，估出来的字号 ±15% 以内当正常；高度不为正返回 0。
框的种类不认识抛 `ValueError`。

### 断行

要把一段文字排进有限的宽度里（表格格子、右栏、附页的一栏），先算好怎么断行。量宽器只要求有
`text_length(text, fontsize=...)` 方法，排版引擎的字体对象、自己写的类都行：

```python
from pykunlun.text import wrap_text


class Ruler:
    """最简量宽器：每个字符算 1 个字宽。"""

    def text_length(self, text, fontsize=11):
        return len(text) * fontsize


wrap_text("尺寸（大）颜色", Ruler(), 1, 2)   # ['尺寸', '（大）', '颜色']
wrap_text("水洗标袋", Ruler(), 1, 2)         # ['水洗', '标袋']
```

英文数字串、括号内容整体不拆；句读标点和闭括号不落行首（挂在行尾，允许略微超宽），开括号不留在行尾；
单个词本身就超过宽度时才逐字硬拆；`\n` 强制分段。空文本或宽度不为正时返回空列表。

| 参数 | 说明 |
|------|------|
| `text` | 待断行的文字 |
| `measurer` | 量宽器（`TextMeasurer`） |
| `font_size` | 字号，原样交给量宽器 |
| `max_width` | 最大行宽，单位和量宽器给的一致 |
| `rules` | 断行规则；为 `None` 用默认规则 |

`WrapRules` 是冻结的 dataclass，三个字段都可以换：

| 字段 | 说明 |
|------|------|
| `token_pattern` | 分词正则，每个匹配算一个词，词内不拆。默认 `DEFAULT_TOKEN_PATTERN`：破折号短语、括号内容、英文数字串各算一个词，其余逐字 |
| `no_start` | 不能落在行首的字符。默认 `NO_LINE_START`（句读标点、闭括号） |
| `no_end` | 不能留在行尾的字符。默认 `NO_LINE_END`（开括号） |

```python
from pykunlun.text import WrapRules, wrap_text


class Ruler:
    """最简量宽器：每个字符算 1 个字宽。"""

    def text_length(self, text, fontsize=11):
        return len(text) * fontsize


rules = WrapRules(token_pattern=r"\S+|\s", no_start="", no_end="")   # 按空白分词，不管标点规则
wrap_text("尺寸（大）颜色", Ruler(), 1, 2, rules=rules)   # ['尺寸', '（大', '）颜', '色']
```

## translate - 翻译规则

不调模型，只做三件确定性的事：判断一段文字要不要翻、加载术语表、校验"原文-译文"对照。翻译本身由调用方完成。

默认值取的是"外文技术资料翻成中文"这个最常见的用法，但每一项都能由调用方指定。

### API 一览

| 函数 / 常量 | 说明 |
|------|------|
| `needs_translation(text, *, target="zh", min_len=2, keep_patterns=DEFAULT_KEEP_PATTERNS, target_script=None)` | 这段文字要不要翻 |
| `load_glossary(path, *, source_col=0, target_col=1, delimiter=None, comment="#", encoding="utf-8", skip_lines=0)` | 从术语表文件加载术语，返回 `{原文术语: 目标术语}` |
| `parse_glossary(lines, *, source_col=0, target_col=1, delimiter=None, comment="#", skip_lines=0)` | 同上，但行由调用方给（内存里的、接口返回的） |
| `check_translations(pairs, *, glossary=None, protect_patterns=DEFAULT_PROTECT_PATTERNS, ignore_patterns=(), target="zh", case_sensitive=False, field_keys=None)` | 校验译文：漏翻、受保护记号被改、术语不一致 |
| `DEFAULT_KEEP_PATTERNS` | 默认"保留不翻"的整串形态 |
| `DEFAULT_PROTECT_PATTERNS` | 默认"受保护记号"的提取正则 |
| `DEFAULT_FIELD_KEYS` | 对照条目各字段默认可接受的别名 |

### 判断要不要翻

```python
from pykunlun.text import needs_translation

needs_translation("Hello world")                          # True
needs_translation("中文")                                 # False —— 已是目标语言
needs_translation("PAD08-001"), needs_translation("100%")  # False, False —— 编码料号、纯数字
needs_translation("日本語のテキスト", target="ja")          # False
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `text` | str | 是 | - | 待判断的原文 |
| `target` | str | 否 | `"zh"` | 目标语言代码。只对非拉丁字母系的目标语言有效（中文、日文、韩文、俄文、阿拉伯文、泰文等），英文、法文这类查不到就不做"已是目标语言"的判断 |
| `min_len` | int | 否 | `2` | 去掉首尾空白后的最短长度，短于它视为无需翻译 |
| `keep_patterns` | Sequence[str] | 否 | 见下 | 整串匹配即保留不翻的正则；传空序列关闭这项过滤 |
| `target_script` | str \| None | 否 | `None` | 目标语言文字的字符类（正则字符类内容，不带方括号）；给了就覆盖按 `target` 查表的结果，内置表里没有的语言用它 |

默认的 `keep_patterns` 是 `DEFAULT_KEEP_PATTERNS`：含数字的纯符号数字串（`100%`、`240 gsm` 这种写法里的数字与符号）、含数字的大写编码（`PAD08-001`、`2XL`）、单个大写字母（表头的 A、B 列号）。全大写的普通词（`TECHPACK`）不算编码，需要翻译。

返回 `bool`。空白字符串返回 `False`。

### 加载术语表

```python
from pathlib import Path

from pykunlun.text import load_glossary

Path("glossary.txt").write_text(
    "# 术语表\nFrench terry\t法式毛圈布\nStyle No.\t款号\n", encoding="utf-8"
)
glossary = load_glossary("glossary.txt")   # 每行"原文<Tab>译文"，# 开头的行是注释
glossary                                  # {'French terry': '法式毛圈布', 'Style No.': '款号'}
```

这是术语表文件的内容（输入），一行一条术语：

```text
# 术语表
French terry	法式毛圈布
Style No.	款号
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `path` | str \| Path | 是 | - | 术语表文件路径 |
| `source_col` | int | 否 | `0` | 原文术语所在列，从 0 起 |
| `target_col` | int | 否 | `1` | 目标术语所在列，从 0 起 |
| `delimiter` | str \| None | 否 | `None` | 列分隔符；为 `None` 按行自动判断，有制表符用制表符，否则用逗号 |
| `comment` | str | 否 | `"#"` | 注释行前缀 |
| `encoding` | str | 否 | `"utf-8"` | 文件编码 |
| `skip_lines` | int | 否 | `0` | 开头跳过几行，术语表带表头时用 |

返回"原文术语 → 目标术语"字典，同一术语多次出现时后者覆盖前者。
某行列数不足或原文术语为空时抛 `ValueError`，错误信息带行号（跳过的行也计入）：

```text
ValueError: 术语表第 2 行列数不足或缺原文术语: '只有一列'
```

行已经在内存里（接口返回的、调用方拼出来的）就用 `parse_glossary`，参数去掉 `path` 和 `encoding`，其余相同：

```python
from pykunlun.text import parse_glossary

lines = ["译文,原文", "毛圈布,French terry", "帽子,Hood"]          # 译文在前、原文在后，还带表头
parse_glossary(lines, source_col=1, target_col=0, skip_lines=1)  # {'French terry': '毛圈布', 'Hood': '帽子'}
```

两个函数都只做简单的按分隔符拆列，不处理带引号的 CSV（逗号包在引号里的那种）；那种文件先用 `csv` 模块拆好列，再自己组字典。

### 检查译文

模型交回译文后，交稿前过一遍检查：

```python
from pathlib import Path

from pykunlun.text import check_translations, load_glossary

Path("glossary.txt").write_text(
    "# 术语表\nFrench terry\t法式毛圈布\nStyle No.\t款号\n", encoding="utf-8"
)
report = check_translations(
    [
        {"id": "t1", "source": "French terry fabric", "target": "毛圈布面料"},  # 没用术语
        {"id": "t2", "source": "Washing chip pocket", "target": "Washing chip pocket"},  # 原样没翻
        {"id": "t3", "source": "Weight: 240 gsm", "target": "克重：240 克"},  # 正常
    ],
    glossary=load_glossary("glossary.txt"),
)
report["unchanged"], report["glossary"]   # ['t2'], [{'id': 't1', 'term': 'French terry', 'expected': '法式毛圈布'}]
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `pairs` | Iterable[Mapping] | 是 | - | 对照条目，每项含编号、原文、译文三个字段，字段名见 `field_keys`；缺编号时按出现顺序的序号补 |
| `glossary` | Mapping[str, str] \| None | 否 | `None` | 术语表，通常来自 `load_glossary`；为 `None` 跳过术语检查 |
| `protect_patterns` | Sequence[str] | 否 | 见下 | 从原文里提取"受保护记号"的正则（`findall`），译文里找不到对应记号即报出；传空序列关闭这项检查 |
| `ignore_patterns` | Sequence[str] | 否 | `()` | 命中（整串匹配）即不保护的记号形态，如版本号、字母序号 |
| `target` | str | 否 | `"zh"` | 目标语言，用于判断"译文与原文相同"是否算漏翻 |
| `case_sensitive` | bool | 否 | `False` | 记号与术语比对是否区分大小写 |
| `field_keys` | Mapping[str, Sequence[str]] \| None | 否 | `None` | 对照条目的字段名，每个字段给一组按优先级排列的别名；可以写的键是 `id` / `source` / `target`，给了的覆盖默认，没给的沿用默认 |

默认的 `protect_patterns` 是 `DEFAULT_PROTECT_PATTERNS`：带小数和百分号的数字、字母数字混合的编码（`PAD08-001`、`2XL`、`3XL`）。
比对时忽略空白和分隔符，`PAD08-001` 在译文里写成 `PAD08 - 001` 不算问题。
单个字符的记号（孤立的 `5`）容易被正常的单位换写吞掉，不参与检查。

默认的字段别名是 `DEFAULT_FIELD_KEYS`：编号 `id` / `key` / `index`，原文 `source` / `src` / `text` / `original`，
译文 `target` / `zh` / `translation` / `dst`。字段名不一样的数据，用 `field_keys` 换：

```python
from pykunlun.text import check_translations

pairs = [{"no": "1", "en": "Hood"}, {"no": "2", "en": "Hood", "cn": "帽子"}]
names = {"id": ("no",), "source": ("en",), "target": ("cn",)}
report = check_translations(pairs, field_keys=names)
report["missing"], report["problem_count"], report["total"]   # ['1'], 1, 2
```

返回报告字典：

| 键 | 类型 | 说明 |
|----|------|------|
| `total` | int | 条目总数 |
| `problem_count` | int | 有问题的条目数 |
| `missing` | list | 没有译文字段的编号 |
| `empty` | list | 译文是空白的编号 |
| `unchanged` | list | 译文与原文相同、且原文需要翻译的编号 |
| `token_mismatch` | list[dict] | 每项 `id`（编号）、`missing`（译文里缺的记号列表） |
| `glossary` | list[dict] | 每项 `id`、`term`（原文里出现的术语）、`expected`（术语表里的译法） |

`pairs` 为空时各列表为空、`total` 为 0。

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| 英文翻法文，`needs_translation` 对法文也返回 `True` | "已是目标语言"只按字符集判断，拉丁字母系的目标语言分辨不出来 | 这类语言别用 `needs_translation` 做"是否已翻"的判断，交给 `check_translations` 的 `unchanged` |
| 原文里的单个数字被改了（`Qty 5` 译成 `数量 6`），没被报出来 | 单字符记号不参与检查，免得正常的单位换写被误报 | 这类只能靠调用方自查；多位的数字、编码照常检查 |
| 术语表第一行是表头，被当成了一条术语 | 默认不跳任何行 | 加 `skip_lines=1` |
