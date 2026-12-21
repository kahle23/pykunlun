"""
时间处理模块，提供日期时间字符串的自动解析和格式化功能。

内置丰富的格式模式库（支持 ISO 8601、中文、英文等多种格式），
具备自适应排序优化机制，可根据使用频率提升解析效率。

自动解析对有歧义的输入按固定规则裁决：月与日位置可互换的格式排在不易歧义的格式之后，
且按中国习惯月在前的写法优先；这一先后不随自适应重排改变。

没有年份的月日写法（如 ``01月15日``）由本模块补上当年年份再解析，不交给 ``strptime``
补默认年份：那个默认值是 1900，Python 3.13 起对这类格式告警，3.15 起直接报 ``ValueError``。
"""

import re
from datetime import date, datetime, time

# 时间格式列表，按优先级排序（datetime 格式在前）
# 优先级：明确性 > 常用性 > 标准性
# 格式：{格式字符串: 解析成功次数}
#
# 并发约定：表一旦发布，就只能改值、不能改结构。parse() 会在无锁状态下遍历这张表，
# 所以增删、重排一律“建新表再重新绑定本变量”，不在原表上增删键或 clear()——
# 这样其它线程手里的迭代器始终指向一张结构不变的旧表，不会抛
# “dictionary changed size during iteration”，也不会读到清空到一半的空表。
_time_formats: dict[str, int] = {
    # ===== 日期时间格式 =====
    # ISO 8601 标准（优先级最高，国际通用）
    "%Y-%m-%dT%H:%M:%S.%fZ": 0,  # ISO 8601 带微秒 UTC
    "%Y-%m-%dT%H:%M:%SZ": 0,  # ISO 8601 UTC
    "%Y-%m-%dT%H:%M:%S.%f%z": 0,  # ISO 8601 带微秒和时区偏移
    "%Y-%m-%dT%H:%M:%S%z": 0,  # ISO 8601 带时区偏移
    "%Y-%m-%dT%H:%M:%S.%f": 0,  # ISO 8601 带微秒
    "%Y-%m-%dT%H:%M:%S": 0,  # ISO 8601 基本格式
    # 常见标准格式
    "%Y-%m-%d %H:%M:%S": 0,  # 最常见的日期时间格式
    "%Y-%m-%d %H:%M": 0,  # 常见格式（无秒）
    "%Y/%m/%d %H:%M:%S": 0,  # 斜杠分隔
    "%Y/%m/%d %H:%M": 0,  # 斜杠分隔（无秒）
    "%Y.%m.%d %H:%M:%S": 0,  # 点号分隔（欧洲常见）
    "%Y.%m.%d %H:%M": 0,  # 点号分隔（无秒）
    # 中文格式
    "%Y年%m月%d日 %H时%M分%S秒": 0,  # 中文完整日期时间
    "%Y年%m月%d日 %H时%M分": 0,  # 中文日期时间（无秒）
    "%Y年%m月%d日 %H:%M:%S": 0,  # 中文日期时间（冒号分隔）
    "%Y年%m月%d日 %H:%M": 0,  # 中文日期时间（无秒）
    "%Y年%m月%d日": 0,  # 中文日期
    # 下面三个没有年份：parse 先补上当年年份再解析（见 _is_yearless_day_format），不交给 strptime
    "%m月%d日 %H:%M:%S": 0,  # 中文短日期时间
    "%m月%d日 %H:%M": 0,  # 中文短日期时间（无秒）
    "%m月%d日": 0,  # 中文短日期
    # 英文自然语言格式
    "%B %d, %Y %H:%M:%S": 0,  # 完整月份名
    "%B %d, %Y %H:%M": 0,  # 完整月份名（无秒）
    "%b %d, %Y %H:%M:%S": 0,  # 缩写月份名
    "%b %d, %Y %H:%M": 0,  # 缩写月份名（无秒）
    "%d %B %Y %H:%M:%S": 0,  # 欧洲风格完整月份
    "%d %b %Y %H:%M:%S": 0,  # 欧洲风格缩写月份
    # 12小时制 AM/PM 格式
    "%Y-%m-%d %I:%M:%S %p": 0,  # 12小时制
    "%Y-%m-%d %I:%M %p": 0,  # 12小时制（无秒）
    "%Y/%m/%d %I:%M:%S %p": 0,  # 斜杠分隔 12小时制
    "%Y/%m/%d %I:%M %p": 0,  # 斜杠分隔 12小时制（无秒）
    "%m/%d/%Y %I:%M:%S %p": 0,  # 美式 12小时制
    "%m/%d/%Y %I:%M %p": 0,  # 美式 12小时制（无秒）
    # 日.月.年：日在前是这种写法的固定含义（表里没有“月.日.年”的写法与它抢）
    "%d.%m.%Y %H:%M:%S": 0,  # 德式日期时间
    "%d.%m.%Y %H:%M": 0,  # 德式日期时间（无秒）
    # ===== 日期格式 =====
    # ISO 日期
    "%Y-%m-%d": 0,  # ISO 日期（最常用）
    "%Y/%m/%d": 0,  # 斜杠分隔
    "%Y.%m.%d": 0,  # 点号分隔
    # 英文自然语言日期
    "%B %d, %Y": 0,  # 完整月份名 "January 15, 2024"
    "%B %d %Y": 0,  # 完整月份名（无逗号）
    "%b %d, %Y": 0,  # 缩写月份名 "Jan 15, 2024"
    "%b %d %Y": 0,  # 缩写月份名（无逗号）
    "%d %B %Y": 0,  # 欧洲风格 "15 January 2024"
    "%d %b %Y": 0,  # 欧洲风格缩写 "15 Jan 2024"
    # 月份有名字或年份位置固定的数字日期
    "%d-%b-%y": 0,  # 日-缩写月-两位年 "15-Jan-24"
    "%y-%m-%d": 0,  # 两位年 ISO 风格
    "%d.%m.%Y": 0,  # 德式日期（日.月.年）
    # ===== 紧凑纯数字 =====
    # 6 位的既像时刻又像公元 1xxx 年的日期，优先当时刻
    "%Y%m%d%H%M%S": 0,  # 14 位：日期加时间
    "%Y%m%dT%H%M%S": 0,  # 14 位：紧凑 ISO 风格
    "%H%M%S": 0,  # 6 位：时刻
    "%Y%m%d": 0,  # 8 位：日期
    # ===== 时间格式 =====
    "%H:%M:%S": 0,  # 24小时制（最常用）
    "%H:%M": 0,  # 24小时制（无秒）
    "%H:%M:%S.%f": 0,  # 24小时制带微秒
    "%H时%M分%S秒": 0,  # 中文时间格式
    "%H时%M分": 0,  # 中文时间格式（无秒）
    "%I:%M:%S %p": 0,  # 12小时制 "02:30:00 PM"
    "%I:%M %p": 0,  # 12小时制（无秒）"2:30 PM"
    # ===== 歧义格式：月与日的位置可互换 =====
    # 同一个字符串既符合“月/日”也符合“日/月”（如 01/02/2024），先试到谁就按谁解析，
    # 所以这里的先后就是裁决规则：按中国习惯，月在前的写法在前；
    # 月在前解析不了（如 15/01/2024 的 15 当不了月份）才落到日在前。
    # 这一段整体排在不易歧义的格式之后，组内先后不参与按使用次数的重排（见 _CONFLICT_GROUPS）。
    "%m/%d/%Y %H:%M:%S": 0,  # 美式日期时间
    "%d/%m/%Y %H:%M:%S": 0,  # 欧式日期时间
    "%m/%d/%Y %H:%M": 0,  # 美式日期时间（无秒）
    "%d/%m/%Y %H:%M": 0,  # 欧式日期时间（无秒）
    "%m/%d/%Y": 0,  # 美式日期（月/日/年）
    "%d/%m/%Y": 0,  # 欧式日期（日/月/年）
    "%m/%d/%y": 0,  # 美式两位年
    "%d/%m/%y": 0,  # 欧式两位年
    "%m-%d-%Y": 0,  # 美式横杠分隔
    "%d-%m-%Y": 0,  # 欧式横杠分隔
}

# 互相冲突的格式组：同一组内的格式能接受同一个字符串却给出不同结果，组内先后就是裁决规则。
# 重排时整组按组内最高使用次数移动，组内先后保持声明顺序不变——
# 否则裁决会随调用历史漂移（旧实现解析 100 次 15/01/2024 后，01/02/2024 的结果就会变）。
# 表中其余格式互不冲突，先后只影响速度。
_CONFLICT_GROUPS: tuple[tuple[str, ...], ...] = (
    # ISO 的 Z 结尾：专用的 Z 格式在前、通用的 %z 在后（Z 结尾得到 naive，带偏移得到 aware）
    ("%Y-%m-%dT%H:%M:%SZ", "%Y-%m-%dT%H:%M:%S%z"),
    ("%Y-%m-%dT%H:%M:%S.%fZ", "%Y-%m-%dT%H:%M:%S.%f%z"),
    # 6 位纯数字：优先当时刻，而不是公元 1xxx 年的日期
    ("%H%M%S", "%Y%m%d"),
    # 月与日位置可互换：按中国习惯，月在前的写法在前
    ("%m/%d/%Y %H:%M:%S", "%d/%m/%Y %H:%M:%S"),
    ("%m/%d/%Y %H:%M", "%d/%m/%Y %H:%M"),
    ("%m/%d/%Y", "%d/%m/%Y"),
    ("%m/%d/%y", "%d/%m/%y"),
    ("%m-%d-%Y", "%d-%m-%Y"),
)

# strptime 的指令：一个 % 加一个字母
_DIRECTIVE_PATTERN = re.compile(r"%[A-Za-z]")


def _is_yearless_day_format(fmt: str) -> bool:
    """
    判断格式是否“有日无年”：含 ``%d``（或同义的 ``%e``），却既没有 ``%Y`` 也没有 ``%y``。

    这类格式不能直接交给 :meth:`datetime.datetime.strptime`：它会把年份补成 1900
    （Python 3.13 起对此告警，3.15 起直接抛 ``ValueError``），要由 :func:`parse` 先补年份。

    Args:
        fmt: 时间格式字符串，如 ``"%m月%d日"``。

    Returns:
        有日无年返回 True。
    """
    directives = _DIRECTIVE_PATTERN.findall(fmt.replace("%%", ""))
    has_day = "%d" in directives or "%e" in directives
    has_year = "%Y" in directives or "%y" in directives
    return has_day and not has_year


def _current_year() -> int:
    """
    取当年年份，供有日无年的格式补年份；单独成函数，是为了测试里能替换成固定年份。

    Returns:
        当年年份，如 2026。
    """
    return datetime.now().year


def add_format(fmt: str, count: int = 0) -> None:
    """
    添加时间格式到格式列表。

    已存在的格式不重复添加，其解析成功次数保持原值。

    Args:
        fmt: 时间格式字符串，如 "%Y-%m-%d %H:%M:%S"。
        count: 解析成功次数，默认 0。
    """
    global _time_formats
    if fmt in _time_formats:
        return
    # 整表替换而非原地加键，原因见 _time_formats 定义处的并发约定
    _time_formats = {**_time_formats, fmt: count}


def remove_format(fmt: str) -> bool:
    """
    从格式列表中删除指定格式。

    Args:
        fmt: 要删除的时间格式字符串。

    Returns:
        是否删除成功。
    """
    global _time_formats
    if fmt not in _time_formats:
        return False
    # 整表替换而非原地删键，原因见 _time_formats 定义处的并发约定
    _time_formats = {key: value for key, value in _time_formats.items() if key != fmt}
    return True


def get_formats() -> list[str]:
    """
    获取时间格式列表。

    Returns:
        时间格式列表。
    """
    return list(_time_formats.keys())


def get_format_stats() -> dict[str, int]:
    """
    获取格式解析成功次数统计。

    Returns:
        格式解析成功次数字典。
    """
    return _time_formats.copy()


def reset_format_stats() -> None:
    """
    重置格式解析成功次数统计。
    """
    for fmt in _time_formats:
        _time_formats[fmt] = 0


def reorder_formats() -> None:
    """
    根据解析成功次数重新排序格式列表。

    将解析成功次数多的格式移到前面，提高解析效率；次数相同的保持原有顺序。
    同一冲突组（见 :data:`_CONFLICT_GROUPS`）内的格式视为一体：按组内最高次数参与重排，
    组内先后保持不变，所以裁决规则不会随调用历史改变。
    """
    global _time_formats
    # 组号：冲突组内成员共用，其余格式各自成组（直接用格式名当组号）
    group_of = {fmt: index for index, group in enumerate(_CONFLICT_GROUPS) for fmt in group}

    # 各组的最高使用次数
    best: dict[str | int, int] = {}
    for fmt, count in _time_formats.items():
        key = group_of.get(fmt, fmt)
        best[key] = max(best.get(key, 0), count)

    def sort_key(item: tuple[str, int]) -> int:
        return -best[group_of.get(item[0], item[0])]

    # 稳定排序、按组内最高次数降序：同组键相同，稳定排序会保持组内原有的先后；
    # 整表替换而非原地 clear()，原因见 _time_formats 定义处的并发约定
    _time_formats = dict(sorted(_time_formats.items(), key=sort_key))


def parse(time_str: str) -> datetime | None:
    """
    解析日期/时间字符串，自动识别格式并返回 datetime。

    月与日位置可互换的输入（如 ``01/02/2024``）按月在前的写法解析；
    月在前的写法解析不了才按日在前（如 ``15/01/2024``）。
    没有年份的月日写法（如 ``01月15日``、``01月15日 14:30``）补当年年份：
    ``01月15日`` 解析成当年的 1 月 15 日；``02月29日`` 只在闰年解析得出来，平年返回 ``None``。

    Args:
        time_str: 日期或时间字符串。
            日期示例: "2024-01-15", "01/15/2024", "January 15, 2024", "01月15日"
            时间示例: "14:30:00", "2:30 PM"
            日期时间示例: "2024-01-15 14:30:00", "2024-01-15T14:30:00Z"

    Returns:
        datetime 对象，解析失败返回 None。
    """
    # 空字符串返回 None
    if not time_str:
        return None
    # 去掉首尾空格
    time_str = time_str.strip()
    # 尝试解析
    for fmt, count in _time_formats.items():
        try:
            if _is_yearless_day_format(fmt):
                # 有日无年的格式：输入和格式前面都补上当年年份再交给 strptime
                result = datetime.strptime(f"{_current_year()}{time_str}", f"%Y{fmt}")
            else:
                result = datetime.strptime(time_str, fmt)
            # 解析成功，更新统计
            _time_formats[fmt] = count + 1
            # 定期重新排序格式列表（每 100 次成功解析后）
            if _time_formats[fmt] % 100 == 0:
                reorder_formats()
            return result
        except ValueError:
            continue
    # 解析失败返回 None
    return None


def parse_date(time_str: str) -> date | None:
    """
    解析日期/时间字符串并提取 date 部分。

    Args:
        time_str: 日期或时间字符串。
            日期示例: "2024-01-15", "01/15/2024", "January 15, 2024"
            日期时间示例: "2024-01-15 14:30:00"

    Returns:
        date 对象，解析失败返回 None。
    """
    dt = parse(time_str)
    return dt.date() if dt else None


def parse_time(time_str: str) -> time | None:
    """
    解析日期/时间字符串并提取 time 部分。

    Args:
        time_str: 日期或时间字符串。
            时间示例: "14:30:00", "2:30 PM"
            日期时间示例: "2024-01-15 14:30:00"

    Returns:
        time 对象，解析失败返回 None。
    """
    dt = parse(time_str)
    return dt.time() if dt else None


def format(time_obj: date | time | datetime | None, fmt: str = "%Y-%m-%d %H:%M:%S") -> str | None:
    """
    格式化日期/时间对象为字符串。

    Args:
        time_obj: 日期时间对象，支持 date、time、datetime 三种类型。
        fmt: 格式字符串，如 "%Y-%m-%d %H:%M:%S"。

    Returns:
        格式化后的字符串，time_obj 为 None 时返回 None。
    """
    # 空对象返回 None
    if time_obj is None:
        return None
    # 格式化对象
    return time_obj.strftime(fmt)


def format_str(time_str: str, fmt: str = "%Y-%m-%d %H:%M:%S") -> str | None:
    """
    解析日期/时间字符串后按指定格式输出。

    Args:
        time_str: 日期或时间字符串。
            日期示例: "2024-01-15", "01/15/2024", "January 15, 2024"
            时间示例: "14:30:00", "2:30 PM"
            日期时间示例: "2024-01-15 14:30:00", "2024-01-15T14:30:00Z"
        fmt: 输出格式字符串，如 "%Y-%m-%d %H:%M:%S"。

    Returns:
        格式化后的字符串，解析失败返回 None。
    """
    # 解析字符串
    if not time_str:
        return None
    # 去掉首尾空格
    time_str = time_str.strip()
    # 解析字符串
    dt = parse(time_str)
    # 解析失败返回 None
    if dt is None:
        return None
    # 格式化对象
    return dt.strftime(fmt)
