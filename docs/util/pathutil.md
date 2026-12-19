# pathutil — 路径字符串转换与相对路径解析

> `pykunlun.util.pathutil` 和 `pykunlun.util.fileutil` 是一对互补的路径工具：pathutil 只做
> 字符串层面的路径转换（不碰文件系统），外加把相对路径解析成绝对路径；fileutil 全部带真实的
> 文件系统副作用——建父目录、删目录、读文件、生成带时间戳的文件名。本篇两个子模块一起讲。

## 模块概述

| 子模块 | 干什么 |
|--------|--------|
| `pathutil` | 纯字符串路径的规范化、合并、截取（`normpath` / `join_path` / `sub_path` / `sub_path_by_index`）；相对路径按基准目录解析为绝对路径（`resolve_relative`） |
| `fileutil` | 创建父目录（`make_parent_dirs`）、按名或后缀删目录（`remove_target_dirs` / `remove_suffix_dirs`）、读文件（`read_stream` / `read_text`）、生成带时间戳的文件名（`timestamped_filename`） |

和别的包的分工：

- 用户主目录、应用数据目录在哪个系统上落在哪，是 `pykunlun.envinfo` 的知识，规则见
  [envinfo 篇](../envinfo/README.md)；本包的 `resolve_relative`、`read_stream` 拿这些目录当基准，
  把相对路径拼上去。
- `resolve_relative` 只回答"这个相对路径对应哪个绝对位置"，不检查文件或目录是否存在；
  是否存在、怎么读，交给 `fileutil`。

导入用 `from pykunlun.util import pathutil, fileutil`；`ResolveType` 枚举在包顶层也有转发，
`from pykunlun.util import ResolveType` 同样可用。

## 快速上手

```python
from pathlib import Path

from pykunlun.util import fileutil, pathutil

pathutil.normpath("a\\b//c/")                     # 'a/b/c' —— 纯字符串操作，不碰文件系统
pathutil.join_path("backup", "logs", "a.txt")     # 'backup/logs/a.txt'
pathutil.sub_path("backup/logs/a.txt", "backup")  # 'logs/a.txt'
pathutil.resolve_relative("app.ini")              # 当前工作目录下的 app.ini（绝对路径，因机器和当前目录而异）

fileutil.make_parent_dirs("logs/run.log")         # 建 logs，run.log 本身不建
Path("logs/run.log").exists()                     # False —— 路径本身不创建
```

## 路径字符串处理（pathutil）

把零碎的路径段拼成干净的键、从键里剥出子路径时用这组函数。它们是纯字符串操作：
以 `/` 为统一分隔符，不展开 `~`、不解析符号链接、不检查存在性。适合对象存储键、URL 路径、
包路径这类按 `/` 分层的场景；Windows 风格的反斜杠入参先统一成 `/` 再处理。

和 `os.path` 同名函数的差别：

| 差别点 | pathutil | os.path |
|--------|----------|---------|
| 分隔符 | 一律 `/` | Windows 上是 `\` |
| 入参里的 `\` | 先统一成 `/` 再处理 | POSIX 里 `\` 是合法文件名字符，原样保留 |
| 空串入参 | `normpath`、空路径抛 `ValueError` | `os.path.normpath("")` 静默返回 `"."` |
| 合并时后续段以 `/` 开头 | 只当多余的分隔符消掉，不重置前缀 | 重置前缀：`os.path.join("a", "/b")` 返回 `"/b"`（Windows、POSIX 都一样） |
| 根的语义 | 按 POSIX：`/a/b` 的段是 `a`、`b`，截取结果总是相对形态 | Windows 另有盘符与 UNC 根语义 |

### 规范化路径 normpath

把写法不统一的路径整理成标准形式。`..` 弹出上一段，消解不了的原样保留，尾部 `/` 剥除
（是否目录不由路径形态表达，需要目录形态自己拼 `normpath(p) + "/"`）：

```python
from pykunlun.util import pathutil

pathutil.normpath("a\\b//./c/")     # 'a/b/c' —— 反斜杠统一、空段与 . 段剔除、尾部 / 剥除
pathutil.normpath("a/b/../c")       # 'a/c' —— .. 弹出上一段
pathutil.normpath("/a//b/../c")     # '/a/c' —— 绝对形态保留
pathutil.normpath("/../a")          # '/a' —— 绝对路径的 .. 到根即止
pathutil.normpath("../a")           # '../a' —— 相对路径消解不了的超根 .. 保留
pathutil.normpath("a/..")           # '.' —— 消解后为空归到当前目录
pathutil.normpath("")               # ValueError —— 空串、纯空白都拒绝
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `path` | str | 是 | - | 原始路径，相对、绝对均可 |

返回整理后的路径：可能是 `.`、`..` 开头的相对路径，或 `/` 开头的绝对路径。

### 合并路径段 join_path

把多段拼成一条路径并整体规范化。空段（`None`、空白串）直接跳过，全部为空返回空串：

```python
from pykunlun.util import pathutil

pathutil.join_path("a", "b", "c.txt")       # 'a/b/c.txt'
pathutil.join_path("a/", "/b//", "c.txt")   # 'a/b/c.txt' —— 后续段开头的 / 只当分隔符，不重置前缀
pathutil.join_path(None, "a", "", "  ")     # 'a' —— 空段跳过
pathutil.join_path("a/b", "../c")           # 'a/c' —— 段间的 .. 消解前段
pathutil.join_path("/a", "b")               # '/a/b' —— 首段是绝对路径，保留绝对形态
pathutil.join_path()                        # '' —— 全是空段
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `*parts` | str \| None | 是 | - | 路径段，按顺序合并；`None`、空白段跳过 |

### 按前缀剥子路径 sub_path

从对象存储键、URL 里剥掉基准目录前缀，取剩下的相对子路径。宽容版语义：不构成前缀关系时
不抛异常、原样返回。前缀必须按段命中（`ab` 命不中 `abc/`），大小写敏感：

```python
from pykunlun.util import pathutil

pathutil.sub_path("a/b/c/d.txt", "a/b")     # 'c/d.txt'
pathutil.sub_path("a/b", "a/b")             # '' —— 与基准相同，返回空串
pathutil.sub_path("x/y.txt", "a/b")         # 'x/y.txt' —— 不是前缀，原样返回
pathutil.sub_path("abc/x.txt", "ab")        # 'abc/x.txt' —— 必须按段命中
pathutil.sub_path("/a/b/c.txt", "/a/b")     # 'c.txt' —— 绝对基准与绝对目标同域时正常剥除
pathutil.sub_path("a/b.txt", "")            # 'a/b.txt' —— 空基准不剥除
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `path` | str | 是 | - | 目标路径，不做整理，由调用方保证与基准同域（同绝对或同相对） |
| `prefix` | str | 是 | - | 基准目录前缀；内部整理成目录形态再匹配，空值表示不剥除 |

### 按段截取 sub_path_by_index

按段下标截取路径的一段。段下标基于规范化后的路径，根不计段（`/a/b` 的段是 `a`、`b`），
所以结果总是相对形态。负索引从尾部回数，越界下标收紧到合法范围，`to_index` 小于 `from_index` 时二者交换：

```python
from pykunlun.util import pathutil

pathutil.sub_path_by_index("a/b/c/d", 1, 3)     # 'b/c'
pathutil.sub_path_by_index("/a/b", 0, 2)        # 'a/b' —— 根不计段，结果是相对形态
pathutil.sub_path_by_index("a/b/c", -1, 3)      # 'c' —— 负索引从尾部回数
pathutil.sub_path_by_index("a/b/c", 2, 1)       # 'b' —— to < from 时交换，取 [1, 2)
pathutil.sub_path_by_index("a/b/c", 5, 9)       # '' —— 越界下标收紧后无段可取
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `path` | str | 是 | - | 原始路径，先经 `normpath` 规范化 |
| `from_index` | int | 是 | - | 起始段下标（含） |
| `to_index` | int | 是 | - | 结束段下标（不含） |

## 解析相对路径 resolve_relative

把 `config.ini`、`aa/test.cfg` 这类相对路径拼到三种基准目录之一上，返回绝对路径。
配置文件放哪、日志写到哪，用三种基准各对号入座：

| 取值 | 含义 | 基准目录 |
|------|------|----------|
| `ResolveType.CURRENT`（`1`） | 当前工作目录 | `os.getcwd()` |
| `ResolveType.USER`（`2`） | 用户主目录 | `~`，即 `pykunlun.envinfo.osenv.get_user_home()` |
| `ResolveType.APP_DATA`（`3`） | 应用数据目录 | 跨平台，规则见 [envinfo 篇](../envinfo/README.md#用户目录与应用数据目录osenv) |

```python
from pykunlun.util import pathutil
from pykunlun.util.pathutil import ResolveType

pathutil.resolve_relative("config.ini")
# 相对当前工作目录（默认）：Windows 形如 D:\work\config.ini，取决于进程的当前目录

pathutil.resolve_relative("aa/test.cfg", ResolveType.USER)
# 相对用户主目录：Windows 形如 C:\Users\xxx\aa\test.cfg，macOS、Linux 形如 /home/xxx/aa/test.cfg

pathutil.resolve_relative("config.ini", ResolveType.APP_DATA, app_name="myapp")
# 相对应用数据目录：Windows 形如 C:\Users\xxx\AppData\Roaming\myapp\config.ini，
# macOS 形如 ~/Library/Application Support/myapp/config.ini，Linux 形如 ~/.config/myapp/config.ini

pathutil.resolve_relative("aa/test.cfg", 2)
# 与 ResolveType.USER 等价 —— 枚举是 IntEnum，直接传 1/2/3 也认
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `relative_path` | str | 是 | - | 非空相对路径；空串或绝对路径抛 `ValueError` |
| `resolve_type` | int | 否 | `ResolveType.CURRENT` | 解析类型，`ResolveType` 成员或对应整数 1/2/3；其他值抛 `ValueError`，报错里列出全部可选值 |
| `app_name` | str \| None | 否 | `None` | 应用名，仅 `APP_DATA` 用，决定应用数据目录下的子目录名。缺省时取调用方的顶级包名（`pykunlun.envinfo.pkginfo.get_caller_top_package_name`）；直接写在脚本、REPL 里没有包名可取时回退 `'pykunlun'` |

返回规范化后的绝对路径字符串。本函数只做路径转换：不检查存在性，也不创建目录，往里写文件前
用 `fileutil.make_parent_dirs` 自己建。

`app_name` 缺省时的行为：

```python
from pykunlun.util import pathutil

pathutil.resolve_relative("config.ini", pathutil.ResolveType.APP_DATA)
# 取调用方的顶级包名当子目录；直接写在脚本、REPL 里没有包名可取时回退 'pykunlun'，
# Windows 形如 C:\Users\xxx\AppData\Roaming\pykunlun\config.ini
```

```python
from pykunlun.util import pathutil

pathutil.resolve_relative("")                             # ValueError —— 空串
pathutil.resolve_relative("C:\\Users\\xxx\\config.ini")   # ValueError —— 绝对路径不解析
pathutil.resolve_relative("config.ini", 9)                # ValueError —— 解析类型不认识
```

## 文件操作（fileutil）

### 创建父目录 make_parent_dirs

写文件前腾地方用。一律创建入参路径的**父目录**（含中间目录），路径本身不创建：
传 `a/b/c.txt` 建 `a/b`，传 `a/b` 建 `a`。父目录已存在时静默通过（幂等），可以放心在写文件前
无条件调用。要保证目录**本身**存在，直接用 `pathlib.Path.mkdir(parents=True, exist_ok=True)`。

```python
from pathlib import Path

from pykunlun.util import fileutil

fileutil.make_parent_dirs("logs/app/2024/run.log")     # 一次性建全 logs/app/2024
Path("logs/app/2024").is_dir()                          # True
Path("logs/app/2024/run.log").exists()                  # False —— 路径本身不创建
fileutil.make_parent_dirs("logs/app/2024/run.log")      # 父目录已存在：静默通过
fileutil.make_parent_dirs(Path("data") / "out" / "r.txt")   # Path 入参与 str 等价
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `path` | str \| Path | 是 | - | 目标路径，文件或目录路径均可 |

边界行为：纯文件名（无目录部分）的父目录就是当前目录，已存在，不做任何事；父路径被同名文件
占据时抛 `FileExistsError`，创建失败不静默。

### 删除目录 remove_target_dirs / remove_suffix_dirs

清理构建产物（`__pycache__`、`build`、`*.egg-info` 这类）用。一个按目录名匹配，一个按后缀
匹配，都可选递归搜索子目录，返回成功删除的数量：

```python
import tempfile
from pathlib import Path

from pykunlun.util import fileutil

project = Path(tempfile.mkdtemp())          # 示例在临时目录里做
(project / "build").mkdir()
(project / "src").mkdir()
(project / "src" / "__pycache__").mkdir()
(project / "src" / "__pycache__" / "m.pyc").write_bytes(b"")
(project / "src" / "deep" / "__pycache__").mkdir(parents=True)
(project / "pkg.egg-info").mkdir()
(project / "dist" / "pkg.dist-info").mkdir(parents=True)

fileutil.remove_target_dirs(str(project), "build")                        # 1 —— 只删顶层的 build
fileutil.remove_target_dirs(str(project), "__pycache__")                  # 0 —— 顶层没有；非递归不下探
fileutil.remove_target_dirs(str(project), "__pycache__", recursive=True)  # 2 —— src 下两层都搜出来删掉
(project / "src" / "__pycache__").exists()                                # False

fileutil.remove_suffix_dirs(str(project), ".egg-info")                    # 1
fileutil.remove_suffix_dirs(str(project), ".dist-info")                   # 0 —— dist 目录本身不匹配 *.dist-info
fileutil.remove_suffix_dirs(str(project), ".dist-info", recursive=True)   # 1
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `base_dir` | str | 是 | - | 搜索的根目录；不存在抛 `FileNotFoundError` |
| `target_name` / `suffix` | str | 是 | - | 要删的目录名 / 目录名后缀（如 `.egg-info`）；`remove_suffix_dirs` 的空后缀抛 `ValueError`（空后缀会匹配所有目录） |
| `recursive` | bool | 否 | `False` | 是否递归搜索所有子目录 |

边界行为：单个目录删除失败（权限不足、文件被占用这类 `OSError`）只记一条告警日志，不计入
返回值，也不中断其余目录的清理；`base_dir` 不是目录时抛 `FileNotFoundError`。

### 读取文件 read_stream / read_text

读配置、读模板用。路径可以是相对路径（默认相对当前工作目录，`search_dirs` 可换成别的基准或
给一组回退顺序）或绝对路径。`read_stream` 返回二进制流，**句柄由调用方负责关闭**，推荐配合
`with` 使用；`read_text` 是它的便捷包装，读字节流、按编码解码、自动关闭：

```python
from pathlib import Path

from pykunlun.util import fileutil

Path("config.ini").write_text("host = example.com", encoding="utf-8")   # 示例输入文件，写在当前工作目录
fileutil.read_text("config.ini")            # 'host = example.com'

Path("metrics.bin").write_bytes(b"\x00\x01\x02")
with fileutil.read_stream("metrics.bin") as f:    # 句柄由调用方关闭，推荐 with
    data = f.read()
data                                        # b'\x00\x01\x02'
```

相对路径的解析顺序用 `search_dirs` 控制，元素是 `ResolveType`（见 [resolve_relative](#解析相对路径-resolve_relative)）：

```python
from pathlib import Path

from pykunlun.util import fileutil
from pykunlun.util.pathutil import ResolveType

Path("config.ini").write_text("host = example.com", encoding="utf-8")
fileutil.read_text("config.ini", search_dirs=[ResolveType.CURRENT, ResolveType.USER])
# 'host = example.com' —— 按列表顺序找，先当前目录再用户主目录，首个存在的文件即打开；
# 想保留当前目录兜底，得把 CURRENT 自己写进列表
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `file_path` | str | 是 | - | 文件路径，绝对路径直接读（忽略 `search_dirs`），相对路径按 `search_dirs` 顺序找 |
| `search_dirs` | list[ResolveType] \| None | 否 | `None` | 相对路径的基准目录解析顺序。`None` 等价 `[ResolveType.CURRENT]`；显式空列表抛 `ValueError` |
| `encoding`（仅 `read_text`） | str | 否 | `"utf-8"` | 文本编码 |

返回值与异常：`read_stream` 返回以二进制读模式打开的文件对象，调用方负责关闭；`read_text`
返回全部内容的字符串。所有候选位置都没找到抛 `FileNotFoundError`（报错里列出已尝试的路径）；
相对路径配显式空 `search_dirs` 抛 `ValueError`；解码失败抛 `UnicodeDecodeError`。

### 生成带时间戳的文件名 timestamped_filename

导出、备份这类"一批一批生成、不能互相覆盖"的文件用。名称片段按顺序用 `_` 拼接，
末尾追加 `%Y%m%d_%H%M%S` 形式的时间戳：

```python
from pykunlun.util import fileutil

fileutil.timestamped_filename(["mysql", "mydb"], "sql.gz")
# 形如 'mysql_mydb_20240101_120000.sql.gz'，时间戳是生成时刻
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `name_parts` | list[str] | 是 | - | 名称片段，按顺序用 `_` 拼接；不做路径剥离，路径型标识先自己取 basename、去扩展名 |
| `ext` | str | 是 | - | 扩展名，不含开头点（`sql`、`sql.gz` 都行） |

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| `normpath("a/b/c/")` 尾部的 `/` 没了 | 一律剥除尾部 `/`，是否目录不由路径形态表达 | 需要目录形态自己拼：`normpath(p) + "/"` |
| `join_path("a", "/b")` 得到 `'a/b'`，本想切到根目录 | 后续段开头的 `/` 只当分隔符消掉，不重置前缀（这点与 `os.path.join` 相反） | 要重置就直接把绝对路径当首段传入 |
| Windows 上 `resolve_relative("/logs/a.log")` 没报错，返回了当前盘根下的路径（如 `E:\logs\a.log`） | 不带盘符、以单个 `/` 开头的路径在 Windows 的 `os.path.isabs` 里不算绝对路径，被当成相对路径拼到了基准目录上 | 入参先自己拦这种形态（判 `startswith("/")`）；约定相对路径不带开头的 `/` |
| `read_stream` 打开的文件句柄一直没关 | 句柄由调用方负责关闭，本模块不代管 | 用 `with fileutil.read_stream(...) as f:` |
| `remove_target_dirs` 返回 0，但目录明明匹配 | 单个目录删除失败（权限、被占用）只记告警，不计入返回值 | 看日志里的"删除失败"逐个处理；不能漏删就核对删前删后的目录数 |
| `make_parent_dirs("blocker/f.txt")` 抛 `FileExistsError` | 父路径被同名文件占据 | 先挪走或删掉占据的文件 |
| `read_text` 读 GBK 文件报 `UnicodeDecodeError` | 默认按 utf-8 解码 | 传 `encoding="gbk"`；编码拿不准就用 `read_stream` 拿字节流自己判断 |

| 组件 | 要求 | 说明 |
|------|------|------|
| Python | ≥ 3.10 | 纯标准库 |
| 依赖 | 无第三方依赖 | `pathutil` 依赖本库 `envinfo` 取基准目录 |
| 平台 | Windows / macOS / Linux | 基准目录的各系统规则见 [envinfo 篇](../envinfo/README.md)；字符串路径处理按 POSIX 语义，不分平台 |

## 完整示例

一次导出归档：读配置（当前目录优先、回退用户主目录）→ 写归档文件（父目录自动建）→
生成上传对象存储用的键，并从键里剥出子路径：

```python
from pathlib import Path

from pykunlun.util import fileutil, pathutil
from pykunlun.util.pathutil import ResolveType

# 读配置：当前目录优先，回退用户主目录
Path("app.ini").write_text("host = example.com", encoding="utf-8")
config = fileutil.read_text("app.ini", search_dirs=[ResolveType.CURRENT, ResolveType.USER])
config                                      # 'host = example.com'

# 写归档：先建父目录
fileutil.make_parent_dirs("logs/archive.txt")
Path("logs/archive.txt").write_text(config, encoding="utf-8")

# 对象存储的键：纯字符串路径，用 / 拼接
archive_key = pathutil.join_path("backup", "logs", "archive.txt")   # 'backup/logs/archive.txt'
pathutil.sub_path(archive_key, "backup")                            # 'logs/archive.txt' —— 剥掉桶内基准前缀
pathutil.sub_path_by_index(archive_key, 0, 1)                       # 'backup' —— 取第一段
```

## 待确认事项

- [待确认：remove_target_dirs、remove_suffix_dirs、read_stream、read_text、timestamped_filename 没有单元测试（tests/util/test_fileutil.py 只覆盖 make_parent_dirs），上文这些行为按源码并在 Windows 上实跑核对]
- [待确认：resolve_relative 的 USER、APP_DATA 基准在 macOS、Linux 上的实测结果，同 envinfo 篇的待确认事项]
