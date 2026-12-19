# envinfo — 环境信息只读查询：系统、目录、解释器、包版本

> `pykunlun.envinfo` 回答"这段代码跑在什么环境里"：什么操作系统、家目录和应用数据目录在哪、
> 当前 Python 装在哪、import 的包对应哪个分发和什么版本。按职责拆成三个子模块：
> `osenv` 管系统和目录，`pyinfo` 管解释器，`pkginfo` 管包名与版本。

16 个函数都是只读查询：不创建目录、不写文件、不改环境变量、不发请求。可以多线程同时调用；
`get_caller_top_package_name` 按各自线程的调用栈找调用方，互不干扰。

## 模块概述

| 子模块 | 干什么 |
|--------|--------|
| `osenv` | 操作系统平台识别；用户主目录、应用数据目录、shell 配置文件路径 |
| `pyinfo` | 当前 Python 解释器的路径、安装根目录、可执行文件目录 |
| `pkginfo` | 本库与调用方的顶级包名识别、包名转分发名、包版本查询 |

和别的包的分工：

- 环境变量的读取、写入和 PATH 管理归 `pykunlun.system.env_var`，本包只读环境变量，不写。
- `osenv.get_app_home` 只给出应用数据目录本身；把相对路径拼到某个基准目录上是
  `pykunlun.util.pathutil.resolve_relative` 的事，它内部就用本包取目录。
- cli 框架的 `--version` 标记用 `pkginfo.get_caller_top_package_name` 从调用栈识别出调用方包，再打印它的版本。
- 版本和分发名的查询结果带 30 分钟进程内缓存，用的是 `pykunlun.util.cacheutil.cached` 装饰器。

## 快速上手

```python
from pykunlun.envinfo import osenv, pkginfo, pyinfo

osenv.get_os_name()                      # 当前系统名，小写：windows / darwin / linux
osenv.get_app_home("myapp")              # 当前用户的应用数据目录下的 myapp 子目录
pyinfo.get_python_executable()           # 当前解释器的路径
pkginfo.get_own_top_package_name()       # 'pykunlun'
pkginfo.get_package_version("pykunlun")  # 已安装的 pykunlun 版本号
```

## 系统平台信息（osenv）

日志里标注运行平台、按平台走不同分支时用这组函数。取值都来自标准库 `platform` 模块。

| 函数 | 返回 |
|------|------|
| `get_os_name()` | `str`：操作系统名，小写。常见值 `windows`、`darwin`（macOS）、`linux`、`freebsd` |
| `is_windows()` / `is_macos()` / `is_linux()` | `bool`：当前系统是不是它 |
| `get_os_arch()` | `str`：机器架构，小写。常见值 `amd64`、`x86_64`、`arm64`、`aarch64`、`i386` |
| `get_os_release()` | `str`：系统版本号。Windows 是 `'10'`、`'11'` 这样的版本号；Linux 是内核版本，如 `'5.15.0-91-generic'`；macOS 是 Darwin 内核版本（如 `'24.5.0'`），不是产品版本号 |

```python
from pykunlun.envinfo import osenv

osenv.get_os_name()       # 当前系统名，见上表
osenv.is_windows()        # Windows 上 True，其余系统 False
osenv.get_os_release()    # Windows 上形如 '10'；Linux 上是内核版本号
```

三个判断函数按名字精确判断：`freebsd` 上三个都是 `False`。要区分"三大家之外"的系统，
用 `get_os_name()` 自己比较。同一个 Intel 机器，`get_os_arch()` 在 Windows 上给 `'amd64'`、
在 Linux 上给 `'x86_64'`，按平台拼接架构相关的下载地址时别写死一个。

## 用户目录与应用数据目录（osenv）

### 用户主目录

`get_user_home() -> str`，无参数。

- Windows：取 `USERPROFILE` 环境变量；没设再取 `HOMEDRIVE` 加 `HOMEPATH` 拼出来（`HOME` 在 Windows 上不参与）。
- macOS、Linux：取 `HOME` 环境变量；没设查当前用户的 passwd 记录。
- 返回值一般不带末尾分隔符（环境变量的值原样返回）。

```python
from pykunlun.envinfo import osenv

osenv.get_user_home()   # 当前用户的家目录
```

### 应用数据目录

给应用存配置和数据、希望落在各系统约定位置时用 `get_app_home(app_name=None) -> str`。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `app_name` | str \| None | 否 | `None` | 应用名，作为数据目录下的子目录名。`None` 或空串返回基础目录本身 |

各系统的基础目录，以及基础目录在磁盘上不存在时的回退：

| 系统 | 基础目录 | 来源 | 基础目录不存在时 |
|------|----------|------|------------------|
| Windows | `%APPDATA%` | 环境变量 `APPDATA`；没设用 `~/AppData/Roaming` | 回退 `~/.appdata` |
| macOS | `~/Library/Application Support` | 固定 | 回退 `~/.appdata` |
| Linux | `$XDG_CONFIG_HOME` | 环境变量 `XDG_CONFIG_HOME`；没设用 `~/.config` | 回退 `~/.appdata` |

返回形式：

- Windows：带盘符、反斜杠，如 `C:\Users\xxx\AppData\Roaming\myapp`；macOS、Linux：正斜杠，
  如 `/home/xxx/.config/myapp`。
- 末尾不带分隔符；传了 `app_name` 就多一层子目录，子目录和基础目录之间的分隔符跟所在平台一致。
- 返回值是绝对路径，但目录不一定存在：本函数只拼字符串、不创建目录，往里写文件前先自己建。

```python
import os
from pykunlun.envinfo import osenv

osenv.get_app_home("myapp")  # 应用数据目录下的 myapp 子目录（Windows 形如 C:\Users\xxx\AppData\Roaming\myapp）
osenv.get_app_home()         # 基础目录本身，不带 myapp
os.path.isabs(osenv.get_app_home("myapp"))  # True —— 总是绝对路径
```

```python
import os
from pykunlun.envinfo import osenv

app_dir = osenv.get_app_home("myapp")
os.makedirs(app_dir, exist_ok=True)   # 目录不存在时先建；函数本身不会创建
cfg = os.path.join(app_dir, "config.ini")
```

## shell 配置文件路径（osenv）

安装脚本要往用户的 shell 配置里追加一行（比如设 `PATH`）时，用
`get_shell_profile_path(resolver=None) -> str | None` 推断该改哪个文件。只按名字推断，
不检查文件是否存在。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `resolver` | Callable[[str, str], str \| None] \| None | 否 | `None` | 自定义解析器，签名 `(shell_name, user_home)`。返回非 `None` 直接采用；返回 `None` 回退到内置映射 |

Windows 返回 `None`——没有 shell 配置文件这个概念，`resolver` 也不会被调用。
macOS、Linux 按 `SHELL` 环境变量的文件名部分匹配下表，返回以家目录开头的绝对路径
（表里 `~` 是简写）；`SHELL` 没设时 macOS 按 `/bin/zsh`、Linux 按 `/bin/bash` 处理：

| `SHELL` 里的名字 | 返回 |
|------------------|------|
| `bash` | macOS `~/.bash_profile`，Linux `~/.bashrc` |
| `zsh` | `~/.zshrc` |
| `fish` | `~/.config/fish/config.fish` |
| `csh` | `~/.cshrc` |
| `tcsh` | `~/.tcshrc` |
| `ksh` | `~/.kshrc` |
| `sh`、`dash` 和其他不认识的 | `~/.profile` |

```python
from pykunlun.envinfo import osenv

osenv.get_shell_profile_path()  # None（Windows）；macOS/Linux 返回如 /home/xxx/.bashrc 的路径
osenv.get_shell_profile_path(lambda shell, home: f"{home}/.config/nushell/env.nu")
# None（Windows 不调用 resolver）；macOS/Linux 返回拼出的路径
```

`resolver` 优先于上表，用来补充内置表里没有的 shell（nushell 之类），或覆盖默认路径；
拿不准平台时可以在 resolver 里自己调 `is_macos()`。

## Python 解释器信息（pyinfo）

要知道当前代码跑在哪个 Python 上（打日志、起子进程再调 python、排查 venv）时用这组函数。

| 函数 | 返回 |
|------|------|
| `get_python_executable()` | `str`：当前解释器可执行文件的路径，即 `sys.executable` |
| `get_python_home()` | `str`：Python 安装根目录，即 `sys.prefix`，含义同 `JAVA_HOME`。venv 里是虚拟环境的根目录；系统级安装在 Windows 是 `C:\Python313` 这样的目录；macOS framework build 是 `.../Versions/3.13` |
| `get_python_bin_dir()` | `str`：解释器所在的可执行文件目录，Windows 是 `Scripts`，Unix 是 `bin`。经标准库 `sysconfig` 解析，自动适配 venv、conda、Homebrew、Cygwin/MSYS2 等安装方式 |

`get_python_home()` 返回的目录下通常没有解释器本体——解释器在 `get_python_bin_dir()` 那层。

```python
from pykunlun.envinfo import pyinfo

pyinfo.get_python_executable()   # 当前解释器的路径
pyinfo.get_python_home()         # Python 安装根目录（venv 时是虚拟环境的根）
pyinfo.get_python_bin_dir()      # 可执行文件目录：Windows 的 Scripts / Unix 的 bin
```

本库自己也在用：`pykunlun.system.pip` 起子进程装包时，默认命令就是 `get_python_executable()` 的返回值。

## 包名识别（pkginfo）

两个名字先分清：**包名**是 `import` 时用的名字（`PIL`、`yaml`）；**分发名**是 PyPI 上的安装名、
发行版元数据里的 `Name`（`Pillow`、`PyYAML`）。两者大多数时候相同，发布时改了名就不同。

### 本库的顶级包名

`get_own_top_package_name() -> str`，无参数，恒返回 `'pykunlun'`。

给本库内部各模块统一引用用，调用方别拿它取自己应用的包名——直接写字面量。

### 调用方的顶级包名

库代码在运行中识别"是谁在调我"时用 `get_caller_top_package_name(skip_packages=None) -> str`。
cli 框架的 `--version`、应用数据目录的默认子目录名，都靠它。

谁算调用方：从调用本函数的那一帧开始沿调用栈向上，找第一个顶级包名不在跳过集合里的帧，
返回它的顶级包名。跳过集合默认只有 `pykunlun`——本库自己的帧不算调用方；中间封装库要把
自己的包名传进 `skip_packages` 才会被跳过，这样才能穿透到真正的应用。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `skip_packages` | list[str] \| None | 否 | `None` | 额外视为"库内部"跳过的包名。传 `'mylib.core'` 这类带点的名字也行，比较时取顶级 `'mylib'` |

返回值和边界：

- 库 `mylib` 的代码里直接调用，返回 `'mylib'`：`mylib` 不在默认跳过集合里，它就是调用方。
- 应用 `shop` 调 `mylib`、`mylib` 想继续找应用，传 `skip_packages=["mylib"]`，返回 `'shop'`。
- 按顶级包名严格比较：`skip_packages=["mylib"]` 不会跳过 `mylib_ext`。
- 整条栈都找不到带包名的外部帧时——pykunlun 自己的测试、直接写在脚本里、REPL、
  `python -c`，这些场景的调用帧没有包名——回退到沿途最近遇到的库包名；一个都没有，
  再回退 `'pykunlun'`。

```python
import sys
import tempfile
from pathlib import Path

from pykunlun.envinfo import pkginfo

# 在临时目录里搭两个最小的包：应用 shop 调库 mylib，mylib 里调用本函数
base = Path(tempfile.mkdtemp())
mylib = base / "mylib"
mylib.mkdir()
(mylib / "__init__.py").write_text("", encoding="utf-8")
(mylib / "core.py").write_text(
    "from pykunlun.envinfo import pkginfo\n"
    "\n"
    "def who(skip_packages=None):\n"
    "    return pkginfo.get_caller_top_package_name(skip_packages)\n",
    encoding="utf-8",
)
shop = base / "shop"
shop.mkdir()
(shop / "__init__.py").write_text("", encoding="utf-8")
(shop / "app.py").write_text(
    "from mylib.core import who\n"
    "\n"
    "def run(skip_packages=None):\n"
    "    return who(skip_packages)\n",
    encoding="utf-8",
)
sys.path.insert(0, str(base))

from shop.app import run

run()                # 'mylib' —— mylib 不在跳过集合里，它就是调用方
run(["mylib"])       # 'shop' —— 跳过 mylib，穿透到真正的应用
```

直接写在脚本顶层时整条栈没有带包名的帧，拿到的是回退值：

```python
from pykunlun.envinfo import pkginfo

pkginfo.get_caller_top_package_name()   # 'pykunlun' —— 脚本、REPL、python -c 里的回退值
```

## 版本与分发名查询（pkginfo）

### 包名转分发名

`get_distribution_name(package_name) -> str | None`：查包名对应的分发名。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `package_name` | str | 是 | - | 包名（`import` 时用的名字）。带点的名字如 `'pykunlun.envinfo'` 取顶级再查 |

返回对应的分发名，可以直接传给 `importlib.metadata` 的函数；包没装或映射里没有返回 `None`。
一个顶级包被多个分发声明时（罕见）返回其中任意一个。

缓存：查到的结果存 30 分钟；`None` 不缓存，装上包后重试即可查到。

```python
from pykunlun.envinfo import pkginfo

pkginfo.get_distribution_name("pykunlun")          # 'pykunlun'
pkginfo.get_distribution_name("yaml")              # 'PyYAML'（环境里装了 PyYAML 时）
pkginfo.get_distribution_name("no-such-pkg-xyz")   # None
```

### 查包版本

`get_package_version(name) -> str`：查已安装包的版本号，分发名和包名都能当入参。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `name` | str | 是 | - | 分发名或包名。先按分发名查；查不到再按包名桥接（`yaml` 桥到 `PyYAML`） |

返回版本字符串。包没安装时抛 `PackageNotFoundError`（`importlib.metadata` 的异常，
`pykunlun.envinfo.pkginfo` 里也导入了，两种导入方式都能捕获），不做静默回退——包的代码能
import 而元数据查不到，说明安装有问题，报出来有助于定位。

缓存：查到的版本存 30 分钟；异常不缓存，没装时报错，装上后重试即成功。

```python
from importlib.metadata import PackageNotFoundError

from pykunlun.envinfo import pkginfo

pkginfo.get_package_version("pykunlun")            # 已安装的 pykunlun 版本号
pkginfo.get_package_version("yaml")                # 装了 PyYAML 时返回它的版本号，和查 'PyYAML' 一致
pkginfo.get_package_version("no-such-pkg-xyz")     # PackageNotFoundError
```

运行中升级了包、要立即拿到新版本时，清掉函数自带的缓存：

```python
from pykunlun.envinfo import pkginfo

pkginfo.get_package_version.cache.clear()      # 版本缓存；分发名缓存同理用 get_distribution_name.cache
```

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| 往 `get_app_home` 返回的目录里写文件报 `FileNotFoundError` | 只拼路径、不创建目录 | 写之前 `os.makedirs(目录, exist_ok=True)` |
| 设了 `APPDATA` 或 `XDG_CONFIG_HOME`，但指向的目录还没建，结果落到了 `~/.appdata` | 回退判断检查目录是否真实存在，不存在就整体回退到 `~/.appdata` | 先把环境变量指向的目录建出来，再调 `get_app_home` |
| 脚本、REPL、`python -c` 里 `get_caller_top_package_name()` 返回 `'pykunlun'` | 这些场景的调用帧没有包名，栈上找不到外部调用方 | 把调用放进自己的包里；或直接写自己的包名 |
| 运行中升级了包，`get_package_version` 一段时间内仍返回旧版本号 | 版本和分发名的查询结果缓存 30 分钟 | `get_package_version.cache.clear()`；"没装"的报错不缓存，装上后重试即生效 |

| 组件 | 要求 | 说明 |
|------|------|------|
| Python | ≥ 3.10 | `importlib.metadata.packages_distributions()` 在 3.10 才提供 |
| 第三方依赖 | 无 | 三个子模块只用标准库 |
| 平台 | Windows / macOS / Linux | 目录与 shell 推断的平台差异见前面各节；本篇在 Windows 上实跑核对，macOS、Linux 的行为按源码与标准库语义写出，见待确认事项 |

## 完整示例

一个命令行工具的 `doctor` 自检：打印环境信息，把默认配置放进应用数据目录。

```python
import os
from pathlib import Path

from pykunlun.envinfo import osenv, pkginfo, pyinfo


def doctor(app_name):
    """打印环境信息，准备应用数据目录，返回配置文件路径。"""
    app_dir = osenv.get_app_home(app_name)
    os.makedirs(app_dir, exist_ok=True)          # 目录查询不创建目录，写文件前先建
    cfg = Path(app_dir) / "config.ini"
    if not cfg.exists():
        cfg.write_text("[server]\nhost=example.com\n", encoding="utf-8")

    print(f"系统：{osenv.get_os_name()} {osenv.get_os_release()}（{osenv.get_os_arch()}）")
    print(f"Python：{pyinfo.get_python_executable()}，可执行目录：{pyinfo.get_python_bin_dir()}")
    print(f"pykunlun：{pkginfo.get_package_version('pykunlun')}")
    print(f"配置文件：{cfg}")
    return cfg


doctor("myapp")
# 输出因机器而异。配置文件的位置：
# Windows 形如 %APPDATA%\myapp\config.ini
# macOS 形如 ~/Library/Application Support/myapp/config.ini
# Linux 形如 ~/.config/myapp/config.ini（设了 XDG_CONFIG_HOME 就用它）
```

## 待确认事项

- [待确认：osenv 的目录解析与 shell 配置推断在 macOS、Linux 上的实测结果；仓库里没有 envinfo 的单元测试，文中各平台的返回形式按源码与标准库语义写出，只在 Windows 上实跑核对过]
- [待确认：`get_os_release()` 在 macOS 上返回 Darwin 内核版本、`get_os_arch()` 在各系统上的取值，均来自标准库 `platform` 的文档语义，没有在对应系统上实测]
