# timeutil — 时间字符串解析与格式化

> `pykunlun.util.timeutil` 在时间字符串和 `datetime` 之间互转：内置 67 个格式自动识别，
> 调用方不用指定格式；格式表可以增删，并按使用频率自动重排。纯标准库，无第三方依赖。

开始前先记住两条约定：

- 本库的时间统一用 naive datetime（不带时区），这是全项目的约定（`pyproject.toml` 里 DTZ 系列规则的忽略说明）。一个例外要记住：输入带 UTC 偏移（如 `2024-01-15T14:30:00+08:00`）时，`parse` 返回带时区的 datetime；`Z` 结尾的输入返回 naive。和库内其他时间对象混算前，先检查结果的 `tzinfo`。
- `parse` 认不出格式时返回 `None`，不抛异常。

## 模块概述

| 函数 | 干什么 |
|------|--------|
| `parse(time_str)` | 自动识别格式解析成 `datetime`；认不出返回 `None` |
| `parse_date(time_str)` | 解析后取 `date` 部分 |
| `parse_time(time_str)` | 解析后取 `time` 部分 |
| `format(time_obj, fmt)` | `date` / `time` / `datetime` 对象转字符串；`None` 返回 `None` |
| `format_str(time_str, fmt)` | 解析后按指定格式输出；认不出返回 `None` |
| `add_format(fmt, count)` / `remove_format(fmt)` | 往格式表添加、删除格式 |
| `get_formats()` / `get_format_stats()` | 取当前格式表、取解析成功次数统计 |
| `reset_format_stats()` / `reorder_formats()` | 统计清零、按成功次数重排 |

格式表是模块级共享的：所有调用方共用一张表，添加、删除、重排立即对后续所有 `parse` 生效。
表按"解析成功次数"排序，`parse` 每成功 100 次自动重排一次，常用格式逐渐排到前面。多线程可以
同时调用本模块的所有函数：表的增删和重排以整表替换完成，正在解析的线程拿着旧表继续跑，不受影响。

## 快速上手

```python
from datetime import datetime

from pykunlun.util import timeutil

timeutil.parse("2024-01-15 14:30:00") == datetime(2024, 1, 15, 14, 30)      # True
timeutil.parse("2024年01月15日") == datetime(2024, 1, 15)                    # True
timeutil.parse("January 15, 2024") == datetime(2024, 1, 15)                 # True
timeutil.parse("not a date")                                                 # None —— 认不出返回 None
timeutil.format_str("2024-01-15 14:30:00", fmt="%Y/%m/%d")                   # '2024/01/15'
```

## 解析时间字符串

把用户输入、日志、外部文件里的时间字符串变成 `datetime`，不知道（或不想猜）具体格式时用 `parse`：

```python
from datetime import datetime

from pykunlun.util import timeutil

timeutil.parse("2024-01-15T14:30:00Z") == datetime(2024, 1, 15, 14, 30)       # True —— ISO 8601，Z 结尾
timeutil.parse("2024/01/15 14:30") == datetime(2024, 1, 15, 14, 30)           # True —— 斜杠分隔，无秒
timeutil.parse("2024年01月15日 14时30分00秒") == datetime(2024, 1, 15, 14, 30)  # True —— 中文格式
timeutil.parse("2024-01-15 02:30:00 PM") == datetime(2024, 1, 15, 14, 30)     # True —— 12 小时制
timeutil.parse("20240115143000") == datetime(2024, 1, 15, 14, 30)             # True —— 14 位紧凑数字
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `time_str` | str | 是 | - | 日期、时间或日期时间字符串；首尾空白先去掉再识别 |

返回 `datetime`。边界行为：

- 空字符串、纯空白返回 `None`；首尾空白不影响识别（`" 2024-01-15 "` 正常解析）。
- 没有任何格式匹配得上返回 `None`，不抛异常。
- 只有时间部分的字符串（`14:30`、`2:30 PM`、`143000`）没有日期可配，结果补上 `1900-01-01`。
  只要时间就接 `parse_time`；要拼上今天的日期，用结果自己 `replace`。
- 输入带 UTC 偏移（`+08:00`）解析出带时区的 datetime，`Z` 结尾解析出 naive，两者都以
  ISO 专用格式优先识别，见[已知坑与版本兼容](#已知坑与版本兼容)。
- 没有年份的月日写法（`01月15日`、`01月15日 14:30`）补当年年份，不再用 `strptime` 的默认年份 1900；
  `02月29日` 只在闰年解析得出来，平年返回 `None`。

没有年份的月日写法补当年年份：

```python
from datetime import datetime

from pykunlun.util import timeutil

year = datetime.today().year
timeutil.parse("01月15日") == datetime(year, 1, 15)                # True
timeutil.parse("01月15日 14:30") == datetime(year, 1, 15, 14, 30)  # True
timeutil.parse_date("01月15日").year == year                       # True
```

带偏移与 `Z` 结尾的差别，用 `tzinfo` 一眼分辨：

```python
from pykunlun.util import timeutil

aware = timeutil.parse("2024-01-15T14:30:00+08:00")
aware.tzinfo is None                                   # False —— 带偏移的输入解析出带时区的 datetime
aware.utcoffset().total_seconds()                      # 28800.0
timeutil.parse("2024-01-15T14:30:00Z").tzinfo is None  # True —— Z 结尾是 naive
```

`parse_date`、`parse_time` 在 `parse` 的结果上取 `date`、`time` 部分，解析失败同样返回 `None`：

```python
from datetime import date, time

from pykunlun.util import timeutil

timeutil.parse_date("2024-01-15 14:30:00") == date(2024, 1, 15)    # True
timeutil.parse_time("2024-01-15 14:30:00") == time(14, 30)         # True
timeutil.parse_date("not a date")                                   # None
```

### 歧义输入的裁决规则

同一个字符串能被多个格式接受时，谁排在表的前面就按谁解析。表的先后定死了两类规则，不随调用历史改变：

- 月与日位置可互换的输入（`01/02/2024` 既像 1 月 2 日也像 2 月 1 日），按月在前的写法解析；
  月在前解析不了（`15/01/2024` 的 15 当不了月份）才落到日在前。这组格式整体排在表尾，
  按使用频率重排时整组一起移动，组内先后不变。
- 6 位纯数字优先当时刻（`123045` → 12:30:45），而不是公元 1230 年的日期；8 位仍是日期。

```python
from datetime import datetime

from pykunlun.util import timeutil

timeutil.parse("01/02/2024") == datetime(2024, 1, 2)                  # True —— 月在前优先
timeutil.parse("15/01/2024") == datetime(2024, 1, 15)                 # True —— 落到日在前
timeutil.parse("123045") == datetime(1900, 1, 1, 12, 30, 45)          # True —— 6 位纯数字当时刻
timeutil.parse("20240115") == datetime(2024, 1, 15)                   # True —— 8 位是日期
```

字符串的格式明确时，不必走自动识别，直接 `datetime.strptime(time_str, fmt)` 更准也更快。

## 默认支持的格式

默认 67 个格式，以 `get_formats()` 的当前返回为准。表按优先级排序，`parse` 从上往下逐个尝试；
下面的示例列是 `2024-01-15 14:30:00`（日期类用它的日期部分）按该格式排出来的样子。

日期时间（34 个）：

| 格式 | 示例 |
|------|------|
| `%Y-%m-%dT%H:%M:%S.%fZ` | `2024-01-15T14:30:00.000000Z` |
| `%Y-%m-%dT%H:%M:%SZ` | `2024-01-15T14:30:00Z` |
| `%Y-%m-%dT%H:%M:%S.%f%z` | `2024-01-15T14:30:00.000000+0800` |
| `%Y-%m-%dT%H:%M:%S%z` | `2024-01-15T14:30:00+0800` |
| `%Y-%m-%dT%H:%M:%S.%f` | `2024-01-15T14:30:00.000000` |
| `%Y-%m-%dT%H:%M:%S` | `2024-01-15T14:30:00` |
| `%Y-%m-%d %H:%M:%S` | `2024-01-15 14:30:00` |
| `%Y-%m-%d %H:%M` | `2024-01-15 14:30` |
| `%Y/%m/%d %H:%M:%S` | `2024/01/15 14:30:00` |
| `%Y/%m/%d %H:%M` | `2024/01/15 14:30` |
| `%Y.%m.%d %H:%M:%S` | `2024.01.15 14:30:00` |
| `%Y.%m.%d %H:%M` | `2024.01.15 14:30` |
| `%Y年%m月%d日 %H时%M分%S秒` | `2024年01月15日 14时30分00秒` |
| `%Y年%m月%d日 %H时%M分` | `2024年01月15日 14时30分` |
| `%Y年%m月%d日 %H:%M:%S` | `2024年01月15日 14:30:00` |
| `%Y年%m月%d日 %H:%M` | `2024年01月15日 14:30` |
| `%Y年%m月%d日` | `2024年01月15日` |
| `%m月%d日 %H:%M:%S` | `01月15日 14:30:00`（没有年份，解析时补当年） |
| `%m月%d日 %H:%M` | `01月15日 14:30`（没有年份，解析时补当年） |
| `%m月%d日` | `01月15日`（没有年份，解析时补当年） |
| `%B %d, %Y %H:%M:%S` | `January 15, 2024 14:30:00` |
| `%B %d, %Y %H:%M` | `January 15, 2024 14:30` |
| `%b %d, %Y %H:%M:%S` | `Jan 15, 2024 14:30:00` |
| `%b %d, %Y %H:%M` | `Jan 15, 2024 14:30` |
| `%d %B %Y %H:%M:%S` | `15 January 2024 14:30:00` |
| `%d %b %Y %H:%M:%S` | `15 Jan 2024 14:30:00` |
| `%Y-%m-%d %I:%M:%S %p` | `2024-01-15 02:30:00 PM` |
| `%Y-%m-%d %I:%M %p` | `2024-01-15 02:30 PM` |
| `%Y/%m/%d %I:%M:%S %p` | `2024/01/15 02:30:00 PM` |
| `%Y/%m/%d %I:%M %p` | `2024/01/15 02:30 PM` |
| `%m/%d/%Y %I:%M:%S %p` | `01/15/2024 02:30:00 PM` |
| `%m/%d/%Y %I:%M %p` | `01/15/2024 02:30 PM` |
| `%d.%m.%Y %H:%M:%S` | `15.01.2024 14:30:00` |
| `%d.%m.%Y %H:%M` | `15.01.2024 14:30` |

日期（12 个）：

| 格式 | 示例 |
|------|------|
| `%Y-%m-%d` | `2024-01-15` |
| `%Y/%m/%d` | `2024/01/15` |
| `%Y.%m.%d` | `2024.01.15` |
| `%B %d, %Y` | `January 15, 2024` |
| `%B %d %Y` | `January 15 2024` |
| `%b %d, %Y` | `Jan 15, 2024` |
| `%b %d %Y` | `Jan 15 2024` |
| `%d %B %Y` | `15 January 2024` |
| `%d %b %Y` | `15 Jan 2024` |
| `%d-%b-%y` | `15-Jan-24` |
| `%y-%m-%d` | `24-01-15` |
| `%d.%m.%Y` | `15.01.2024` |

紧凑纯数字（4 个）：

| 格式 | 示例 |
|------|------|
| `%Y%m%d%H%M%S` | `20240115143000` |
| `%Y%m%dT%H%M%S` | `20240115T143000` |
| `%H%M%S` | `143000` |
| `%Y%m%d` | `20240115` |

时间（7 个）：

| 格式 | 示例 |
|------|------|
| `%H:%M:%S` | `14:30:00` |
| `%H:%M` | `14:30` |
| `%H:%M:%S.%f` | `14:30:00.000000` |
| `%H时%M分%S秒` | `14时30分00秒` |
| `%H时%M分` | `14时30分` |
| `%I:%M:%S %p` | `02:30:00 PM` |
| `%I:%M %p` | `02:30 PM` |

月与日位置可互换的歧义格式（10 个，排在表尾；同一对里月在前的写法优先）：

| 格式 | 示例 |
|------|------|
| `%m/%d/%Y %H:%M:%S` | `01/15/2024 14:30:00` |
| `%d/%m/%Y %H:%M:%S` | `15/01/2024 14:30:00` |
| `%m/%d/%Y %H:%M` | `01/15/2024 14:30` |
| `%d/%m/%Y %H:%M` | `15/01/2024 14:30` |
| `%m/%d/%Y` | `01/15/2024` |
| `%d/%m/%Y` | `15/01/2024` |
| `%m/%d/%y` | `01/15/24` |
| `%d/%m/%y` | `15/01/24` |
| `%m-%d-%Y` | `01-15-2024` |
| `%d-%m-%Y` | `15-01-2024` |

## 管理格式表

业务里有固定格式（上游接口只给 `15/01/2024`）或想去掉用不上的格式时，直接改表。
新增的格式追加到表尾（最后才被尝试）；重复添加不生效，原计数保持：

```python
from pykunlun.util import timeutil

len(timeutil.get_formats())          # 67
timeutil.add_format("%d|%m|%Y")      # 追加自定义格式
len(timeutil.get_formats())          # 68
timeutil.add_format("%d|%m|%Y")      # 重复添加：不生效
len(timeutil.get_formats())          # 68
timeutil.remove_format("%d|%m|%Y")   # True —— 删除成功
timeutil.remove_format("%d|%m|%Y")   # False —— 本来就不在表里
len(timeutil.get_formats())          # 67
```

| 函数 | 返回 | 说明 |
|------|------|------|
| `add_format(fmt, count=0)` | `None` | 添加格式，`count` 是初始解析成功次数；已存在时不重复添加 |
| `remove_format(fmt)` | `bool` | 删除格式；表里没有返回 `False` |
| `get_formats()` | `list[str]` | 当前格式列表，按优先级从高到低 |
| `get_format_stats()` | `dict[str, int]` | 各格式的解析成功次数 |
| `reset_format_stats()` | `None` | 统计清零 |
| `reorder_formats()` | `None` | 按成功次数降序重排；次数相同保持原顺序，歧义格式组整组移动 |

解析成功次数自己会涨（`parse` 每成功一次计一次，满 100 次自动重排一次），也可以手动干预：

```python
from pykunlun.util import timeutil

timeutil.add_format("%d|%m|%Y", count=9)    # 直接带解析成功次数添加
timeutil.reorder_formats()                  # 立即按成功次数重排
timeutil.get_formats().index("%d|%m|%Y")    # 0 —— 次数最多，排到了最前
timeutil.get_format_stats()["%Y-%m-%d"]     # 0 —— 没被用过
timeutil.reset_format_stats()               # 统计清零
timeutil.remove_format("%d|%m|%Y")
```

用了一段时间后想看哪些格式真正在用，看 `get_format_stats()`；长期没被命中的格式可以
`remove_format` 删掉，缩短 `parse` 的尝试路径。

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| 程序里调过 `locale.setlocale(locale.LC_ALL, "")` 后，`parse("January 15, 2024")` 返回 `None` | 英文月份名格式（`%B`、`%b`）按运行时的 locale 识别，中文 locale 下月份名是"一月" | 应用里不做 setlocale（保持默认 C locale）；或改用数字月份的写法 |
| `01/02/2024` 解析成了 1 月 2 日，想要 2 月 1 日 | 月日可互换的输入固定按月在前的写法裁决，不随使用历史改变 | 格式明确时直接 `datetime.strptime(s, "%d/%m/%Y")`，不走自动识别 |
| `14:30` 解析出了 `datetime(1900, 1, 1, 14, 30)`，年月日不对 | 纯时间字符串没有日期部分，`strptime` 补了默认年月日 | 只要时间用 `parse_time`；要日期就用完整的日期时间字符串 |
| 带 `+08:00` 的输入解析结果和库里其他时间混算报错（`TypeError: can't subtract offset-naive and offset-aware datetimes`） | 带偏移的 ISO 格式解析出带时区的 datetime，全库其他时间都是 naive | 混算前统一：`dt = dt.replace(tzinfo=None)` 或 `dt.astimezone(None)` |
| `parse("01月15日")` 的年份不是 1900 了 | 没有年份的月日写法改成补当年年份。旧版靠 `strptime` 补 1900，而 Python 3.15 起 `strptime` 对这类格式直接报错，这三个格式会失效 | 只取月、日的代码不受影响；要固定年份就在输入里写上年份 |
| `parse("02月29日")` 平年返回 `None` | 没有年份的月日写法按当年年份解析，平年没有 2 月 29 日 | 输入里带上年份（如 `2024年02月29日`） |
| 组件 | 要求 | 说明 |
|------|------|------|
| Python | ≥ 3.10 | 纯标准库 |
| 依赖 | 无 | 只用标准库 |
| 平台 | 无差异 | 解析行为一致；英文月份名受进程 locale 影响，见坑表 |

## 完整示例

清洗一批格式混杂的时间记录，统一成 ISO 格式输出，认不出的单独挑出来人工处理：

```python
from pykunlun.util import timeutil

records = [
    ("A-1", "2024-01-15 14:30:00"),
    ("A-2", "2024/01/16 09:00"),
    ("A-3", "2024年01月17日"),
    ("A-4", "Jan 18, 2024"),
    ("A-5", "bad entry"),
]

cleaned, failed = [], []
for code, raw in records:
    dt = timeutil.parse(raw)
    (cleaned if dt is not None else failed).append((code, dt))

failed                                                            # [('A-5', None)]
[timeutil.format(dt, fmt="%Y-%m-%dT%H:%M:%S") for _, dt in cleaned]   # ['2024-01-15T14:30:00', '2024-01-16T09:00:00', '2024-01-17T00:00:00', '2024-01-18T00:00:00']
timeutil.get_format_stats()["%Y-%m-%d %H:%M:%S"]                  # 1
```

## 待确认事项

- [待确认：英文月份名格式在 macOS、Linux 上各 locale 下的识别结果；本篇只在 Windows（中文系统）上实测过默认 locale 与 `setlocale` 两种情形]
