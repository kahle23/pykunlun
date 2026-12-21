"""
版面相关的纯文字处理：文字框归格与合并、从文字框估字号、按宽度断行。

都是不调模型的确定性计算：输入是带 ``bbox`` / ``text`` 的文字项字典或一段字符串，输出还是
纯字典、字符串列表，文字项从哪来都行（OCR、PDF 文字层、看图识别、别的排版引擎）。
矩形一律写作 ``[x0, y0, x1, y1]``，按左上角原点、y 向下的坐标理解（谁在上、谁在右、谁先读）；
单位不限，和间距、行宽参数一致即可。

矩形的外接框、取整来自 :mod:`pykunlun.math.geometry`，本模块不自己算几何。带场景知识的文字处理
留在上层应用包里；上层包要用这里的函数，直接从 pykunlun 导入。
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from pykunlun.math.geometry import enclosing_rect, round_rect, union_rects


# region ======== 归格与合并 ========
def group_cells(
    items: Sequence[dict[str, Any]],
    grid: dict[str, Any],
    *,
    anchor: str = "center",
    joiner: str = " ",
    min_lines: int = 2,
    edge_tol: float = 1.0,
    round_to: int = 1,
) -> dict[str, Any]:
    """
    按行列边界把文字项归进表格格子。

    Args:
        items: 文字项列表，每项至少含 ``bbox`` 与 ``text``。
        grid: 行列边界，含 ``x``（列边界）与 ``y``（行边界）两个升序列表，通常来自表格线检测，也可以自己给。
        anchor: 用文字框的哪个点定位格子：``center`` 中心点 / ``topleft`` 左上角。
        joiner: 同一格内多段文字的连接符。
        min_lines: 成网格所需的最少列线数与行线数，不足则不归格、全部算散文字。
        edge_tol: 最外侧格子向外放宽的容差。
        round_to: 坐标保留的小数位。

    Returns:
        ``cells`` 格子列表（按行列排序，每项含 ``row`` / ``col``、格边界 ``rect``、文字外框 ``bbox``、
        ``text``、成员下标 ``item_indices``）、``free`` 不在任何格内的文字项、``grid`` 传入的边界。
    """
    xs: Sequence[float] = grid.get("x") or []
    ys: Sequence[float] = grid.get("y") or []
    if len(xs) < min_lines or len(ys) < min_lines:
        return {"cells": [], "free": list(items), "grid": grid}

    buckets: dict[tuple[int, int], list[int]] = {}
    free: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        bbox = item["bbox"]
        px, py = ((bbox[0] + bbox[2]) / 2, (bbox[1] + bbox[3]) / 2) if anchor == "center" else (bbox[0], bbox[1])
        col = _interval_index(xs, px, edge_tol)
        row = _interval_index(ys, py, edge_tol)
        if col is None or row is None:
            free.append(item)
        else:
            buckets.setdefault((row, col), []).append(index)

    cells: list[dict[str, Any]] = []
    for (row, col), indices in sorted(buckets.items()):
        members = sorted((items[i] for i in indices), key=lambda it: (it["bbox"][1], it["bbox"][0]))
        cells.append(
            {
                "row": row,
                "col": col,
                "rect": round_rect([xs[col], ys[row], xs[col + 1], ys[row + 1]], round_to),
                "bbox": round_rect(union_rects(m["bbox"] for m in members) or [0, 0, 0, 0], round_to),
                "text": joiner.join(m["text"] for m in members),
                "item_indices": sorted(indices),
            }
        )
    return {"cells": cells, "free": free, "grid": grid}


def group_cells_by_lines(
    items: Sequence[dict[str, Any]],
    hlines: Sequence[Sequence[float]],
    vlines: Sequence[Sequence[float]],
    *,
    joiner: str = " ",
    tol: float = 0.5,
    round_to: int = 1,
) -> dict[str, Any]:
    """
    按表格线段把文字项归进各自真实的格子。

    :func:`group_cells` 拿的是全部线合并出来的一套行列边界：同一页上有几张列宽不同的表格、或者有合并单元格时，
    切出来的格子会比真实的窄。这里逐项去找"围着这个文字的四条线"（:func:`~pykunlun.math.geometry.enclosing_rect`），
    落在同一个格子里的文字归成一块，格子边界就是真实的格子。

    Args:
        items: 文字项列表，每项至少含 ``bbox`` 与 ``text``。
        hlines: 横线，每条 ``[x0, y, x1]``。
        vlines: 竖线，每条 ``[x, y0, y1]``。
        joiner: 同一格内多段文字的连接符。
        tol: 判定线够不够得着文字、文字是不是压在线上的容差。
        round_to: 坐标保留的小数位。

    Returns:
        ``cells`` 格子列表（按先上后左排序，每项含 ``row`` / ``col``（上边界、左边界在各自方向所有线里的排位）、
        格边界 ``rect``、文字外框 ``bbox``、``text``、成员下标 ``item_indices``）、``free`` 不在任何格里的文字项、
        ``grid`` 用到的线位置。
    """
    buckets: dict[tuple[float, ...], list[int]] = {}
    free: list[dict[str, Any]] = []
    for index, item in enumerate(items):
        x0, y0, x1, y1 = item["bbox"]
        rect = enclosing_rect((x0 + x1) / 2, (y0 + y1) / 2, hlines, vlines, tol=tol)
        if rect is None:
            free.append(item)
        else:
            buckets.setdefault(tuple(rect), []).append(index)

    xs = sorted({line[0] for line in vlines})
    ys = sorted({line[1] for line in hlines})
    cells: list[dict[str, Any]] = []
    for (left, top, right, bottom), indices in buckets.items():
        members = sorted((items[i] for i in indices), key=lambda it: (it["bbox"][1], it["bbox"][0]))
        cells.append(
            {
                "row": ys.index(top),
                "col": xs.index(left),
                "rect": round_rect([left, top, right, bottom], round_to),
                "bbox": round_rect(union_rects(m["bbox"] for m in members) or [0, 0, 0, 0], round_to),
                "text": joiner.join(m["text"] for m in members),
                "item_indices": sorted(indices),
            }
        )
    cells.sort(key=lambda c: (c["rect"][1], c["rect"][0]))
    return {"cells": cells, "free": free, "grid": {"x": xs, "y": ys}}


def _interval_index(bounds: Sequence[float], value: float, edge_tol: float) -> int | None:
    """
    判断文字框的定位点落在第几个格子区间：``bounds[i] <= value < bounds[i+1]`` 对应下标 i。

    Args:
        bounds: 升序边界坐标。
        value: 待定位的坐标。
        edge_tol: 最外两侧区间向外放宽的容差，容忍贴边的文字。

    Returns:
        区间下标；不在任何区间内返回 None。
    """
    last = len(bounds) - 2
    for i in range(last + 1):
        low = bounds[i] - (edge_tol if i == 0 else 0)
        high = bounds[i + 1] + (edge_tol if i == last else 0)
        if low <= value < high:
            return i
    return None


def merge_boxes(
    items: Sequence[dict[str, Any]],
    *,
    gap_x: float = 6.0,
    gap_y: float = 3.0,
    align_tol: float = 3.0,
    overlap_ratio: float = 0.5,
    joiner: str = " ",
    row_joiner: str = "\n",
) -> list[dict[str, Any]]:
    """
    把零碎的文字框合并成行，再把相邻行合并成段。

    同一行：上下有重叠（重叠高度不低于较矮者的一半）且水平间距不超过 ``gap_x``。
    同一段：上一行的底边与下一行的顶边间距不超过 ``gap_y``，并且水平方向有重叠或左边界对齐。

    Args:
        items: 文字项列表，每项至少含 ``bbox`` 与 ``text``；带 ``dir``（书写方向，单位向量，横排为 ``[1, 0]``；
            OCR、PDF 文字层按行取出的结果通常会带）时，侧排的文字转到自己的方向上合并，行序、分段都按它
            自己的样子来，合并完再转回原坐标。
        gap_x: 同一行相邻两段的最大水平间距。
        gap_y: 相邻两行的最大竖直间距。
        align_tol: 判定"左边界对齐"和"允许轻微重叠"的容差。
        overlap_ratio: 判定同一行所需的最小上下重叠比例（占较矮者的高度）。
        joiner: 同一行内各段的连接符。
        row_joiner: 行与行之间的连接符。

    Returns:
        合并后的块列表，按先上后左排序。每项含 ``bbox``、``text``、成员下标 ``item_indices``。
    """
    groups: dict[tuple[float, float], list[int]] = {}
    for index, item in enumerate(items):
        groups.setdefault(_direction(item), []).append(index)

    blocks: list[dict[str, Any]] = []
    for direction, indices in groups.items():
        frame = [
            items[i] if direction == (1.0, 0.0) else {**items[i], "bbox": _turn(items[i]["bbox"], direction)}
            for i in indices
        ]
        for block in _merge_upright(frame, gap_x, gap_y, align_tol, overlap_ratio, joiner, row_joiner):
            block["item_indices"] = [indices[i] for i in block["item_indices"]]
            if direction != (1.0, 0.0):
                block["bbox"] = _turn(block["bbox"], (direction[0], -direction[1]))  # 转回原坐标
            blocks.append(block)
    blocks.sort(key=lambda b: (b["bbox"][1], b["bbox"][0]))
    return blocks


def _merge_upright(
    items: Sequence[dict[str, Any]],
    gap_x: float,
    gap_y: float,
    align_tol: float,
    overlap_ratio: float,
    joiner: str,
    row_joiner: str,
) -> list[dict[str, Any]]:
    """
    :func:`merge_boxes` 的主体：合并一组都朝右写的文字项。

    Args:
        items: 同一个书写方向的文字项（已转到朝右的坐标系里）。
        gap_x: 同一行相邻两段的最大水平间距。
        gap_y: 相邻两行的最大竖直间距。
        align_tol: 判定"左边界对齐"和"允许轻微重叠"的容差。
        overlap_ratio: 判定同一行所需的最小上下重叠比例（占较矮者的高度）。
        joiner: 同一行内各段的连接符。
        row_joiner: 行与行之间的连接符。

    Returns:
        合并后的块列表，``item_indices`` 是在这组 ``items`` 里的下标。
    """
    rows: list[list[int]] = []
    ordered = sorted(range(len(items)), key=lambda i: (items[i]["bbox"][1], items[i]["bbox"][0]))
    for index in ordered:
        if rows and _same_row(items[rows[-1][-1]], items[index], gap_x, overlap_ratio):
            rows[-1].append(index)
        else:
            rows.append([index])

    blocks: list[dict[str, Any]] = []
    for row in rows:
        rect = union_rects(items[i]["bbox"] for i in row)
        assert rect is not None  # 行内至少一个成员，外接矩形必然存在
        previous = blocks[-1]["bbox"] if blocks else None
        if previous is not None and _same_block(previous, rect, gap_y, align_tol):
            previous[0], previous[1] = min(previous[0], rect[0]), min(previous[1], rect[1])
            previous[2], previous[3] = max(previous[2], rect[2]), max(previous[3], rect[3])
            blocks[-1]["text"] += row_joiner + joiner.join(items[i]["text"] for i in row)
            blocks[-1]["item_indices"].extend(row)
        else:
            blocks.append(
                {
                    "bbox": list(rect),
                    "text": joiner.join(items[i]["text"] for i in row),
                    "item_indices": list(row),
                }
            )
    return blocks


def _direction(item: dict[str, Any]) -> tuple[float, float]:
    """
    取文字项的书写方向并取整，用来把同向的文字分到一组。

    Args:
        item: 文字项，可含 ``dir``；没有的当作朝右写。

    Returns:
        ``(dx, dy)``，三位小数。
    """
    dx, dy = item.get("dir", (1.0, 0.0))
    return round(float(dx), 3), round(float(dy), 3)


def _turn(box: Sequence[float], direction: Sequence[float]) -> list[float]:
    """
    把外接框转到一个新的坐标系里：让 ``direction`` 这个书写方向在新坐标系里朝右。

    传 ``(dx, -dy)`` 就是反过来转。原点不动，所以位置不会漂。

    Args:
        box: 外接框 ``[x0, y0, x1, y1]``。
        direction: 书写方向向量 ``(dx, dy)``，单位向量。

    Returns:
        转过去之后的外接框。
    """
    dx, dy = float(direction[0]), float(direction[1])
    xs = [dx * x + dy * y for x, y in ((box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3]))]
    ys = [-dy * x + dx * y for x, y in ((box[0], box[1]), (box[2], box[1]), (box[2], box[3]), (box[0], box[3]))]
    return [min(xs), min(ys), max(xs), max(ys)]


def _same_row(left: dict[str, Any], right: dict[str, Any], gap_x: float, overlap_ratio: float) -> bool:
    """
    判断后一个文字框是否与前一个落在同一行。

    Args:
        left: 前一个文字项（按先上后左排序中更靠前的）。
        right: 后一个文字项。
        gap_x: 最大水平间距。
        overlap_ratio: 最小上下重叠比例。

    Returns:
        同一行返回 True。
    """
    a: list[float] = left["bbox"]
    b: list[float] = right["bbox"]
    overlap = min(a[3], b[3]) - max(a[1], b[1])
    gap = b[0] - a[2]
    return overlap >= overlap_ratio * min(a[3] - a[1], b[3] - b[1]) and -overlap_ratio * (a[3] - a[1]) <= gap <= gap_x


def _same_block(upper: Sequence[float], lower: Sequence[float], gap_y: float, align_tol: float) -> bool:
    """
    判断下一行是否接在已有段的末尾。

    Args:
        upper: 已有段的外框。
        lower: 下一行的外框。
        gap_y: 最大竖直间距。
        align_tol: 允许的轻微上下重叠与左边界对齐容差。

    Returns:
        属于同一段返回 True。
    """
    gap = lower[1] - upper[3]
    overlap_x = min(upper[2], lower[2]) - max(upper[0], lower[0])
    return -align_tol <= gap <= gap_y and (overlap_x > 0 or abs(lower[0] - upper[0]) <= align_tol)


# endregion


# region ======== 字号估算 ========
# 文字框的高度约为字号的多少倍：OCR 的行框连同行高方向上的留白一起框进来，贴墨迹的紧框只到笔画为止。
BOX_RATIOS = {"line": 1.3, "ink": 0.85}


def font_size_from_box(height: float, lines: int = 1, *, box: str = "line", round_to: int = 2) -> float:
    """
    从文字框的高度估字号。

    OCR、看图识别的结果只有位置没有字号，排版时要的字号从这里近似：多行的框先按行数摊成一行，
    再按框的种类折算。``line`` 是 OCR 的行框（连同行高方向上的留白一起框进来，常见印刷体下高度约为字号的
    1.3 倍）；``ink`` 是贴着墨迹的紧框（只有大写、数字的行偏矮，带降部的行偏高，取常见混排的均值 0.85）。
    两个倍数都是经验值，±15% 以内当正常。

    Args:
        height: 文字框的高度。
        lines: 框里有几行文字；不大于 1 按 1 行算。
        box: 框的种类：``line`` / ``ink``。
        round_to: 结果保留的小数位。

    Returns:
        估算的字号；高度不为正时返回 0。

    Raises:
        ValueError: ``box`` 不是认识的种类时抛出。
    """
    if box not in BOX_RATIOS:
        raise ValueError(f"box 只能是 {' / '.join(BOX_RATIOS)} 之一，实际: {box!r}")
    if height <= 0:
        return 0.0
    return round(height / max(lines, 1) / BOX_RATIOS[box], round_to)


# endregion


# region ======== 断行 ========
# 断行的分词规则：破折号短语、括号内容、英文数字串各算一个词，其余逐字。
DEFAULT_TOKEN_PATTERN = r" - |（[^）]{1,14}）|\([^)]{1,24}\)|[A-Za-z0-9][A-Za-z0-9%*./+\-×xX&²³°:]*|."
# 不能落在行首的标点、不能留在行尾的标点。
NO_LINE_START = "，。；：、）】！？%·,.;:!?)]}”’"
NO_LINE_END = '（【([{"“‘'


class TextMeasurer(Protocol):
    """
    量宽器协议：能告诉一段文字在某个字号下有多宽。

    任何有 ``text_length(text, fontsize=...)`` 方法的对象都算：排版引擎的字体对象、测试里的假量宽器，
    有这个方法就能传给 :func:`wrap_text`。
    """

    def text_length(self, text: str, fontsize: float = 11) -> float:
        """
        返回 ``text`` 在 ``fontsize`` 下的宽度，单位与调用方给的行宽一致。
        """
        ...


@dataclass(frozen=True)
class WrapRules:
    """
    断行规则。

    Attributes:
        token_pattern: 分词正则，每个匹配算一个词，词内不拆。
        no_start: 不能落在行首的字符。
        no_end: 不能留在行尾的字符。
    """

    token_pattern: str = DEFAULT_TOKEN_PATTERN
    no_start: str = NO_LINE_START
    no_end: str = NO_LINE_END


def wrap_text(
    text: str,
    measurer: TextMeasurer,
    font_size: float,
    max_width: float,
    *,
    rules: WrapRules | None = None,
) -> list[str]:
    """
    按宽度断行，照顾中英混排的阅读习惯。

    英文数字串、括号内容整体不拆；句读标点和闭括号不落行首（挂在行尾，允许略微超宽），开括号不留在行尾；
    单个词本身就超过宽度时才逐字硬拆；``\\n`` 强制分段。

    Args:
        text: 待断行的文字。
        measurer: 量宽器（:class:`TextMeasurer`）。
        font_size: 字号，原样交给量宽器。
        max_width: 最大行宽。
        rules: 断行规则；为 None 时用默认规则。

    Returns:
        行列表；空文本或宽度不为正时返回空列表。
    """
    if max_width <= 0:
        return []
    rule = rules if rules is not None else WrapRules()
    lines: list[str] = []
    for paragraph in str(text).split("\n"):
        atoms = _split_wide(
            _group_tokens(re.findall(rule.token_pattern, paragraph), rule), measurer, font_size, max_width, rule
        )
        lines.extend(_fill_lines(atoms, measurer, font_size, max_width, rule))
    return lines


def _group_tokens(tokens: Sequence[str], rules: WrapRules) -> list[str]:
    """
    把不能被行尾拆开的词组合并：开括号跟后面的词。

    句读标点不并进前面的词，单独留成一个词组，由装行那一步决定是挂行尾还是另起一行。

    Args:
        tokens: 分词结果。
        rules: 断行规则。

    Returns:
        合并后的词组列表。
    """
    groups: list[str] = []
    for token in tokens:
        if not token:
            continue
        if groups and groups[-1][-1] in rules.no_end:
            groups[-1] += token
        else:
            groups.append(token)
    return groups


def _split_wide(
    groups: Sequence[str], measurer: TextMeasurer, font_size: float, max_width: float, rules: WrapRules
) -> list[str]:
    """
    把本身超过行宽的词组按最长可行前缀硬拆；词组末尾的句读标点先单独拆出来。

    Args:
        groups: 合并后的词组。
        measurer: 量宽器。
        font_size: 字号。
        max_width: 最大行宽。
        rules: 断行规则。

    Returns:
        每个都不超过行宽的词组列表（单字仍可能超宽）。
    """
    atoms: list[str] = []
    for group in groups:
        if measurer.text_length(group, fontsize=font_size) <= max_width:
            atoms.append(group)
            continue
        tail = ""
        while len(group) > 1 and group[-1] in rules.no_start:
            tail, group = group[-1] + tail, group[:-1]
        while len(group) > 1 and measurer.text_length(group, fontsize=font_size) > max_width:
            low, high = 1, len(group) - 1
            while low < high:
                middle = (low + high + 1) // 2
                if measurer.text_length(group[:middle], fontsize=font_size) <= max_width:
                    low = middle
                else:
                    high = middle - 1
            atoms.append(group[:low])
            group = group[low:]
        atoms.append(group)
        if tail:
            atoms.append(tail)
    return atoms


def _fill_lines(
    atoms: Sequence[str], measurer: TextMeasurer, font_size: float, max_width: float, rules: WrapRules
) -> list[str]:
    """
    贪心装行：逐个词组往当前行里放，放不下就另起一行。

    以句读标点开头的词组例外：挂在当前行行尾、允许略微超宽，不让标点落到下一行开头。

    Args:
        atoms: 词组列表。
        measurer: 量宽器。
        font_size: 字号。
        max_width: 最大行宽。
        rules: 断行规则。

    Returns:
        行列表，行首行尾不带空白；本段没有可见字符时返回空列表。
    """
    lines: list[str] = []
    current, width = "", 0.0
    for atom in atoms:
        atom_width = float(measurer.text_length(atom, fontsize=font_size))
        if current.strip() and width + atom_width > max_width and atom[0] not in rules.no_start:
            lines.append(current.rstrip())
            current, width = "", 0.0
            if not atom.strip():
                continue
        current += atom
        width += atom_width
    if current.strip():
        lines.append(current.rstrip())
    return lines


# endregion
