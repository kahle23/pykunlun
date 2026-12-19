# system — 环境变量永久写入的抽象与 pip 多镜像安装

> `pykunlun.system` 管两件要动系统的事：环境变量的持久写入（`env_var` 子模块）和 pip 装包（`pip` 子模块）。
> `env_var` 只定义策略接口 `EnvVarService` 和平台注册表 `EnvVarManager`，本身不带任何平台实现；
> `pip` 把 install、upgrade、uninstall 封装成函数，首选镜像不通自动换下一个。

**调用前先确认这两个子模块都会永久改动机器**：`EnvVarService` 的写入直接改注册表（Windows）
或 shell 配置文件（macOS、Linux），重开终端仍然在；`pip` 的安装、升级、卸载直接改变目标 Python
环境。两个子模块都没有"试运行"模式。

## 模块概述

| 子模块 | 干什么 |
|--------|--------|
| `env_var` | 环境变量管理的抽象接口 `EnvVarService`、写入范围常量、平台注册表 `EnvVarManager` |
| `pip` | pip 安装、升级、卸载的函数封装；多镜像自动切换；可指定目标解释器 |

和别的包的分工：

- 只读的环境查询（平台、用户目录、应用数据目录、shell 配置文件路径、解释器路径、包版本）在
  `pykunlun.envinfo`，见 [envinfo](../envinfo/README.md)。本篇只管"写"：写环境变量、改 Python 环境。
- 平台实现不在本库：`windows`、`unix`（macOS、Linux 归这一类）两个实现由上层包 baibao 提供，
  `baibao.system.env_var` 在导入时把 `WindowsEnvService`、`UnixEnvService` 注册进一个现成的
  `EnvVarManager` 实例 `env_var_manager`。要支持别的平台，照[扩展机制](#扩展机制)自己写。
- `pip` 零第三方依赖、本库自带：直接调目标解释器的 `python -m pip`。

## 快速上手

```python
# 环境变量：抽象在本库，平台实现在上层包 baibao（需先安装 baibao）
from baibao.system.env_var import env_var_manager

svc = env_var_manager.get_service()       # 按当前系统自动选实现
svc.set_var("MYAPP_LOG_LEVEL", "DEBUG")   # True —— 永久写入，并同步当前进程

# pip：本库自带，装包自动在多个镜像站之间切换
from pykunlun.system import pip

pip.install("requests")                   # (True, 'Command succeeded: ... using mirror [镜像]')
```

上面两处调用都是真的写系统：一行真的写环境变量，一行真的装包。只想先看看不动系统，
从下面的"读取"和 `pip.get_python_command()` 这类只读调用开始。

## 环境变量：写入与读取（EnvVarService）

### 三个写入方法（永久生效）

| 方法 | 签名 | 干什么 |
|------|------|--------|
| `set_var` | `set_var(name, value, scope=None) -> bool` | 设一个环境变量，永久生效 |
| `append_to_path` | `append_to_path(value) -> bool` | 把一个目录追加到 PATH 末尾 |
| `remove_from_path` | `remove_from_path(value) -> bool` | 从 PATH 移除一个目录 |

`set_var` 的参数：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `name` | str | 是 | - | 环境变量名 |
| `value` | str | 是 | - | 值 |
| `scope` | int \| None | 否 | `None` | 写入范围：`SCOPE_SYSTEM`(1) 系统级、`SCOPE_USER`(2) 用户级。`None` 由实现决定——Windows 落到系统级、Unix 落到用户级，两平台不一致，见坑表 |

写入范围常量在 `pykunlun.system.env_var` 模块上：

```python
from pykunlun.system import env_var

env_var.SCOPE_SYSTEM   # 1 —— 系统级
env_var.SCOPE_USER     # 2 —— 用户级
```

返回值与异常：成功返回 `True`；失败返回 `False`（权限不足、拿不到 shell 配置文件路径等）。
Windows 的系统级写入需要管理员权限。Unix 不支持系统级，传 `scope=env_var.SCOPE_SYSTEM` 抛
`ValueError`。

用法（用 baibao 注册好的管理器取当前平台的实现）：

```python
from baibao.system.env_var import env_var_manager
from pykunlun.system import env_var

svc = env_var_manager.get_service()

svc.set_var("MYAPP_LOG_LEVEL", "DEBUG")   # True
svc.set_var("MY_SERVICE_URL", "http://localhost:8000", scope=env_var.SCOPE_USER)  # True —— 明确写用户级
```

### 两个读取方法（只读当前进程）

- `get_var(name, default="") -> str`：读一个环境变量，等价于 `os.environ.get(name, default)`。
- `get_path_str(default="") -> str`：读 PATH 的原始字符串，等价于 `os.environ.get("PATH", default)`。

两个方法在基类里就有默认实现，读的都是**当前进程**的环境，不是持久层。所以刚 `set_var` 成功就能
读到新值（写入实现会同步当前进程）；别的进程永久写入的，本进程没继承到就读不到。

```python
from baibao.system.env_var import env_var_manager

svc = env_var_manager.get_service()   # 按当前系统自动选；Windows 上是 WindowsEnvService
svc.platform                          # 'windows'
svc.get_var("PATH", "")               # 当前进程的 PATH 原始字符串；没有时返回 ''
svc.get_path_str()                    # 与上一行等价，专门取 PATH
```

### 平台实现从哪来

- 本库只有抽象和注册表，装完 pykunlun 直接取实现会报 `ValueError`：`get_service` 找不到注册。
- Windows、Unix（macOS、Linux）的实现由上层包 baibao 提供：
  `from baibao.system.env_var import env_var_manager`，导入时已注册 `windows`、`unix` 两个平台。
- 别的平台，或者想换掉默认行为：继承 `EnvVarService` 写一个，见[扩展机制](#扩展机制)。

## 三个系统的行为差异

本节的具体行为来自上层包 baibao 的 `WindowsEnvService` 和 `UnixEnvService`。本库的契约只有一条：
写入要永久生效，并且同步当前进程。

| 操作 | Windows | macOS / Linux |
|------|---------|---------------|
| 设变量 `set_var` | `scope=None` 或 `SCOPE_SYSTEM` 写系统级（HKLM，要管理员）；`SCOPE_USER` 写用户级（HKCU） | 只支持用户级（`scope=None` 或 `SCOPE_USER`）；传 `SCOPE_SYSTEM` 抛 `ValueError` |
| 持久化到哪 | 注册表：PowerShell 写入，系统级失败回退 `reg` 命令 | shell 配置文件追加一行 `export NAME="VALUE"`，文件按 `SHELL` 推断，对应关系见 [envinfo](../envinfo/README.md) |
| 设同名变量 | 覆盖旧值 | 追加新的 `export` 行，shell 以最后一行为准，旧行留在文件里 |
| 追加 PATH `append_to_path` | 追加到**系统** PATH（HKLM，要管理员），分号分隔 | 配置文件追加 `export PATH="$PATH:路径"`，冒号分隔 |
| 移除 PATH `remove_from_path` | 从系统 PATH 删掉该条目 | 删掉配置文件里含该路径且含 `PATH` 的行 |
| 失败时 | 返回 `False`：权限不足，或 PowerShell 和 `reg` 都不可用（用户级写入只有 PowerShell 一条路） | 返回 `False`：拿不到 shell 配置文件路径或写入失败；系统级抛 `ValueError` |

写成功之后谁能看到：

| 谁 | 能否看到 | 原因 |
|----|----------|------|
| 当前进程 | 立即 | 写入实现同步改了当前进程的 `os.environ`，`get_var` 马上读到；之后起的子进程也继承得到 |
| 新开的终端 | 能看到 | Windows 的终端从注册表加载环境；Unix 的新交互 shell 重新执行配置文件 |
| 已经开着的终端和程序 | 看不到 | 环境在进程启动时定型，要重开才加载 |

重复追加、重复设置：

| 操作 | 行为 |
|------|------|
| Windows `append_to_path`，路径已在系统 PATH | 跳过写入、返回 `True`，不会重复；当前进程的 PATH 也不动 |
| macOS / Linux `append_to_path`，配置文件里已出现该路径 | 同样跳过；条件是文件里出现该路径子串、且文件里出现过 `PATH` 字样，按子串匹配，偏宽，见坑表 |
| macOS / Linux `set_var`，完全相同的 `export` 行已存在 | 跳过写入，只同步当前进程 |
| 两平台 `remove_from_path`，路径本来不在 | 返回 `True`，什么都不改 |

## 环境变量：平台注册表（EnvVarManager）

`EnvVarManager` 按平台标识（`windows`、`unix` 这类小写名）存取 `EnvVarService` 实例。

| 方法 | 返回 | 说明 |
|------|------|------|
| `register_service(platform, service)` | 无 | 注册或替换一个平台的实现；`platform` 转小写存 |
| `unregister_service(platform)` | `bool` | 注销；平台不在注册表返回 `False` |
| `get_service(platform=None)` | `EnvVarService` | 取实现；`None` 按当前系统自动选（只有 `windows` 和 `unix` 两类，macOS 归 `unix`）；没有注册抛 `ValueError`，报错里带已注册的平台名 |
| `get_supported_platforms()` | `list[str]` | 已注册的平台标识，按注册顺序 |

```python
from pykunlun.system import EnvVarManager

manager = EnvVarManager()
manager.get_supported_platforms()   # [] —— 注册表是实例属性，新实例里什么都没有
manager.get_service()               # ValueError —— 当前平台的实现还没注册
```

三条使用规则：

- 注册表是实例属性：每个 `EnvVarManager` 各有一份，互不共享。和 `cacheutil`、`maskutil` 不同，
  这里没有模块级默认实例，用就先 `EnvVarManager()`。
- `platform` 名不区分大小写：`register_service("UNIX", svc)` 之后 `get_service("unix")` 取得到。
- 注册表没有加锁：启动时注册、之后只读取的用法没问题；多线程同时对同一个实例注册、注销要自己加锁。

## 扩展机制

`EnvVarService` 是抽象基类，扩展点就是它：继承并实现三个写入方法，构造时给 `platform` 标识。
读取方法 `get_var`、`get_path_str` 已有默认实现（读当前进程环境），不需要读持久层就不用覆盖。

写入方法的契约有三条：

1. 持久化：Windows 写注册表，Unix 写 shell 配置文件，写入在进程退出后仍然有效。
2. 同步当前进程：写成功要同时改 `os.environ`——基类的 `get_var` 读的是当前进程，不同步就读不到刚写的值。
3. 报告成败：返回 `bool`；不支持的操作抛异常（参考 Unix 实现对系统级抛 `ValueError`）。

一个只同步当前进程、不持久化的桩实现，单元测试和演示流程用：

```python
import os

from pykunlun.system import EnvVarManager, EnvVarService


class ProcessOnlyEnvService(EnvVarService):
    """只同步当前进程、不持久化的桩实现。"""

    def __init__(self) -> None:
        super().__init__(platform="stub")

    def set_var(self, name: str, value: str, scope: int | None = None) -> bool:
        os.environ[name] = value    # 契约的一半：同步当前进程
        return True                 # 另一半（写注册表 / rc 文件）由真实实现补上

    def append_to_path(self, value: str) -> bool:
        os.environ["PATH"] = f"{os.environ.get('PATH', '')};{value}"   # 桩统一用分号；真实实现按平台取分隔符（Unix 冒号）
        return True

    def remove_from_path(self, value: str) -> bool:
        parts = [p for p in os.environ.get("PATH", "").split(";") if p and p != value]
        os.environ["PATH"] = ";".join(parts)
        return True


manager = EnvVarManager()
manager.register_service("windows", ProcessOnlyEnvService())
manager.register_service("unix", ProcessOnlyEnvService())
svc = manager.get_service()         # 按当前系统自动选，任何系统上都取得到
manager.get_supported_platforms()   # ['windows', 'unix']
```

拿这个桩调写入方法（`svc.set_var("A", "1")` 这类）只改当前进程的 `os.environ`，进程退出即失；
真实实现照契约第 1 条把持久化补上。baibao 的两个实现就是照这个契约写的，可当参照。

## pip：安装、升级、卸载

脚本里补依赖、装完直接用时用这组函数。

| 函数 | 说明 |
|------|------|
| `install(packages, timeout=300, mirrors=None)` | 安装；内部执行 `pip install` |
| `upgrade(packages, timeout=300, mirrors=None)` | 升级；内部执行 `pip install --upgrade` |
| `uninstall(packages, timeout=300)` | 卸载；内部执行 `pip uninstall -y`，不弹确认；没有 `mirrors` 参数，卸载不联网 |

参数：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `packages` | str \| list[str] | 是 | - | 包名，可带版本号（`requests==2.31.0`）；传列表逐个处理 |
| `timeout` | int | 否 | `300` | 每个镜像一次尝试的超时秒数 |
| `mirrors` | list[str] \| None | 否 | `None` | 镜像列表，`None` 用 `DEFAULT_MIRRORS`；只有 `install`、`upgrade` 有 |

返回值：

- `packages` 是字符串：`(成功标志, 结果信息)`。成功时结果信息是 `'Command succeeded: <命令> using mirror [<镜像>]'`；失败时是错误摘要。
- `packages` 是列表：`(成功名单, 失败名单)`。失败名单每项形如 `'包名: 错误摘要'`。
- 空列表直接返回 `([], [])`，不发任何命令。
- 列表是逐个串行安装，一个包失败不影响后面的包。

```python
from pykunlun.system import pip

pip.install("requests==2.31.0")    # (True, 'Command succeeded: ...') —— 装指定版本
installed, failed = pip.install(["requests", "pyyaml", "no-such-pkg-xyz"])
installed                          # ['requests', 'pyyaml'] —— 装上的
failed                             # ['no-such-pkg-xyz: Command failed: ...'] —— 没装上的带原因
pip.uninstall("requests")          # (True, '...') —— 自动加 -y，不询问
```

## pip：execute 与镜像源

`install`、`upgrade`、`uninstall` 都经过 `execute`。要发这三个之外的 pip 子命令
（`list`、`show`、`freeze` 等）时直接用它。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `command` | str | 是 | - | pip 子命令：`install`、`uninstall`、`list`、`show`、`freeze` 等 |
| `args` | list[str] \| None | 否 | `None` | 参数和包名，如 `["requests", "--upgrade"]` |
| `timeout` | int | 否 | `300` | 每个镜像一次尝试的超时秒数 |
| `mirrors` | list[str] \| None | 否 | `None` | 镜像列表；`None` 或空列表只执行一次、不加镜像参数 |

`mirrors=None` 在 `execute` 和 `install` 里含义不同：`execute` 不带镜像直接执行一次；
`install`、`upgrade` 会换成 `DEFAULT_MIRRORS`。

返回 `(成功标志, 信息)`：

- 成功：`'Command succeeded: <完整命令> using mirror [<镜像>]'`；没用镜像时没有 mirror 部分。
- 全部失败：`'Command failed: <完整命令>[ using N mirrors]'`，换行后接逐次尝试的错误。
- 信息里是拼出来的命令，不是 pip 的输出。

默认镜像（`DEFAULT_MIRRORS`），按优先级从高到低：

| 优先级 | 镜像 |
|--------|------|
| 1 | 清华 `https://pypi.tuna.tsinghua.edu.cn/simple/` |
| 2 | 阿里云 `https://mirrors.aliyun.com/pypi/simple/` |
| 3 | 中科大 `https://mirrors.ustc.edu.cn/pypi/web/simple/` |
| 4 | 官方 `https://pypi.org/simple/` |

镜像机制：每个镜像按顺序各试一次，命令里自动加 `-i <镜像> --trusted-host <镜像域名>`；
一次失败（非零退出、超时、起不了子进程）就换下一个；`timeout` 是单次尝试的上限，
镜像越多最坏总耗时越长。命令本身失败（比如包名不存在）也算一次失败，同样换下一个镜像。

```python
from pykunlun.system import pip

# execute 经 subprocess 起子进程执行真实的 pip 命令，本块不实跑
ok, msg = pip.execute("list")   # 不传 mirrors：直接执行一次，不走镜像
ok                              # True
ok, msg = pip.execute("install", ["requests"], timeout=120, mirrors=pip.DEFAULT_MIRRORS[:2])
# 只用前两个镜像装；每个镜像最多等 120 秒
```

```python
from pykunlun.system import pip

pip.DEFAULT_MIRRORS[0]     # 'https://pypi.tuna.tsinghua.edu.cn/simple/'
len(pip.DEFAULT_MIRRORS)   # 4 —— 清华、阿里云、中科大、官方，按优先级从高到低
pip.get_python_command()   # 当前解释器的路径：默认把包装进正在运行的这个 Python
```

## pip：指定目标 Python

默认把包装进"正在运行这段代码的 Python"——导入本模块时取 `pyinfo.get_python_executable()`
记下来当目标（这个查询见 [envinfo](../envinfo/README.md)）。给别的解释器装（比如给打包环境预装依赖）
用 `set_python_command` 换：

| 函数 | 说明 |
|------|------|
| `get_python_command() -> str` | 当前用的 Python 命令 |
| `set_python_command(command)` | 换目标解释器。进程级全局：设了之后，这个进程里后续所有 pip 调用都换过去 |

```python
from pykunlun.system import pip

pip.get_python_command()                              # 当前解释器的路径
pip.set_python_command("D:\\Python39\\python.exe")    # 换目标；此后 install/upgrade/uninstall 都进它
pip.get_python_command()                              # 'D:\\Python39\\python.exe'
```

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| Windows 上 `set_var` 不传 `scope` 返回 `False`（普通权限跑） | `scope=None` 的默认两平台不同：Windows 落到系统级（HKLM，要管理员），Unix 落到用户级 | 日常配置显式传 `scope=env_var.SCOPE_USER` |
| Unix 上 `set_var(..., scope=env_var.SCOPE_SYSTEM)` 抛 `ValueError` | 上层实现不做系统级（要 root 改 `/etc/environment` 一类文件） | 系统级配置用管理员手段手工改，程序里只用用户级 |
| 设完了，别的终端里 `echo $MYAPP_HOME`（Windows 是 `echo %MYAPP_HOME%`）还是空 | 已经开着的终端在启动时定型，不会重新加载 | 重开终端再验证 |
| Unix 上 `append_to_path` 返回 `True`，新终端里却没有这个路径 | 去重按子串判断：路径被配置文件里更长的路径包含时，误判"已存在"而跳过 | 先 `remove_from_path` 再 `append_to_path`；或手工改配置文件 |
| Unix 的 `remove_from_path` 把不相干的配置行也删了 | 过滤条件是"该行含路径且含 `PATH` 字样"，`export MYAPP_PATH=...` 这类行也会命中 | 路径别和 `PATH` 字样写进同一行；删完检查一遍配置文件 |
| Unix 的 shell 配置文件里残留多个 `# Add to PATH` 注释行 | 追加时带一行注释，移除时只删含路径的行，注释不清 | 无害，手工清理即可 |
| `pip.execute` 的信息里看不到装了哪个版本 | 它返回拼好的命令和镜像，不是 pip 的输出 | 用 `pykunlun.envinfo.pkginfo.get_package_version` 查版本，见 [envinfo](../envinfo/README.md) |
| 包名写错，`pip.install` 等好一会儿才报失败 | 命令失败也算一次失败，会把每个镜像挨个试完才汇总 | 传 `mirrors` 缩小重试范围；装前先用 `get_package_version` 查现有版本 |
| 自定义镜像报 `IndexError` | 镜像域名要从 URL 里提取来拼 `--trusted-host`，不是标准 URL 时提取失败 | 写完整的 simple 地址，如 `https://mirrors.example.com/simple/` |
| 包装进了别的 Python | 目标解释器是导入时记录的，可能被 `set_python_command` 改过 | `pip.get_python_command()` 先确认；不对就 `set_python_command` 换回来 |

| 组件 | 要求 | 说明 |
|------|------|------|
| Python | ≥ 3.10 | 与库整体一致 |
| Windows 权限 | 写系统级要管理员 | 用户级（HKCU）不需要 |
| Windows 命令依赖 | PowerShell（优先），回退 `reg` | 用户级写入只有 PowerShell 一条路，`reg` 回退只管系统级 |
| macOS / Linux | 仅用户级 | 系统级抛 `ValueError` |
| 上层包 baibao | 提供 `WindowsEnvService`、`UnixEnvService` | `baibao.system.env_var` 导入时注册进现成的 `env_var_manager` |

## 完整示例

给团队工具做安装脚本：装依赖，把工具目录写进用户 PATH 和专用变量，新开的终端直接可用。

```python
from baibao.system.env_var import env_var_manager
from pykunlun.system import env_var, pip


def setup_workspace(tools_dir: str) -> None:
    """装依赖，把工具目录写进用户 PATH 和专用变量。"""
    installed, failed = pip.install(["requests", "pyyaml"])   # 依赖装进当前解释器
    if failed:
        raise RuntimeError(f"有依赖没装上: {failed}")

    svc = env_var_manager.get_service()
    svc.append_to_path(tools_dir)        # 已存在会跳过，重复执行安全
    svc.set_var("WORKSPACE_TOOLS", tools_dir, scope=env_var.SCOPE_USER)

    # 当前进程立刻能读到；别的终端重开后生效
    print(svc.get_var("WORKSPACE_TOOLS"))


setup_workspace("C:\\Users\\xxx\\tools\\bin")
# 输出：C:\Users\xxx\tools\bin
```

## 待确认事项

- [待确认：env_var 的三个写入方法没有在本机实跑（会改注册表 / shell 配置文件）；写入契约按 `EnvVarService` 的 docstring 写，三平台的具体行为按上层包 baibao 的 `WindowsEnvService`、`UnixEnvService` 源码写出，baibao 侧也没有对应的单元测试]
- [待确认：pip 对真实 PyPI 和各镜像站的安装行为；tests/system/test_pip.py 把 subprocess 全部 mock 掉，验证到的是命令拼装、镜像切换顺序和消息格式，没有发起真实网络安装]
