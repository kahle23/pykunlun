"""
几何：矩形与线段计算。不认识任何业务对象的纯几何，输入输出只有数字。

矩形一律写作 ``[x0, y0, x1, y1]``，表格线写作 ``[x0, y, x1]``（横线）/ ``[x, y0, y1]``（竖线）；
两头高度（横线）或横坐标（竖线）不一样的线，可以四个数都给：``[x0, y0, x1, y1]``，目前 :func:`linked_lines` 认这种写法。
本模块只做数值计算，不关心原点和单位，也不依赖任何绘图库。
"""

from collections.abc import Iterable, Sequence
from typing import TypeVar


# region ======== 外接与取整 ========
def union_rects(rects: Iterable[Sequence[float]]) -> list[float] | None:
    """
    求一组矩形的外接矩形。

    Args:
        rects: 矩形序列，每个写作 ``[x0, y0, x1, y1]``。

    Returns:
        外接矩形 ``[x0, y0, x1, y1]``；入参为空时返回 None。
    """
    x0 = y0 = float("inf")
    x1 = y1 = float("-inf")
    for rect in rects:
        x0, y0 = min(x0, rect[0]), min(y0, rect[1])
        x1, y1 = max(x1, rect[2]), max(y1, rect[3])
    if x0 > x1:
        return None
    return [x0, y0, x1, y1]


def round_rect(rect: Sequence[float], round_to: int) -> list[float]:
    """
    把矩形转成保留指定小数位的列表。

    Args:
        rect: 矩形 ``[x0, y0, x1, y1]``，多出来的分量丢掉。
        round_to: 保留的小数位。

    Returns:
        四个浮点数组成的列表。
    """
    return [round(float(v), round_to) for v in rect[:4]]


# endregion


# region ======== 线段 ========
H = TypeVar("H", bound=Sequence[float])
V = TypeVar("V", bound=Sequence[float])


def linked_lines(hlines: Iterable[H], vlines: Iterable[V], *, tol: float = 2.5) -> tuple[list[H], list[V]]:
    """
    筛出互相搭得上的表格线：一条线的两头都挨着垂直方向的线，才算表格的一部分。

    标题下的装饰线、孤立的分隔线两头什么都不挨着，却会和旁边的表格线一起把正文圈成"格子"，归格之前先筛掉它们。
    线的一个头在 ``tol`` 以内碰到垂直方向的线（端点相接、T 形相接都算）就是挨着。

    Args:
        hlines: 横线，每条 ``[x0, y, x1]``；两头高度不一样的（扫描件上略歪的线）写 ``[x0, y0, x1, y1]``。
        vlines: 竖线，每条 ``[x, y0, y1]``；两头横坐标不一样的写 ``[x0, y0, x1, y1]``。
        tol: 判断两头挨着的最大距离。

    Returns:
        过滤后的 ``(横线列表, 竖线列表)``，元素原样、顺序不变。
    """
    rows, cols = list(hlines), list(vlines)
    row_ends = [_row_ends(row) for row in rows]
    col_ends = [_col_ends(col) for col in cols]

    def on_column(x: float, y: float) -> bool:
        """
        横线的一个头 ``(x, y)`` 有没有竖线接上：竖线纵向够得到这个高度，并且在那个高度上离它不远。
        """
        return any(
            s0 - tol <= y <= s1 + tol and abs(_cross(y, s0, p0, s1, p1) - x) <= tol for s0, p0, s1, p1 in col_ends
        )

    def on_row(x: float, y: float) -> bool:
        """
        竖线的一个头 ``(x, y)`` 有没有横线接上。
        """
        return any(
            s0 - tol <= x <= s1 + tol and abs(_cross(x, s0, p0, s1, p1) - y) <= tol for s0, p0, s1, p1 in row_ends
        )

    kept_rows: list[H] = [
        row for row, (x0, y0, x1, y1) in zip(rows, row_ends, strict=True) if on_column(x0, y0) and on_column(x1, y1)
    ]
    kept_cols: list[V] = [
        col for col, (y0, x0, y1, x1) in zip(cols, col_ends, strict=True) if on_row(x0, y0) and on_row(x1, y1)
    ]
    return kept_rows, kept_cols


def _row_ends(line: Sequence[float]) -> tuple[float, float, float, float]:
    """
    横线的两个头 ``(x0, y0, x1, y1)``：三个数的写法两头同高。
    """
    return (line[0], line[1], line[2], line[1]) if len(line) == 3 else (line[0], line[1], line[2], line[3])


def _col_ends(line: Sequence[float]) -> tuple[float, float, float, float]:
    """
    竖线的两个头 ``(y0, x0, y1, x1)``：三个数的写法两头同宽。
    """
    return (line[1], line[0], line[2], line[0]) if len(line) == 3 else (line[1], line[0], line[3], line[2])


def _cross(position: float, start: float, value0: float, end: float, value1: float) -> float:
    """
    沿一条线走到 ``position`` 时，另一条坐标轴上的值（两个头之间线性插值）。
    """
    return value0 if end == start else value0 + (value1 - value0) * (position - start) / (end - start)


def enclosing_rect(
    x: float,
    y: float,
    hlines: Iterable[Sequence[float]],
    vlines: Iterable[Sequence[float]],
    *,
    tol: float = 0.5,
) -> list[float] | None:
    """
    找被表格线围住、包含某个点的那一个格子。

    左、右边界是离这个点最近、并且纵向覆盖得到它的两条竖线；上、下边界是横向覆盖得到它的两条横线。
    每个点各找各的，所以合并单元格、同一页上几张列宽不同的表格，得到的都是各自真实的格子，
    不会被别的表格的线切碎。

    四条边缺任何一条（标题下只有一条线、两侧没有竖线）返回 ``None``：这个点不在格子里。
    点正好压在一条线上（删除线）也算不在格子里。

    Args:
        x: 点的横坐标。
        y: 点的纵坐标。
        hlines: 横线，每条 ``[x0, y, x1]``。
        vlines: 竖线，每条 ``[x, y0, y1]``。
        tol: 判定"线够得着这个点"和"点压在线上"的容差。

    Returns:
        格子 ``[x0, y0, x1, y1]``；不在格子里返回 ``None``。
    """

    def flanking(lines: Iterable[Sequence[float]], along: float, across: float) -> tuple[float, float] | None:
        """
        覆盖得到 ``along`` 的线里，横跨 ``across`` 两侧最近的两条线各自的位置。
        """
        low, high = None, None
        for start, position, end in lines:
            if not start - tol <= along <= end + tol:
                continue
            if abs(position - across) <= tol:
                return None  # 点正压在线上
            if position < across:
                low = position if low is None else max(low, position)
            else:
                high = position if high is None else min(high, position)
        return (low, high) if low is not None and high is not None else None

    rows = flanking([(x0, ly, x1) for x0, ly, x1 in hlines], x, y)  # 横线：沿着 x 覆盖得到这个点，分上下
    cols = flanking([(y0, lx, y1) for lx, y0, y1 in vlines], y, x)  # 竖线：沿着 y 覆盖得到这个点，分左右
    if rows is None or cols is None:
        return None
    return [cols[0], rows[0], cols[1], rows[1]]


# endregion
