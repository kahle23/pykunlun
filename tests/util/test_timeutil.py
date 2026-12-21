"""
pykunlun.util.timeutil 时间处理工具的单元测试。

覆盖格式表的“整表替换”约定、歧义裁决规则与相关功能不回退：
  - 重排 / 新增 / 删除都是发布新表，不改动旧表的结构：旧表原样保留，
    改动前取得的迭代器仍能遍历完；
  - 月与日位置可互换的输入按月在前的写法解析，该格式组整体排在最后，
    且大量解析“日在前”的输入之后规则不变；6 位纯数字优先当时刻；
  - 重排按解析成功次数降序且稳定、重复添加不覆盖计数、删除的返回值、解析计数与自动重排；
  - 没有年份的月日写法（01月15日）补当年年份解析，不再把“有日无年”的格式交给 strptime。
"""

import warnings
from collections.abc import Iterator
from datetime import datetime, timedelta

import pytest

from pykunlun.util import timeutil

# 月与日位置可互换的格式组：(月在前的格式, 日在前的格式)。用例直接从这张规则表生成。
_MONTH_DAY_GROUPS = timeutil._CONFLICT_GROUPS[3:]


@pytest.fixture
def formats_snapshot() -> Iterator[None]:
    """
    保存并在用毕恢复模块级的格式表（含顺序与计数），避免用例之间互相污染。
    """
    saved = dict(timeutil._time_formats)
    yield
    timeutil._time_formats = saved


# region ======== 改结构 = 发布新表，不动旧表 ========
class TestStructuralChangePublishesNewTable:
    """
    parse() 无锁遍历这张表，所以增删、重排都不得改动已发布那张表的结构。

    这组用例直接断言“旧表没被动过、发布的是新表”，以此确定性地钉住该约定。
    旧实现的 reorder_formats() 是原地 clear() 再 update()：单线程下表大小在读取前已经复原、
    遍历不报错，只有清空与回填之间被别的线程读到才出事，靠线程时序去复现并不可靠。
    """

    def test_reorder_publishes_new_table(self, formats_snapshot: None) -> None:
        """
        重排：旧表原样未动，模块级入口指向一张新表。
        """
        published = timeutil._time_formats
        in_progress = iter(published.items())
        before = list(published.items())
        timeutil.reorder_formats()
        assert timeutil._time_formats is not published
        assert list(published.items()) == before
        assert list(in_progress) == before

    def test_add_publishes_new_table(self, formats_snapshot: None) -> None:
        """
        新增：旧表原样未动，新格式经模块级入口立即可见。
        """
        published = timeutil._time_formats
        in_progress = iter(published)
        before = list(published)
        timeutil.add_format("%Y|%m|%d")
        assert timeutil._time_formats is not published
        assert list(published) == before
        assert list(in_progress) == before
        assert "%Y|%m|%d" in timeutil.get_formats()

    def test_remove_publishes_new_table(self, formats_snapshot: None) -> None:
        """
        删除：旧表原样未动，被删格式经模块级入口立即不可见。
        """
        published = timeutil._time_formats
        victim = next(iter(published))
        in_progress = iter(published)
        before = list(published)
        assert timeutil.remove_format(victim) is True
        assert timeutil._time_formats is not published
        assert list(published) == before
        assert list(in_progress) == before
        assert victim not in timeutil.get_formats()


# endregion


# region ======== 功能不回退 ========
class TestFormatTableOperations:
    """
    增删、重排、解析计数的既有行为保持不变。
    """

    def test_reorder_sorts_by_count_desc_and_is_stable(self, formats_snapshot: None) -> None:
        """
        按解析成功次数降序；次数相同的保持原有先后。
        """
        timeutil.add_format("%Y|%m|%d A", 5)
        timeutil.add_format("%Y|%m|%d B", 5)
        timeutil.add_format("%Y|%m|%d C", 9)
        timeutil.reorder_formats()
        assert timeutil.get_formats()[:3] == ["%Y|%m|%d C", "%Y|%m|%d A", "%Y|%m|%d B"]

    def test_add_existing_format_keeps_count(self, formats_snapshot: None) -> None:
        """
        已存在的格式不重复添加，解析成功次数保持原值。
        """
        existing = timeutil.get_formats()[0]
        size = len(timeutil.get_formats())
        timeutil.add_format(existing, 99)
        assert len(timeutil.get_formats()) == size
        assert timeutil.get_format_stats()[existing] == 0

    def test_remove_missing_format_returns_false(self, formats_snapshot: None) -> None:
        """
        删除不存在的格式返回 False，表不变。
        """
        size = len(timeutil.get_formats())
        assert timeutil.remove_format("%not-a-format") is False
        assert len(timeutil.get_formats()) == size

    def test_parse_counts_and_auto_reorders(self, formats_snapshot: None) -> None:
        """
        解析成功累加计数；满 100 次自动重排，无歧义的格式排到最前。
        """
        fmt = "%Y/%m/%d"
        assert timeutil.get_formats().index(fmt) > 0
        for _ in range(100):
            assert timeutil.parse("2024/01/15") == datetime(2024, 1, 15)
        assert timeutil.get_format_stats()[fmt] == 100
        assert timeutil.get_formats().index(fmt) == 0


# endregion


# region ======== 歧义裁决规则 ========
class TestAmbiguityRules:
    """
    自动猜格式时，互相冲突的格式谁先被试到就按谁解析，所以先后必须固定。
    """

    def test_month_day_formats_declared_last(self, formats_snapshot: None) -> None:
        """
        月日可互换的格式组整体排在最后，前面都是不易歧义的格式。
        """
        ambiguous = [fmt for group in _MONTH_DAY_GROUPS for fmt in group]
        assert timeutil.get_formats()[-len(ambiguous) :] == ambiguous

    def test_six_digit_string_is_time_not_ancient_date(self, formats_snapshot: None) -> None:
        """
        6 位纯数字优先当时刻，而不是公元 1230 年的日期；8 位仍是日期。
        """
        assert timeutil.parse("123045") == datetime(1900, 1, 1, 12, 30, 45)
        assert timeutil.parse("20240115") == datetime(2024, 1, 15)

    def test_z_suffix_and_offset_keep_existing_difference(self, formats_snapshot: None) -> None:
        """
        ISO 的 Z 结尾得到 naive、带偏移得到 aware，这一既有差别保持不变。
        """
        parsed_z = timeutil.parse("2024-01-15T14:30:00Z")
        assert parsed_z is not None
        assert parsed_z.tzinfo is None
        parsed_plus8 = timeutil.parse("2024-01-15T14:30:00+08:00")
        assert parsed_plus8 is not None
        assert parsed_plus8.utcoffset() == timedelta(hours=8)

    def test_group_order_survives_usage_reorder(self, formats_snapshot: None) -> None:
        """
        大量解析“日在前”的输入后，月在前仍优先：冲突组整组移动，组内先后不变。
        """
        day_first_samples = [datetime(2024, 1, 15, 3, 4, 5).strftime(day_first) for _, day_first in _MONTH_DAY_GROUPS]
        for _ in range(100):
            for sample in day_first_samples:
                timeutil.parse(sample)
        formats = timeutil.get_formats()
        assert all(formats.index(first) < formats.index(second) for first, second in timeutil._CONFLICT_GROUPS)
        assert timeutil.parse("01/02/2024") == datetime(2024, 1, 2)
        assert timeutil.parse("01/02/2024 10:00:00") == datetime(2024, 1, 2, 10)


# endregion


# region ======== 月日互换的每一对格式（由规则表生成用例） ========
@pytest.mark.parametrize("month_first, day_first", _MONTH_DAY_GROUPS)
class TestMonthDaySwap:
    """
    月与日位置可互换的每一对格式，裁决规则相同。
    """

    def test_ambiguous_input_resolves_month_first(
        self, month_first: str, day_first: str, formats_snapshot: None
    ) -> None:
        """
        月日都能当对方时（1 月 2 日），结果与直接按月在前的格式解析一致。
        """
        sample = datetime(2024, 1, 2, 3, 4, 5).strftime(month_first)
        assert timeutil.parse(sample) == datetime.strptime(sample, month_first)

    def test_day_first_only_input_still_parses(self, month_first: str, day_first: str, formats_snapshot: None) -> None:
        """
        月在前的写法解析不了时（15 当不了月份），结果与直接按日在前的格式解析一致。
        """
        sample = datetime(2024, 1, 15, 3, 4, 5).strftime(day_first)
        assert timeutil.parse(sample) == datetime.strptime(sample, day_first)


# endregion


# region ======== 没有年份的月日写法 ========
class TestYearlessMonthDay:
    """
    有日无年的格式由 parse 补上当年年份再解析，不交给 strptime 补默认年份 1900。
    """

    @pytest.fixture
    def current_year(self, monkeypatch: pytest.MonkeyPatch) -> int:
        """
        把“当年年份”固定成 2024（闰年）：结果可断言，闰日用例也能复现。
        """
        monkeypatch.setattr(timeutil, "_current_year", lambda: 2024)
        return 2024

    @pytest.mark.parametrize(
        ("text", "expected"),
        [
            ("01月15日", datetime(2024, 1, 15)),
            ("01月15日 14:30", datetime(2024, 1, 15, 14, 30)),
            ("01月15日 14:30:20", datetime(2024, 1, 15, 14, 30, 20)),
            ("02月29日", datetime(2024, 2, 29)),
        ],
    )
    def test_builtin_formats_get_current_year(
        self, current_year: int, formats_snapshot: None, text: str, expected: datetime
    ) -> None:
        """
        内置的三个无年份月日格式都按当年年份解析；闰年时 02月29日 也解析得出来。
        """
        assert timeutil.parse(text) == expected

    def test_leap_day_fails_in_common_year(self, monkeypatch: pytest.MonkeyPatch, formats_snapshot: None) -> None:
        """
        平年没有 2 月 29 日：按当年年份补上后过不了校验，返回 None。
        """
        monkeypatch.setattr(timeutil, "_current_year", lambda: 2023)
        assert timeutil.parse("02月29日") is None

    def test_added_yearless_format_gets_year_too(self, current_year: int, formats_snapshot: None) -> None:
        """
        规则对 add_format 加进来的有日无年格式同样生效。
        """
        assert timeutil.parse("15|01") is None
        timeutil.add_format("%d|%m")
        assert timeutil.parse("15|01") == datetime(2024, 1, 15)

    def test_success_is_counted_on_the_matched_format(self, current_year: int, formats_snapshot: None) -> None:
        """
        解析成功照常给匹配到的原格式计一次数，而不是给补了 %Y 的格式。
        """
        before = timeutil.get_format_stats()["%m月%d日"]
        assert timeutil.parse("01月15日") == datetime(2024, 1, 15)
        assert timeutil.get_format_stats()["%m月%d日"] == before + 1

    def test_yearless_format_never_reaches_strptime(self, current_year: int, formats_snapshot: None) -> None:
        """
        有日无年的格式不再交给 strptime：解析这类输入不发 DeprecationWarning
        （Python 3.15 起 strptime 对这类格式直接报 ValueError，三个格式会静默失效）。
        """
        with warnings.catch_warnings():
            warnings.simplefilter("error", DeprecationWarning)
            assert timeutil.parse("01月15日") == datetime(2024, 1, 15)


# endregion
