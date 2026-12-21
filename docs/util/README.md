# util — 通用工具集：时间、路径、对象、校验、日志等零碎帮手

> `pykunlun.util` 收录与业务无关的小工具，按 12 个子模块组织：对象属性读写、数据校验、
> 配置加载、日志、数值格式化等。功能多的子模块单独成篇，本篇写其余 6 个，并给全包的入口导览。

## 模块概述

| 子模块 | 干什么 | 详细文档 |
|--------|--------|----------|
| `objutil` | 对象或字典的属性统一读取、设置、删除（`get_attr` / `set_attr` / `del_attr`） | 本篇 |
| `validation` | dataclass 必填与未定义字段检查、对象字段非空检查 | 本篇 |
| `loadutil` | 从 JSON 文件加载 dataclass 实例，加载前自动做字段校验 | 本篇 |
| `logutil` | 标准库 `logging` 的薄封装：默认配置加懒加载，应用入口可整体接管 | 本篇 |
| `fmtutil` | 字节数转成 `'1.5 KB'` 这类人能读的字符串（`format_bytes`） | 本篇 |
| `cmdutil` | 打日志前把命令与环境变量脱敏（`log_command`） | 本篇 |
| `timeutil` | 时间字符串自动识别解析、时间对象格式化、格式表管理 | [timeutil.md](./timeutil.md) |
| `pathutil` | 纯字符串路径的规范化、合并、截取；相对路径解析为绝对路径 | [pathutil.md](./pathutil.md) |
| `fileutil` | 建父目录、按名或后缀删目录、读文件、生成带时间戳的文件名 | [pathutil.md](./pathutil.md) |
| `modutil` | 模块动态导入（缺包可自动安装）、模块懒加载器 | [modutil.md](./modutil.md) |
| `cacheutil` | 缓存便捷入口：默认缓存实例、`@cached` 结果缓存装饰器 | [cacheutil.md](./cacheutil.md) |
| `maskutil` | 脱敏便捷入口：统一 `mask()` 自动脱敏字符串、命令、环境变量 | [maskutil.md](./maskutil.md) |

导入按子模块路径来：`from pykunlun.util import timeutil`。包顶层另外转发四个常驻名字，
不用带子模块前缀：`cached`（cacheutil 的结果缓存装饰器）、`CommandPasswordMasker` 与
`EnvMasker`（maskutil 的两个策略类）、`ResolveType`（pathutil 的解析类型枚举）。

与别的包的分工：

- `cacheutil`、`maskutil` 只是便捷门面，缓存与脱敏的类本身（`MemoryCache`、`CacheManager`、
  `MaskManager`、6 个内置脱敏器）在 [data 篇](../data/README.md)；`fmtutil` 用的字节单位枚举
  `ByteUnit` 也在那一篇。
- `cacheutil` 和 `maskutil` 两个门面自带模块级默认实例（`cache_manager`、`mask_manager`），
  不实例化也能直接用它们顶层的函数；其余管理器都是普通类，自己实例化。这条是全库约定，
  见[总索引的通用约定](../README.md#通用约定)。
- 路径解析依赖的目录知识（用户主目录、应用数据目录在各系统上落在哪）在
  [envinfo 篇](../envinfo/README.md)。

## 快速上手

```python
from dataclasses import dataclass

from pykunlun.util import fmtutil, logutil, objutil, validation


@dataclass
class Server:
    host: str
    port: int = 5432


s = Server("db.example.com")
objutil.get_attr(s, "host")                  # 'db.example.com' —— dict、对象统一取法
validation.check_required_fields_not_empty(s, ["host"])    # 通过：非 None、非空白字符串
log = logutil.getLogger(__name__)            # 首次调用自动套默认日志配置
log.info("连接 %s", s.host)                   # stderr 输出：[INFO] 2026-01-01 12:00:00 - <模块名> - 连接 db.example.com
fmtutil.format_bytes(5 * 1024 * 1024)        # '5.0 MB'
```

## 对象属性读写（objutil）

JSON 反序列化后有时是 dict 有时是对象，两种载体用同一套方法读写，不用到处写
`isinstance(obj, dict)` 分支：

```python
from pykunlun.util import objutil

d = {"name": "张三"}
objutil.get_attr(d, "name")               # '张三'
objutil.get_attr(d, "age", 0)             # 0 —— 不存在返回默认值
objutil.get_attr(None, "name", "未知")     # '未知' —— obj 为 None 直接返回默认值


class User:
    def __init__(self):
        self.name = "李四"


objutil.get_attr(User(), "name")          # '李四'
```

| 函数 | 返回 | 说明 |
|------|------|------|
| `get_attr(obj, attr, default=None)` | 属性值或 `default` | dict 按键取、对象按属性取；`obj` 为 `None` 返回 `default`，不报错 |
| `set_attr(obj, attr, value)` | `None` | dict 按键写、对象按属性写；`obj` 为 `None` 抛 `TypeError` |
| `del_attr(obj, attr)` | `None` | 属性必须存在：dict 没有该键抛 `KeyError`，对象没有该属性抛 `AttributeError`；`obj` 为 `None` 抛 `TypeError` |

```python
from pykunlun.util import objutil

d = {"name": "张三"}
objutil.set_attr(d, "age", 18)            # dict 按键写
objutil.del_attr(d, "age")
d                                          # {'name': '张三'}


class User:
    pass


u = User()
objutil.set_attr(u, "name", "李四")        # 对象按属性写
objutil.del_attr(u, "name")
getattr(u, "name", None)                   # None

objutil.set_attr(None, "name", "x")        # TypeError
objutil.del_attr({}, "nope")               # KeyError
objutil.del_attr(u, "nope")                # AttributeError
```

## 数据校验（validation）

构造 dataclass 之前校验数据字典，把"`TypeError: unexpected keyword argument`"这种难定位的
报错换成指出具体字段名的 `ValueError`。两个检查一个管缺、一个管多：

```python
from dataclasses import dataclass, field

from pykunlun.util import validation


@dataclass
class AppConfig:
    name: str
    env: str = "dev"
    tags: list[str] = field(default_factory=list)


validation.check_dataclass_required_fields({"name": "服务端", "env": "prod"}, AppConfig)
# 通过：无默认值的 name 在；带默认值的 env、tags 可以不出现

validation.check_dataclass_unknown_fields({"name": "服务端"}, AppConfig)
# 通过：没有未定义的键

validation.check_dataclass_required_fields({"env": "prod"}, AppConfig)   # ValueError —— 缺少字段: name
validation.check_dataclass_unknown_fields({"name": "a", "envv": "c", "nmae": "b"}, AppConfig)   # ValueError —— 含未定义字段: envv, nmae
```

| 函数 | 返回 | 说明 |
|------|------|------|
| `check_dataclass_required_fields(data, data_class, required_fields=None)` | `None` | 缺必填字段抛 `ValueError`。必填默认指"没有默认值的字段"（`default` 与 `default_factory` 都没有才算）；传 `required_fields` 以指定列表为准 |
| `check_dataclass_unknown_fields(data, data_class)` | `None` | 有未定义字段抛 `ValueError`。以构造器签名为准：`InitVar` 是合法入参，`ClassVar` 不是 |
| `check_required_fields_not_empty(obj, required_fields, context=None)` | `None` | 适用于 dataclass 实例这类有属性的对象。字段值为 `None` 或空白字符串抛 `ValueError`；`context` 换掉报错里的对象类名 |

对象字段非空检查在加载完配置、入库之前补一道：

```python
from pykunlun.util import validation


class MailServer:
    def __init__(self, host, port):
        self.host = host
        self.port = port


server = MailServer("  ", 25)
validation.check_required_fields_not_empty(server, ["host", "port"])   # ValueError —— 字段 'host' 不能为空（纯空白也算空）
validation.check_required_fields_not_empty(server, ["port"], context="邮件配置")
# 通过：port 不是 None 也不是字符串；报错提示里的类名换成 context
```

`loadutil.load_dataclass_from_json_file` 内部就是先跑这两个 dataclass 检查再构造实例，
见下一节。

## 配置加载（loadutil）

JSON 配置文件直接变 dataclass 实例，字段多、字段少、拼错字段都在加载时当场报错：

```python
import json
from dataclasses import dataclass
from pathlib import Path

from pykunlun.util import loadutil


@dataclass
class DbConfig:
    host: str
    port: int = 5432


Path("db.json").write_text(json.dumps({"host": "db.example.com"}), encoding="utf-8")
cfg = loadutil.load_dataclass_from_json_file("db.json", DbConfig)
cfg.host              # 'db.example.com'
cfg.port              # 5432 —— 没出现的字段取 dataclass 默认值
loadutil.load_dataclass_from_json_file(Path("db.json"), DbConfig) == cfg   # True —— str 与 Path 入参等价
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `file_path` | str \| Path | 是 | - | JSON 文件路径 |
| `data_class` | type[T] | 是 | - | dataclass 类，返回它的实例 |

返回 `data_class` 的实例。文件按 UTF-8 读。坏输入各自抛约定的异常：

```python
import json
from dataclasses import dataclass
from pathlib import Path

from pykunlun.util import loadutil


@dataclass
class DbConfig:
    host: str
    port: int = 5432


Path("bad.json").write_text(json.dumps({"port": 1}), encoding="utf-8")
loadutil.load_dataclass_from_json_file("bad.json", DbConfig)     # ValueError —— 缺必填字段 host

Path("bad.json").write_text('{"host": "h", "nmae": "typo"}', encoding="utf-8")
loadutil.load_dataclass_from_json_file("bad.json", DbConfig)     # ValueError —— nmae 未定义

Path("bad.json").write_text("[1, 2]", encoding="utf-8")
loadutil.load_dataclass_from_json_file("bad.json", DbConfig)     # ValueError —— 顶层不是 JSON 对象

Path("bad.json").write_text("{not json", encoding="utf-8")
loadutil.load_dataclass_from_json_file("bad.json", DbConfig)     # json.JSONDecodeError —— JSON 语法错误

loadutil.load_dataclass_from_json_file("nope.json", DbConfig)    # FileNotFoundError
```

## 日志（logutil）

标准库 `logging` 的薄封装：每个模块 `getLogger(__name__)` 取自己的 logger；首次调用时若还没
配置，自动套默认配置（输出到 **stderr**、root 级别 INFO、格式 `[级别] 日期 时间 - 名字 - 消息`，
`WARNING` 显示为 `WARN`）。默认输出长这样：

```text
[INFO] 2026-01-01 12:00:00 - myapp.db - 服务启动
[WARN] 2026-01-01 12:00:00 - myapp.db - 密码为空
```

```python
from pykunlun.util import logutil

log = logutil.getLogger(__name__)    # 名字通常传 __name__，日志自动带上模块层级
log.info("服务启动")
log.debug("调试信息")                 # 低于 INFO，默认配置下不输出
try:
    1 / 0
except ZeroDivisionError:
    log.exception("除零异常")         # 自动附完整堆栈
```

要文件输出、按模块分级这类定制，在**程序入口**（任何 `getLogger` 调用之前）用 `setup`
传一份 dictConfig 整体接管：

```python
from pykunlun.util import logutil

config = {
    "version": 1,
    "disable_existing_loggers": False,
    "formatters": {"detailed": {"format": "%(asctime)s | %(levelname)-8s | %(name)s | %(message)s"}},
    "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "detailed"}},
    "root": {"level": "DEBUG", "handlers": ["console"]},
}
logutil.setup(config)     # 传 None 用内置默认配置；应早于任何 getLogger 调用
```

| 函数 | 返回 | 说明 |
|------|------|------|
| `setup(config=None)` | `None` | 应用 dictConfig；`None` 用内置默认配置。应在程序入口调用一次，且早于任何 `getLogger` |
| `getLogger(name=None)` | `logging.Logger` | 未配置时自动套默认配置再取；`name` 通常传 `__name__`，`None` 返回根 logger |

## 数值格式化（fmtutil）

把字节数转成 `'1.5 KB'` 这类字符串，文件大小、内存占用、流量都适用：

```python
from pykunlun.data.enums import ByteUnit

from pykunlun.util import fmtutil

fmtutil.format_bytes(1536)                    # '1.5 KB' —— 不传单位自动选
fmtutil.format_bytes(0)                       # '0.0 B'
fmtutil.format_bytes(1536, unit="B")          # '1536.0 B' —— 指定单位，标签大小写不敏感
fmtutil.format_bytes(1536, unit=ByteUnit.MB)  # '0.0 MB' —— 传枚举成员同样可以
fmtutil.format_bytes(1536, unit=ByteUnit.B)   # '1536.0 B' —— 枚举值为 0 的 B 也照常指定
fmtutil.format_bytes(1, unit="TiB")           # ValueError —— 不认识的单位
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `size` | float | 是 | - | 字节数 |
| `unit` | ByteUnit \| str \| None | 否 | `None` | 目标单位：枚举成员、字符串标签（`B`/`KB`/…/`YB`，大小写不敏感）或 `None`。`None` 自动选首个不超过 1024 的单位，到 `YB` 兜底 |

返回形如 `'1.5 MB'` 的字符串，数值保留一位小数。超过 `YB` 的数值不再换算，全部按 `YB` 计
（`format_bytes(3 * 1024**9)` 得 `'3072.0 YB'`）。`ByteUnit` 的成员与换算规则见
[data 篇的 ByteUnit 一节](../data/README.md#byteunit-字节单位)。

## 命令与环境变量脱敏打印（cmdutil）

verbose 模式下要把执行的命令和环境变量打进日志，先脱敏再打——密码参数、敏感键的值不能裸奔。
脱敏逻辑委托 `maskutil`，链接见 [maskutil.md](./maskutil.md)：

```python
from pykunlun.util import cmdutil

cmdutil.log_command(["mysqldump", "-uroot", "-psecret", "mydb"], {"PGPASSWORD": "pw", "LC_ALL": "C"})
# 日志（stderr）输出两行：
# 执行命令: mysqldump -uroot -p*** mydb
# 环境变量: PGPASSWORD=***, LC_ALL=C
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `cmd` | list[str] | 是 | - | 命令参数列表；`--password=` 这类长形式密码参数始终屏蔽，`-pXXX` 这类紧凑短形式按命令首段的工具名查表屏蔽 |
| `env` | dict[str, str] \| None | 否 | `None` | 环境变量字典；`None` 或空字典不输出第二行 |
| `logger` | logging.Logger \| None | 否 | `None` | 日志对象；`None` 用本模块 logger，想让日志归属到业务模块就传业务自己的 logger |

返回 `None`，副作用就是写日志。

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| `check_dataclass_required_fields` 对必填的 `InitVar` 字段漏检 | 必填判定基于 `dataclasses.fields()`，它不含 `InitVar` 字段 | 必填的 `InitVar` 自己在构造前校验；`check_dataclass_unknown_fields` 按构造器签名判定，`InitVar` 是合法入参不会误报 |
| 入口 `setup` 的自定义日志配置没完全生效，部分日志还是默认格式 | 业务模块在 import 时就调了 `getLogger`，先套上了默认配置 | `setup` 放在程序入口最早处，先配置再 import 业务模块 |
| `check_required_fields_not_empty` 对 dict 抛"字段不能为空" | 它按属性读值（`getattr`），dict 没有属性 | 只用于对象（dataclass 实例等）；dict 走 `check_dataclass_required_fields` |

| 组件 | 要求 | 说明 |
|------|------|------|
| Python | ≥ 3.10 | 纯标准库（`fmtutil` 依赖本库 `data.enums`，`modutil` 依赖本库 `system.pip`） |
| 依赖 | 无第三方依赖 | |
| 平台 | 无差异 | 时间与路径相关的平台差异见 [timeutil.md](./timeutil.md)、[pathutil.md](./pathutil.md) |

## 完整示例

一条"读配置 → 校验 → 记日志 → 汇报体量"的链路，全部用 util 的工具串起来：

```python
import json
from dataclasses import dataclass, field
from pathlib import Path

from pykunlun.util import fmtutil, loadutil, logutil, validation


@dataclass
class ReportCfg:
    title: str
    rows: list[str] = field(default_factory=list)


Path("report.json").write_text(json.dumps({"title": "日报", "rows": ["r1", "r2"]}), encoding="utf-8")

# 加载即校验：缺字段、多字段当场抛 ValueError
cfg = loadutil.load_dataclass_from_json_file("report.json", ReportCfg)

# 关键字段非空再拦一道，报错提示带上业务语境
validation.check_required_fields_not_empty(cfg, ["title"], context="日报配置")

# 日志走默认配置，输出到 stderr
log = logutil.getLogger("myapp.report")
log.info("开始生成 %s", cfg.title)

# 报告内容的大小换算成人能读的单位
size = len(cfg.title.encode("utf-8")) + sum(len(r.encode("utf-8")) for r in cfg.rows)
fmtutil.format_bytes(size)                   # '10.0 B'
```

## 待确认事项

- [待确认：objutil、logutil、cmdutil 三个子模块没有单元测试（tests/util 覆盖了 fileutil、fmtutil、loadutil、maskutil、modutil、pathutil、timeutil、validation），上文这些行为按源码并在 Windows 上实跑核对]
