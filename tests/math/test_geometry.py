"""
pykunlun.math.geometry 几何（矩形、线段）计算的单元测试。

覆盖：
  - :func:`union_rects`：外接矩形、空入参
  - :func:`round_rect`：保留小数位、多出来的分量丢掉
  - :func:`linked_lines`：围成格子的线留下、装饰线和开口线出局、T 形相接、容差
  - :func:`enclosing_rect`：各点找各自的格子、缺边或压线不算、容差
"""

from typing import ClassVar

from pykunlun.math import geometry


# region ======== 矩形 ========
class TestUnionRects:
    """
    外接矩形。
    """

    def test_bounding(self) -> None:
        assert geometry.union_rects([[0, 0, 10, 10], [5, 8, 20, 4]]) == [0, 0, 20, 10]

    def test_empty_returns_none(self) -> None:
        assert geometry.union_rects([]) is None


class TestRoundRect:
    """
    矩形取整。
    """

    def test_rounding(self) -> None:
        assert geometry.round_rect([1.23456, 2, 3.98765, 4.5], 2) == [1.23, 2.0, 3.99, 4.5]

    def test_extra_values_dropped(self) -> None:
        assert geometry.round_rect([1, 2, 3, 4, 99], 0) == [1.0, 2.0, 3.0, 4.0]


# endregion


# region ======== 线段 ========
class TestLinkedLines:
    """
    表格线筛选：两头都搭上垂直方向的线才留下。
    """

    def test_closed_table_kept_and_open_lines_dropped(self) -> None:
        """
        围成格子的留下；标题下的装饰线、只接上一头的"L"形线出局。
        """
        hlines, vlines = geometry.linked_lines(
            [[50, 100, 400], [50, 130, 400], [50, 160, 400], [50, 66, 545], [450, 100, 650]],
            [[50, 100, 160], [200, 100, 160], [400, 100, 160], [450, 100, 160]],
        )
        assert hlines == [[50.0, 100.0, 400.0], [50.0, 130.0, 400.0], [50.0, 160.0, 400.0]]
        assert vlines == [[50.0, 100.0, 160.0], [200.0, 100.0, 160.0], [400.0, 100.0, 160.0]]

    def test_t_junction_counts_as_linked(self) -> None:
        """
        T 形相接也算搭上：内部的短竖线上下两头都顶在横线上。
        """
        hlines, vlines = geometry.linked_lines([[0, 0, 100], [0, 50, 100]], [[0, 0, 50], [100, 0, 50], [40, 0, 50]])
        assert len(hlines) == 2 and len(vlines) == 3

    def test_gap_within_tolerance(self) -> None:
        """
        线和垂直方向差一点点（渲染、取整造成的）也算接上，超出容差就不算。
        """
        hlines = [[0, 0, 100], [0, 50, 100]]
        assert geometry.linked_lines(hlines, [[0, 2, 50], [98, 0, 50]]) == (
            [[0.0, 0.0, 100.0], [0.0, 50.0, 100.0]],
            [[0.0, 2.0, 50.0], [98.0, 0.0, 50.0]],
        )
        # 容差收紧到 1：两条横线的头离竖线 2，出局；竖线自己两头都正顶在横线上，照留（只筛一遍，不连锁）
        assert geometry.linked_lines(hlines, [[0, 2, 50], [98, 0, 50]], tol=1.0) == ([], [[98.0, 0.0, 50.0]])

    def test_tilted_lines_given_both_ends(self) -> None:
        """
        扫描件上略歪的线写成 [x0, y0, x1, y1]：两个头各自对上就算接上；同样的线按平均位置写成三个数，多半对不上。
        """
        hlines = [[4, 100, 104, 112], [5, 125, 105, 137], [6, 150, 106, 162]]
        vlines = [[4, 100, 6, 150], [54, 106, 56, 156], [104, 112, 106, 162]]
        assert geometry.linked_lines(hlines, vlines) == (hlines, vlines)
        assert geometry.linked_lines([[4, 106, 104], [5, 131, 105], [6, 156, 106]], vlines) == (
            [[5.0, 131.0, 105.0]],
            [[54, 106, 56, 156]],
        )
        # 底边短了一截，右头够不着右边的竖线：它出局；右边的竖线也因此只接上一头，一起出局
        assert geometry.linked_lines(hlines[:2] + [[6, 150, 90, 160]], vlines) == (hlines[:2], vlines[:2])

    def test_empty(self) -> None:
        assert geometry.linked_lines([], []) == ([], [])


class TestEnclosingRect:
    """
    找被表格线围住、包含某个点的那个格子。
    """

    HLINES: ClassVar[list[list[float]]] = [[0, 0, 60], [0, 10, 60], [0, 20, 60], [0, 30, 60], [0, 40, 60], [0, 50, 60]]
    VLINES: ClassVar[list[list[float]]] = [[0, 0, 20], [20, 0, 20], [40, 0, 20], [60, 0, 20], [0, 30, 50], [60, 30, 50]]

    def test_each_finds_its_own_cell(self) -> None:
        """
        上下两张列宽不同的表：各点各找各的边线，宽格不被上面的列线切碎。
        """
        assert geometry.enclosing_rect(10, 5, self.HLINES, self.VLINES) == [0, 0, 20, 10]
        assert geometry.enclosing_rect(30, 5, self.HLINES, self.VLINES) == [20, 0, 40, 10]
        assert geometry.enclosing_rect(17.5, 35, self.HLINES, self.VLINES) == [0, 30, 60, 40]

    def test_missing_side_or_on_a_line(self) -> None:
        """
        四条边缺一条（表间标题没有竖线）不在格子里；点压在线上（删除线）也不在格子里。
        """
        assert geometry.enclosing_rect(10, 25, self.HLINES, self.VLINES) is None
        assert geometry.enclosing_rect(80, 5, self.HLINES, self.VLINES) is None
        assert geometry.enclosing_rect(10, 10, self.HLINES, self.VLINES) is None

    def test_tolerance(self) -> None:
        """
        离线 0.1 的点默认算压线；容差收窄到 0.05 之后线够不着它，归进上面那格。
        """
        assert geometry.enclosing_rect(10, 9.9, self.HLINES, self.VLINES) is None
        assert geometry.enclosing_rect(10, 9.9, self.HLINES, self.VLINES, tol=0.05) == [0, 0, 20, 10]


# endregion
