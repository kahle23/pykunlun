"""
pykunlun.util.fmtutil 数值格式化工具的单元测试。

覆盖 :func:`format_bytes`：
  - 不传单位（``None`` 或空字符串）时自动选取首个数值小于 1024 的单位，到 YB 不再进位；
  - 指定单位（枚举成员或字符串标签）时按该单位换算，标签大小写不敏感、忽略首尾空白；
  - ``ByteUnit.B`` 的枚举值是 0，仍按“指定了 B”处理，不被当成未指定（回归用例）；
  - 不认识的单位标签抛 ValueError，报错列出全部支持的单位。
"""

import pytest

from pykunlun.data.enums import ByteUnit
from pykunlun.util import fmtutil


# region ======== 自动选取单位 ========
class TestAutoUnit:
    """
    不传 unit 时按 1024 进位自动选取单位。
    """

    @pytest.mark.parametrize(
        ("size", "expected"),
        [
            (0, "0.0 B"),
            (1023, "1023.0 B"),
            (1024, "1.0 KB"),
            (1536, "1.5 KB"),
            (5 * 1024**2, "5.0 MB"),
            (3 * 1024**8, "3.0 YB"),
            (3 * 1024**9, "3072.0 YB"),
        ],
    )
    def test_picks_first_unit_within_1024(self, size: float, expected: str) -> None:
        """
        取首个换算后数值小于 1024 的单位；已经到 YB 就不再进位。
        """
        assert fmtutil.format_bytes(size) == expected

    def test_empty_string_means_auto(self) -> None:
        """
        空字符串与 None 等价，都走自动选取。
        """
        assert fmtutil.format_bytes(1536, unit="") == "1.5 KB"


# endregion


# region ======== 指定单位 ========
class TestExplicitUnit:
    """
    指定 unit 时按该单位换算，不再自动进位。
    """

    @pytest.mark.parametrize(
        ("unit", "expected"),
        [
            ("B", "1536.0 B"),
            ("b", "1536.0 B"),
            (" kb ", "1.5 KB"),
            ("MB", "0.0 MB"),
            (ByteUnit.B, "1536.0 B"),
            (ByteUnit.KB, "1.5 KB"),
        ],
    )
    def test_formats_in_given_unit(self, unit: ByteUnit | str, expected: str) -> None:
        """
        字符串标签大小写不敏感、忽略首尾空白；枚举成员按成员名输出。
        """
        assert fmtutil.format_bytes(1536, unit=unit) == expected

    def test_byte_unit_b_not_treated_as_unset(self) -> None:
        """
        回归：ByteUnit.B 的枚举值是 0，曾被 ``if not unit`` 当成“未指定”而走自动选取，
        1536 字节被格式化成 '1.5 KB'。
        """
        assert fmtutil.format_bytes(1536, unit=ByteUnit.B) == "1536.0 B"
        assert fmtutil.format_bytes(1536 * 1024, unit=ByteUnit.B) == "1572864.0 B"

    def test_unknown_unit_raises_value_error(self) -> None:
        """
        不认识的单位标签抛 ValueError，报错列出全部支持的单位。
        """
        with pytest.raises(ValueError) as exc_info:
            fmtutil.format_bytes(1, unit="TiB")
        assert str(exc_info.value) == "不支持的单位: 'TiB'，支持: ['B', 'KB', 'MB', 'GB', 'TB', 'PB', 'EB', 'ZB', 'YB']"


# endregion
