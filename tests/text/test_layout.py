"""
pykunlun.text.layout 版面处理的单元测试。量宽用假量宽器，不依赖任何排版引擎。

覆盖：
  - :func:`group_cells`：按中心点归格、线不够不成网格、贴边容差
  - :func:`group_cells_by_lines`：按线段归进真实的格子，不被同页别的表格切碎；表外、压线的字算散文字
  - :func:`merge_boxes`：行内合并与分段、间距与连接符参数、侧排与横排混在一页
  - :func:`font_size_from_box`：OCR 行框与贴墨迹紧框的字号折算
  - :func:`wrap_text`：中英混排断行、标点规则、自定义规则
"""

import unicodedata
from typing import Any, ClassVar

import pytest

from pykunlun.text.layout import (
    DEFAULT_TOKEN_PATTERN,
    WrapRules,
    _interval_index,
    font_size_from_box,
    group_cells,
    group_cells_by_lines,
    merge_boxes,
    wrap_text,
)

SIZE = 10  # 假量宽器下的字号：一个全角字宽 10


class Ruler:
    """
    假量宽器：中日韩全角字符算一个字宽，其余（英文、数字、半角空格）算半个；宽度 = 字宽数 × 字号。
    """

    def text_length(self, text: str, fontsize: float = 11) -> float:
        return fontsize * sum(1.0 if unicodedata.east_asian_width(ch) in "WF" else 0.5 for ch in text)


# region ======== 归格 ========
class TestIntervalIndex:
    """
    归格用的私有零件：定位点落在第几个格子区间。
    """

    def test_inside(self) -> None:
        bounds = [0.0, 10.0, 20.0]
        assert _interval_index(bounds, 5.0, edge_tol=0.0) == 0
        assert _interval_index(bounds, 10.0, edge_tol=0.0) == 1  # 边界上的点归右边的区间
        assert _interval_index(bounds, -0.5, edge_tol=1.0) == 0 and _interval_index(bounds, 20.5, edge_tol=1.0) == 1

    def test_outside(self) -> None:
        bounds = [0.0, 10.0, 20.0]
        assert _interval_index(bounds, -1.5, edge_tol=1.0) is None
        assert _interval_index(bounds, 21.5, edge_tol=1.0) is None


class TestGroupCells:
    """
    文字框归格。
    """

    ITEMS: ClassVar[list[dict[str, Any]]] = [
        {"bbox": [0, 0, 10, 10], "text": "甲"},
        {"bbox": [12, 1, 19, 10], "text": "乙"},
        {"bbox": [1, 12, 9, 20], "text": "丙"},
        {"bbox": [40, 40, 50, 50], "text": "丁"},  # 网格外
    ]
    GRID: ClassVar[dict[str, Any]] = {"x": [0.0, 10.0, 20.0], "y": [0.0, 10.0, 20.0]}

    def test_by_center(self) -> None:
        """
        文字项按中心点归进行列区间，格外的进 free。
        """
        result = group_cells(self.ITEMS, self.GRID, joiner="|")
        assert [(c["row"], c["col"], c["text"], c["item_indices"]) for c in result["cells"]] == [
            (0, 0, "甲", [0]),
            (0, 1, "乙", [1]),
            (1, 0, "丙", [2]),
        ]
        assert result["cells"][1]["rect"] == [10.0, 0.0, 20.0, 10.0]
        assert result["cells"][1]["bbox"] == [12.0, 1.0, 19.0, 10.0]
        assert [f["text"] for f in result["free"]] == ["丁"]
        assert result["grid"] is self.GRID

    def test_too_few_lines_is_no_grid(self) -> None:
        """
        线不够不成网格：全是散文字。
        """
        result = group_cells(self.ITEMS, {"x": [0.0, 10.0], "y": []}, min_lines=2)
        assert result["cells"] == [] and result["free"] == self.ITEMS

    def test_edge_tol_pulls_in_borderline_text(self) -> None:
        """
        贴边的文字靠 edge_tol 收进来。
        """
        near_edge = [{"bbox": [0, 12, 3, 20], "text": "戊"}]  # 中心点在第一条线左边一点
        thin = {"x": [2.0, 22.0], "y": [2.0, 22.0]}
        assert group_cells(near_edge, thin, edge_tol=0)["free"] == near_edge
        assert group_cells(near_edge, thin, edge_tol=1.0)["cells"][0]["text"] == "戊"


class TestGroupCellsByLines:
    """
    按线段归进各自真实的格子。
    """

    # 上面一张三列的窄表（y 0~20），下面一张两列的宽表（y 30~50）；两张表的竖线位置不同
    HLINES: ClassVar[list[list[float]]] = [[0, 0, 60], [0, 10, 60], [0, 20, 60], [0, 30, 60], [0, 40, 60], [0, 50, 60]]
    VLINES: ClassVar[list[list[float]]] = [
        [0, 0, 20],
        [20, 0, 20],
        [40, 0, 20],
        [60, 0, 20],  # 上面的表：列线 0 / 20 / 40 / 60
        [0, 30, 50],
        [60, 30, 50],  # 下面的表：整行是合并单元格，只有两条边线
    ]

    def test_wide_cell_is_not_split_by_other_table(self) -> None:
        """
        下面那张表的整行宽格，不会被上面那张表的列线切碎。
        """
        items = [
            {"bbox": [22, 2, 38, 8], "text": "乙"},
            {"bbox": [2, 2, 18, 8], "text": "甲"},
            {"bbox": [5, 32, 30, 38], "text": "宽格里的字"},
            {"bbox": [5, 42, 30, 48], "text": "下一行"},
        ]
        result = group_cells_by_lines(items, self.HLINES, self.VLINES)
        assert [(c["rect"], c["text"], c["item_indices"]) for c in result["cells"]] == [
            ([0.0, 0.0, 20.0, 10.0], "甲", [1]),
            ([20.0, 0.0, 40.0, 10.0], "乙", [0]),
            ([0.0, 30.0, 60.0, 40.0], "宽格里的字", [2]),
            ([0.0, 40.0, 60.0, 50.0], "下一行", [3]),
        ]
        assert result["free"] == []
        assert result["cells"][2]["row"] == 3 and result["cells"][2]["col"] == 0  # 上边界、左边界的排位

    def test_text_outside_table_is_free(self) -> None:
        """
        两张表之间的标题（上下有线、两侧没竖线）和表外的字不在任何格子里。
        """
        between = [{"bbox": [5, 23, 30, 28], "text": "表间标题"}]
        outside = [{"bbox": [70, 2, 90, 8], "text": "表外"}]
        result = group_cells_by_lines(between + outside, self.HLINES, self.VLINES)
        assert result["cells"] == [] and result["free"] == between + outside

    def test_text_on_a_line_is_free(self) -> None:
        """
        字几乎压在一条线上（删除线）：算在线上，不在格子里；容差收窄到线够不着它，才归进上面的格子。
        """
        struck = [{"bbox": [5, 6.8, 15, 13], "text": "压线"}]  # 中心点离 y=10 的横线只有 0.1
        assert group_cells_by_lines(struck, self.HLINES, self.VLINES)["free"] == struck
        narrow = group_cells_by_lines(struck, self.HLINES, self.VLINES, tol=0.05)
        assert narrow["cells"][0]["rect"] == [0.0, 0.0, 20.0, 10.0]


# endregion


# region ======== 合并 ========
class TestMergeBoxes:
    """
    文字框合并。
    """

    def test_rows_then_blocks(self) -> None:
        """
        同一行的碎片先并成行，相邻且左对齐的行再并成段；隔得远的行不并。
        """
        items = [
            {"bbox": [10, 10, 30, 20], "text": "Washing"},
            {"bbox": [33, 10, 60, 20], "text": "chip"},
            {"bbox": [63, 10, 110, 20], "text": "pocket"},
            {"bbox": [10, 23, 90, 33], "text": "second line"},
            {"bbox": [10, 90, 80, 100], "text": "far away"},
        ]
        blocks = merge_boxes(items)
        assert [b["text"] for b in blocks] == ["Washing chip pocket\nsecond line", "far away"]
        assert blocks[0]["bbox"] == [10, 10, 110, 33]
        assert blocks[0]["item_indices"] == [0, 1, 2, 3]

    def test_gap_x_tightens_row(self) -> None:
        """
        水平间距门槛收紧：行内不再合并。
        """
        items = [{"bbox": [10, 10, 30, 20], "text": "Washing"}, {"bbox": [33, 10, 60, 20], "text": "chip"}]
        assert merge_boxes(items, gap_x=1)[0]["text"] == "Washing"

    def test_row_joiner(self) -> None:
        """
        行间连接符可以换。
        """
        items = [{"bbox": [10, 10, 30, 20], "text": "Washing"}, {"bbox": [10, 23, 90, 33], "text": "second line"}]
        assert merge_boxes(items, row_joiner=" ")[0]["text"] == "Washing second line"

    def test_directions_stay_apart(self) -> None:
        """
        横排、侧排混在一页：各并各的，块的外接框仍在原坐标里。
        """
        sideways = [
            {"bbox": [200, 60, 212, 140], "text": "First line here", "dir": [0.0, 1.0]},
            {"bbox": [186, 60, 198, 140], "text": "Second line here", "dir": [0.0, 1.0]},
        ]
        upright = [{"bbox": [20, 300, 80, 312], "text": "Upright line", "dir": [1.0, 0.0]}]
        blocks = merge_boxes(sideways + upright)
        assert [b["text"] for b in blocks] == ["First line here\nSecond line here", "Upright line"]
        assert blocks[0]["bbox"] == [186, 60, 212, 140]  # 转出去再转回来，位置不变
        assert blocks[0]["item_indices"] == [0, 1] and blocks[1]["item_indices"] == [2]


# endregion


# region ======== 字号估算 ========
class TestFontSizeFromBox:
    """
    从文字框高度估字号。
    """

    def test_line_box(self) -> None:
        """
        OCR 行框按 1.3 倍折算；多行的框按行数摊成一行。
        """
        assert font_size_from_box(13.0) == 10.0
        assert font_size_from_box(39.0, lines=3) == 10.0
        assert font_size_from_box(39.0, lines=0) == 30.0  # 行数不合法按 1 行算

    def test_ink_box(self) -> None:
        """
        贴墨迹的紧框按 0.85 倍折算。
        """
        assert font_size_from_box(8.5, box="ink") == 10.0

    def test_degenerate(self) -> None:
        """
        高度不为正返回 0；框的种类不认识报错。
        """
        assert font_size_from_box(0) == 0.0 and font_size_from_box(-3.0) == 0.0
        with pytest.raises(ValueError, match="box 只能是"):
            font_size_from_box(13.0, box="tight")


# endregion


# region ======== 断行 ========
class TestWrapText:
    """
    按宽度断行。
    """

    def test_cjk_and_latin(self) -> None:
        """
        中文按宽度断；英文词不拆；编码不拆；强制分段；超长词才硬拆；空输入返回空。
        """
        ruler = Ruler()
        two = ruler.text_length("水洗", fontsize=SIZE)
        assert wrap_text("水洗标袋", ruler, SIZE, two) == ["水洗", "标袋"]
        assert wrap_text("Washing chip pocket", ruler, SIZE, ruler.text_length("Washing chip", fontsize=SIZE)) == [
            "Washing chip",
            "pocket",
        ]
        code = ruler.text_length("PAD08-001", fontsize=SIZE)
        assert wrap_text("PAD08-001 水洗标袋", ruler, SIZE, code + 1) == ["PAD08-001", "水洗标袋"]
        assert wrap_text("a\nb", ruler, SIZE, 100) == ["a", "b"]
        assert wrap_text("", ruler, SIZE, 100) == [] and wrap_text("字", ruler, SIZE, 0) == []
        one = ruler.text_length("A", fontsize=SIZE)
        assert wrap_text("ABCDEFGHIJ", ruler, SIZE, one * 3.5) == ["ABC", "DEF", "GHI", "J"]

    def test_punctuation_rules(self) -> None:
        """
        句读标点挂在行尾不落行首；括号内容整体不拆。
        """
        ruler = Ruler()
        two = ruler.text_length("尺寸", fontsize=SIZE)
        assert wrap_text("尺寸，颜色", ruler, SIZE, two) == ["尺寸，", "颜色"]
        assert wrap_text("尺寸（大）颜色", ruler, SIZE, two) == ["尺寸", "（大）", "颜色"]

    def test_custom_rules(self) -> None:
        """
        规则可以换：默认让句读标点挂在行尾（略超宽）；去掉这条规则，标点就自己占一行。
        """
        ruler = Ruler()
        assert wrap_text("甲，乙", ruler, SIZE, SIZE) == ["甲，", "乙"]
        assert wrap_text("甲，乙", ruler, SIZE, SIZE, rules=WrapRules(no_start="")) == ["甲", "，", "乙"]
        assert WrapRules().token_pattern == DEFAULT_TOKEN_PATTERN


# endregion
