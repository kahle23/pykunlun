"""
pykunlun.text.translate 翻译规则的单元测试。

覆盖：
  - :func:`needs_translation`：默认目标语言下的判定、min_len 与保留形态可调、其他目标语言与字符集覆盖
  - :func:`load_glossary` / :func:`parse_glossary`：制表符与逗号、注释与空行、重复术语、显式分隔符、
    列号可调、跳过表头、从内存里的行解析、坏行报行号
  - :func:`check_translations`：缺译文 / 空白 / 照抄、受保护记号、放行形态、关闭检查、术语不一致、
    字段别名与自定义字段名、缺编号按序号补、大小写
"""

from pathlib import Path

import pytest

from pykunlun.text import translate


# region ======== 要不要翻 ========
class TestNeedsTranslation:
    """
    判断一段文字要不要翻。
    """

    @pytest.mark.parametrize(
        "text, expected",
        [
            ("", False),  # 空
            ("   ", False),  # 全空白
            ("5", False),  # 过短
            ("100%", False),  # 纯数字符号
            ("1,000 - 2,000", False),  # 纯数字符号
            ("PAD08-001", False),  # 全大写编码
            ("2XL", False),  # 尺码
            ("BOX01", False),  # 料号
            ("水洗标袋", False),  # 已是目标语言
            ("中文 With English", False),  # 含目标语言
            ("Washing chip pocket", True),  # 普通英文
            ("French terry", True),
            ("Page 1", True),  # 带数字的句子仍要翻
            ("10 pcs", True),
            ("and", True),  # 小写单词不是编码
        ],
    )
    def test_default_target_zh(self, text: str, expected: bool) -> None:
        """
        默认目标语言 zh：空白 / 过短 / 纯数字符号 / 编码 / 已含中文都不翻，其余要翻。
        """
        assert translate.needs_translation(text) is expected

    def test_min_len_and_keep_patterns(self) -> None:
        """
        min_len 放宽后单字符也判；关掉保留形态后编码也要翻。
        """
        assert translate.needs_translation("A", min_len=1) is False  # 单个大写字母（列号）保留不翻
        assert translate.needs_translation("a", min_len=1) is True
        assert translate.needs_translation("PAD08-001", keep_patterns=()) is True
        assert translate.needs_translation("TECHPACK") is True  # 全大写的普通词不是编码，照样要翻

    def test_other_target_and_script_override(self) -> None:
        """
        非拉丁目标语言按字符集判；拉丁目标语言不判；target_script 覆盖查表。
        """
        assert translate.needs_translation("サイズ表", target="ja") is False
        assert translate.needs_translation("Size chart", target="ja") is True
        assert translate.needs_translation("Size chart", target="en") is True  # 英文目标语言认不出"已是英文"
        # 给了字符集就按它判：含大写拉丁字母即不翻
        assert translate.needs_translation("Size chart", target_script=r"\u0041-\u005a") is False


# endregion


# region ======== 术语表 ========
class TestLoadGlossary:
    """
    从文件加载术语表。
    """

    def test_tab_comma_and_comments(self, tmp_path: Path) -> None:
        """
        制表符与逗号两种分隔、注释与空行跳过、重复术语后者覆盖、分隔符可以显式指定。
        """
        tab_file = tmp_path / "g.tsv"
        tab_file.write_text("# 注释\n\nFrench terry\t毛圈布\nHood\t帽子\nHood\t兜帽\n", encoding="utf-8")
        expected = {"French terry": "毛圈布", "Hood": "兜帽"}
        assert translate.load_glossary(tab_file) == expected

        comma_file = tmp_path / "g.csv"
        comma_file.write_text("BOM,物料清单\nTrims,辅料\n", encoding="utf-8")
        assert translate.load_glossary(comma_file) == {"BOM": "物料清单", "Trims": "辅料"}
        assert translate.load_glossary(tab_file, delimiter="\t") == expected

    def test_skip_header(self, tmp_path: Path) -> None:
        """
        带表头的术语表：skip_lines 跳过开头几行，行号仍按文件里的算。
        """
        good = tmp_path / "g.csv"
        good.write_text("原文,译文\nFrench terry,毛圈布\nHood,帽子\n", encoding="utf-8")
        assert translate.load_glossary(good, skip_lines=1) == {"French terry": "毛圈布", "Hood": "帽子"}

        bad = tmp_path / "bad.csv"
        bad.write_text("原文,译文\nFrench terry,毛圈布\nHood\n", encoding="utf-8")
        with pytest.raises(ValueError, match="第 3 行列数不足"):  # 表头计入行号
            translate.load_glossary(bad, skip_lines=1)

    def test_bad_line_reports_lineno(self, tmp_path: Path) -> None:
        """
        列数不足、原文术语为空，都报 ValueError 并带行号。
        """
        bad = tmp_path / "bad.tsv"
        bad.write_text("A\t甲\nB\n", encoding="utf-8")
        with pytest.raises(ValueError, match="第 2 行列数不足"):
            translate.load_glossary(bad)

        empty_term = tmp_path / "empty.tsv"
        empty_term.write_text("A\t甲\n\t乙\n", encoding="utf-8")
        with pytest.raises(ValueError, match="第 2 行.*缺原文术语"):
            translate.load_glossary(empty_term)


class TestParseGlossary:
    """
    从文本行解析术语表：行不一定要来自文件。
    """

    def test_lines_from_memory(self) -> None:
        """
        列表、生成器给进来的行都能解析。
        """
        assert translate.parse_glossary(["A\t甲", "B\t乙"]) == {"A": "甲", "B": "乙"}
        assert translate.parse_glossary(line for line in ["A\t甲", "B\t乙"]) == {"A": "甲", "B": "乙"}

    def test_columns_are_configurable(self) -> None:
        """
        译文在前、原文在后的表：列号可以换。
        """
        lines = ["译文,原文", "毛圈布,French terry", "帽子,Hood"]
        expected = {"French terry": "毛圈布", "Hood": "帽子"}
        assert translate.parse_glossary(lines, source_col=1, target_col=0, skip_lines=1) == expected

    def test_header_kept_without_skip(self) -> None:
        """
        不跳表头时，表头会被当成一条术语——这是调用方要不要跳的事。
        """
        assert translate.parse_glossary(["原文,译文", "A,甲"]) == {"原文": "译文", "A": "甲"}


# endregion


# region ======== 译文校验 ========
class TestCheckTranslations:
    """
    校验"原文-译文"对照。
    """

    def test_missing_empty_unchanged(self) -> None:
        """
        缺译文、译文空白、译文照抄原文，三类漏翻分别归位。
        """
        report = translate.check_translations(
            [
                {"id": "a", "source": "French terry", "target": "毛圈布"},  # 正常
                {"id": "b", "source": "Hood"},  # 缺译文
                {"id": "c", "source": "Hood", "target": None},  # 译文为 None
                {"id": "d", "source": "Hood", "target": "  "},  # 译文空白
                {"id": "e", "source": "French terry", "target": "French terry"},  # 照抄原文
                {"id": "f", "source": "PAD08-001", "target": "PAD08-001"},  # 编码照抄不算漏翻
            ]
        )
        assert report["total"] == 6
        assert report["missing"] == ["b", "c"]
        assert report["empty"] == ["d"]
        assert report["unchanged"] == ["e"]
        assert report["problem_count"] == 4

    @pytest.mark.parametrize(
        "source, translation, lost",
        [
            ("100% Polyester", "聚酯纤维", ["100%"]),  # 百分比被吞
            ("Style PAD08-001", "款号 PAD08 - 001", []),  # 空格差异不算
            ("Qty 1,000 pcs", "数量 1000 件", []),  # 千分位逗号去掉不算
            ("Width ３００ｍｍ", "宽度 300 mm", []),  # 全角数字转半角不算
            ("A4 paper, v1.2", "A4 纸，v1.2", []),
            ("Sample No. 5", "样品编号", []),  # 单字符记号不检查
            ("Order 12 of 18", "第 12 页，共 8 页", ["18"]),  # 数字被改
            ("MAT08 - 13 Shell", "MAT08-13 外层面料", []),  # 连字符两侧空格差异
        ],
    )
    def test_token_mismatch(self, source: str, translation: str, lost: list[str]) -> None:
        """
        受保护记号：数字、编码在译文里必须保留，空白 / 全半角 / 千分位写法差异不算。
        """
        report = translate.check_translations([{"id": "x", "source": source, "target": translation}])
        mismatches = report["token_mismatch"]
        assert (mismatches[0]["missing"] if mismatches else []) == lost

    def test_ignore_patterns_and_disable(self) -> None:
        """
        ignore_patterns 放过版本号；protect_patterns 传空关闭记号检查。
        """
        pairs = [{"source": "Firmware v2.1", "target": "固件"}]
        assert translate.check_translations(pairs)["token_mismatch"][0]["missing"] == ["2.1", "v2.1"]
        version_only = (r"v\d+(?:\.\d+)*",)  # 只放过版本号，纯数字仍受保护
        kept = translate.check_translations(pairs, ignore_patterns=version_only)["token_mismatch"]
        assert kept[0]["missing"] == ["2.1"]
        both = version_only + (r"\d+\.\d+",)
        assert translate.check_translations(pairs, ignore_patterns=both)["token_mismatch"] == []
        lost_percent = [{"source": "100% Polyester", "target": "聚酯纤维"}]
        assert translate.check_translations(lost_percent, protect_patterns=())["token_mismatch"] == []

    def test_glossary_and_default_aliases(self) -> None:
        """
        术语不一致报出条目与期望译法；默认字段别名生效，缺编号时按序号补。
        """
        report = translate.check_translations(
            [
                {"key": "k1", "src": "French terry fabric", "zh": "毛圈布面料"},  # 遵守
                {"key": "k2", "src": "French terry fabric", "zh": "法兰绒面料"},  # 违反
                {"text": "Hood", "zh": "帽子"},  # 无编号
            ],
            glossary={"French terry": "毛圈布"},
        )
        assert report["glossary"] == [{"id": "k2", "term": "French terry", "expected": "毛圈布"}]
        assert report["problem_count"] == 1
        assert report["total"] == 3

    def test_field_keys(self) -> None:
        """
        对照条目的字段名可以换：三个都换，或只换一个、其余沿用默认。
        """
        pairs = [{"no": "1", "en": "Hood"}, {"no": "2", "en": "Hood", "cn": "帽子"}]
        report = translate.check_translations(pairs, field_keys={"id": ("no",), "source": ("en",), "target": ("cn",)})
        assert report["missing"] == ["1"] and report["problem_count"] == 1 and report["total"] == 2

        renamed_target = [{"id": "a", "source": "Hood", "cn": "帽子"}]
        assert translate.check_translations(renamed_target)["missing"] == ["a"]  # 默认别名里没有 cn
        assert translate.check_translations(renamed_target, field_keys={"target": ("cn",)})["problem_count"] == 0

    def test_case_sensitivity_of_glossary(self) -> None:
        """
        术语比对默认不分大小写，case_sensitive 打开后分。
        """
        glossary = {"bom": "物料清单"}
        pairs = [{"id": "a", "source": "BOM list", "target": "BOM 清单"}]
        issue = {"id": "a", "term": "bom", "expected": "物料清单"}
        assert translate.check_translations(pairs, glossary=glossary)["glossary"] == [issue]
        assert translate.check_translations(pairs, glossary=glossary, case_sensitive=True)["glossary"] == []


# endregion
