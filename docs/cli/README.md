# cli — 命令行框架：定义、注册、分发命令

> `pykunlun.cli` 提供命令系统的核心抽象与运行时：继承 `Command` 写命令类，注册到
> `CommandManager`，入口 `main_cli()` 读 `sys.argv` 分发执行。帮助命令、退出码、
> 输出编码、结果分隔符这些跨命令的公共约定由框架统一承担。只用标准库，零依赖。

pykunlun 自己是纯编程库，不带命令行入口；这个包给基于它的应用搭命令行。一个子命令一个类，
上层包 baibao 的 `python -m baibao`（20 多个命令）就建在本框架上，本篇不展开 baibao。

## 模块概述

| 组件 | 干什么 |
|------|--------|
| `Command` | 命令抽象基类：`name`、`description`、`execute(ctx)` 必须实现，`abbr`、`usage` 有默认值 |
| `HelpCommand` | 内置帮助命令（`help`，缩写 `h`）的默认实现，可继承改写 |
| `CommandManager` | 命令的注册、查找、执行，以及命令行入口 `main_cli()` |
| `CliContext` | 一次命令执行期间的上下文：原始参数、当前参数、命令名、全局标记 |
| `CommandNotFoundError` | 命令未找到异常（框架内部用来触发"未知命令"提示） |
| `cli_context_holder` | "当前 CliContext" 槽位，命令执行期间由 `main_cli` 挂载 |

和别的包的分工：

- 本包只有框架、不带任何具体命令；pykunlun 自身没有 `python -m pykunlun` 入口。
  具体命令定义在使用它的应用里。
- `--version` 打印的是调用方包的版本：框架从调用栈识别调用方顶级包，靠的是
  [envinfo](../envinfo/README.md#包名识别pkginfo) 的 `get_caller_top_package_name`。
- `CliContext` 继承 `pykunlun.context.Context`，`cli_context_holder` 是 `ContextHolder`
  实例；get/using 等机制见 [context](../context/README.md)。

## 快速上手

```python
import sys
from pykunlun.cli import Command, CommandManager


class Hello(Command):
    @property
    def name(self): return "hello"

    @property
    def description(self): return "向人问好"

    def execute(self, ctx):
        target = ctx.current_args[0] if ctx.current_args else "世界"
        print(f"你好，{target}")
        return True


manager = CommandManager()
manager.register(Hello())                # None
sys.argv = ["myapp", "hello", "张三"]    # main_cli 读 sys.argv[1:]；真实程序由解释器带入
manager.main_cli()                       # 打印：你好，张三
```

三步：写命令类、注册、调 `main_cli()`。命令自己的参数从 `ctx.current_args` 取；
返回 `True` 表示成功，`False` 表示失败（退出码 1）。

## 定义一个命令

每个子命令写一个类。类成员和各自的约定：

| 成员 | 必须实现 | 说明 |
|------|----------|------|
| `name` | 是 | 命令名，**不带 `--` 前缀**，如 `help`。用户输入的第一个参数转小写后与它逐字比较 |
| `description` | 是 | 一句话描述，出现在命令清单里 |
| `execute(ctx)` | 是 | 执行命令。自己的参数从 `ctx.current_args` 取（命令名和全局标记已剥掉），跨切面信息也经 `ctx` 读（如 `ctx.print_delim()`） |
| `abbr` | 否 | 缩写，不带 `-` 前缀，如 `h`。默认 `None`（无缩写） |
| `usage` | 否 | 用法文本，`help 命令名` 和 `show_usage()` 会显示。默认 `"{name} [参数1] [参数2] ..."` |

三个必须实现的成员缺一个，实例化时抛 `TypeError`。完整写法（一个命令类的实际样子）：

```python
from pykunlun.cli import Command, CliContext


class Greet(Command):
    @property
    def name(self) -> str:
        return "greet"

    @property
    def abbr(self) -> str | None:
        return "g"

    @property
    def description(self) -> str:
        return "向人问好"

    @property
    def usage(self) -> str:
        return "greet [名字]"

    def execute(self, ctx: CliContext):
        name = ctx.current_args[0] if ctx.current_args else "World"
        ctx.print_delim()            # 设了 --delim 时结果前后各一行分隔符；没设时不输出
        print(f"你好，{name}！")
        ctx.print_delim()
        return True
```

命令名带不带 `--`，约定只有一条：不带。框架本身不校验、按字符串原样匹配，
所以理论上写 `--greet` 也能跑，但所有上层包的命令都不带前缀，别破例。
`Greet`、`greet`、`GREET` 都能命中 `greet`，`g` 命中缩写——查找一律不区分大小写。

`execute` 的返回值决定进程退出码：

| `execute` 返回 | 结果 |
|----------------|------|
| `False` | 退出码 1（失败） |
| `None`、`True`、任意其他值（含结果数据） | 退出码 0（成功） |
| 抛异常 | 框架不捕获，异常向上传播；从 `python -m` 入口运行时解释器打印 traceback，进程退出码 1 |

命令结果走 stdout 承载，`main_cli()` 的返回值固定是 `None`。失败原因写进输出
（日志、错误说明），退出码只回答"成没成"——所以失败分支必须显式 `return False`，
漏了就是隐式返回 `None`，按成功算。

参数解析自己做：参数少时直接读 `ctx.current_args`，参数多可以用标准库 `argparse`
接手：`parser.parse_args(ctx.current_args)`（`--delim`、`--output-charset` 已被框架剥掉，
不会和命令自己的选项打架）。argparse 解析失败会自己 `sys.exit(2)`，退出码是 2 不是 1，见坑表。

## 注册与查找

`CommandManager` 是普通类，没有单例，直接实例化，各实例互不影响。实例方法内部有锁保护，
多线程可以同时注册、查找、执行；命令执行中同一线程再调注册方法也不会死锁（锁可重入）。

| 方法 | 说明 |
|------|------|
| `register(command)` | 注册命令实例。缩写已被别的命令占用、名称或缩写与帮助命令冲突、传入 `HelpCommand` 实例，抛 `ValueError`；同名重复注册是覆盖，后注册的生效 |
| `unregister(name)` | 注销。不区分大小写；不存在时静默；帮助命令不可注销（`ValueError`） |
| `get_command(name_or_abbr)` | 按名称或缩写取命令实例，不区分大小写，帮助命令也在查找范围内；找不到返回 `None` |
| `get_all_commands()` | 全部命令的字典（键是小写名称），含帮助命令 |
| `clear()` | 清空已注册命令和缩写映射；帮助命令保留 |
| `get_help_command()` / `set_help_command(cmd)` | 取、换帮助命令，见[扩展机制](#扩展机制) |

```python
from pykunlun.cli import Command, CommandManager


class Ping(Command):
    @property
    def name(self): return "ping"

    @property
    def abbr(self): return "p"

    @property
    def description(self): return "探活"

    def execute(self, ctx): print("pong"); return True


manager = CommandManager()
manager.register(Ping())
manager.register(Ping())           # 同名重复注册是覆盖，后者生效
manager.get_command("ping")        # Ping 实例
manager.get_command("P")           # 同一个实例 —— 缩写、大小写都不敏感
manager.get_command("nope")        # None
manager.unregister("PING")         # 注销不区分大小写；不存在的名字静默跳过
manager.get_command("ping")        # None
list(manager.get_all_commands())   # ['help'] —— 帮助命令常驻，注销和 clear 都清不掉
```

与帮助命令的冲突规则：`name` 叫 `help`、`abbr` 用 `h` 都会被拒（帮助命令的名字就这两个），
注册 `HelpCommand` 实例本身也被拒——想动帮助命令只有 `set_help_command` 一条路：

```python
from pykunlun.cli import Command, CommandManager, HelpCommand


class Impostor(Command):
    @property
    def name(self): return "help"      # 想顶掉内置帮助命令

    @property
    def description(self): return "冒充帮助"

    def execute(self, ctx): return True


manager = CommandManager()
manager.register(Impostor())              # ValueError: 命令名称 'help' 与帮助命令冲突
manager.register(HelpCommand(manager))    # ValueError: 不允许通过 register 注册帮助命令
```

## 命令行入口 main_cli

### 调用形式与参数

调用形式：`manager.main_cli(on_startup=None, on_shutdown=None)`。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `on_startup` | Callable[[CliContext], None] \| None | 否 | `None` | 启动回调，命令执行前的第一步调用，接收 `ctx` |
| `on_shutdown` | Callable[[CliContext], None] \| None | 否 | `None` | 关闭回调，命令执行结束后调用（无论成败），接收 `ctx` |

`main_cli` 读 `sys.argv[1:]` 分发，从 `python -m 入口` 和普通脚本里调用都行。
它的返回值固定是 `None`，失败用 `sys.exit(1)` 表达。

### 完整流程

1. **版本标记检查**：`sys.argv[1:]` 里任意位置出现整词 `-v` 或 `--version`，打印一行
   "调用方包名 版本"后直接返回。它优先于一切命令（含 `help`），也不构建上下文，
   下面的步骤一概不走。
2. 用 `sys.argv[1:]` 构建 `CliContext`，把两个回调挂上去。
3. **初始化**：先 `on_startup`；然后扫描并剥离 `--delim`、扫描并剥离 `--output-charset`
   并应用到 stdout 和 stderr；最后取第一个参数转小写作命令名，并把它从参数里消费掉。
4. 没有命令名：转给帮助命令，打印全部命令清单。
5. 按命令名查找并执行 `execute(ctx)`。找不到：打印 `未知命令: xxx` 和一行帮助提示，
   退出码 1。
6. **收尾**：调 `on_shutdown`。命令抛异常、退出码 1 都不影响这一步执行。
7. 命令返回 `False` → `sys.exit(1)`。

两个回调的调用时机和出错行为：

| 回调 | 时机 | 抛异常会怎样 |
|------|------|--------------|
| `on_startup` | 初始化第一步，`--delim`、命令名都还没解析；`ctx` 里只有 `raw_args` 和 `current_args` | 异常向上传播：命令不执行，但 `on_shutdown` 仍会调用 |
| `on_shutdown` | 命令执行完之后，无论成功、失败还是抛异常 | 异常被框架吞掉，不改变退出码 |

```python
import sys
from pykunlun.cli import Command, CommandManager, CliContext


class Ping(Command):
    @property
    def name(self): return "ping"

    @property
    def description(self): return "探活"

    def execute(self, ctx): print("pong"); return True


def startup(ctx: CliContext):
    print(f"startup: raw={ctx.raw_args}, delim={ctx.delim_str}, cmd={ctx.command_name}")


def shutdown(ctx: CliContext):
    print("shutdown")


manager = CommandManager()
manager.register(Ping())
sys.argv = ["myapp", "--delim", "@", "ping"]
manager.main_cli(on_startup=startup, on_shutdown=shutdown)
# 打印三行：
# startup: raw=['--delim', '@', 'ping'], delim=None, cmd=None
# pong
# shutdown
```

### 退出码

| 退出码 | 什么时候 |
|--------|----------|
| `0` | 成功：命令正常返回（`None`、`True`、结果数据都算） |
| `1` | 通用失败：未知命令；命令显式返回 `False`；命令抛了未处理异常；`--output-charset` 给了不存在的编码名 |

约定只有 0 和 1 两个值：成功只有一种，失败的原因有无数种，框架不细分错误码，失败一律 1。
脚本、CI 判成败用退出码，究原因读输出。

演示失败退出码（脚本里这样核对）：

```python
import sys
from pykunlun.cli import Command, CommandManager, CliContext


class Fail(Command):
    @property
    def name(self): return "fail"

    @property
    def description(self): return "总是失败"

    def execute(self, ctx: CliContext):
        print("做不下去")
        return False


manager = CommandManager()
manager.register(Fail())
sys.argv = ["myapp", "fail"]
try:
    manager.main_cli()
except SystemExit as e:
    code = e.code

code   # 1 —— 命令显式返回 False，退出码 1
```

### 无命令与未知命令

不带命令名直接运行，打印全部命令清单；`help` 后跟命令名，打印单个命令的三行详情
（命令、描述、用法）；`help` 后跟不认识的名字，打印 `未知命令: xxx`，退出码 1。
命令名打错时，先打印 `未知命令: xxx`，再打印一行怎么看帮助：

```text
$ myapp no-such-command
未知命令: no-such-command
使用 'help' 查看可用命令
```

帮助提示那一行有两种形式：调用方包提供了 `__main__` 入口（`python -m 包名` 真实可用）时，
写成 `使用 'python -m 包名 help' 查看可用命令`；裸脚本、测试直跑这类识别不到调用方的场景，
用上面的中性形式。识别逻辑同 `--version`，见 [envinfo](../envinfo/README.md#包名识别pkginfo)。

## 全局标记

三个框架级标记，命令不用自己处理；都可以写在命令名之前或之后。

| 标记 | 取值形式 | 作用 |
|------|----------|------|
| `--delim X` 或 `--delim=X` | 两个参数，或等号连写一个参数 | 结果分隔符：存进 `ctx.delim_str`，命令在结果前后各调一次 `ctx.print_delim()`，结果就被同一个串包裹，外部程序在夹杂日志的输出里取两个分隔符行之间的内容。标记本身从 `current_args` 剥离，命令的参数解析看不到它。多次出现取最后一个非空值；空值、末尾缺值视为未设置 |
| `--output-charset X` | 同上 | 把 stdout 和 stderr 的编码就地改成 X（编码不了的字符替换输出），在命令执行前生效，改了不恢复。不传则沿用运行环境默认。编码名不存在时抛 `LookupError`，命令不会执行，进程带 traceback 以退出码 1 结束 |
| `--version`、`-v` | 开关 | 打印一行"调用方包名 版本"后直接返回，优先于一切命令 |

```bash
python -m baibao --version
# 输出一行：baibao 0.0.11 —— 打印的是调用方包的版本，不是 pykunlun 的

python -m baibao agent_image screenshot.png --delim __IMG__ 2>/dev/null
# stdout 三行：__IMG__ / 图片路径 / __IMG__ —— 取两行分隔符之间就是结果

python -m baibao web_check https://example.com --output-charset gbk
# Windows GBK 控制台乱码时，把输出编码对齐到终端
```

`--version` 打印的包名从调用栈识别（`python -m baibao` 识别为 `baibao`），版本取安装元数据；
在源码树里直接跑、查不到元数据时，版本显示 `(版本未知)`，不报错。

## 命令上下文 CliContext

`execute(ctx)` 收到的 `ctx` 是框架替你建好的，字段和常用方法：

| 字段 / 方法 | 类型 | 说明 |
|-------------|------|------|
| `raw_args` | list[str] | 原始参数快照（`sys.argv[1:]`），全程不变 |
| `current_args` | list[str] | 工作参数：剥掉全局标记、消费掉命令名之后剩下的。命令自己的参数从这取 |
| `command_name` | str \| None | 命令名（小写）。`execute` 里读到的就是本次命令 |
| `delim_str` | str \| None | 结果分隔符；`None` 表示没设 |
| `output_charset` | str \| None | 输出编码；`None` 表示沿用环境默认 |
| `print_delim()` | 方法 | `delim_str` 非空时向 stdout 打印一行分隔符，为空时什么都不输出 |
| `get_storage()` | 方法 | 通用键值存储（`MutableMapping[str, Any]`），初始是空字典，命令与框架扩展往里挂状态 |
| `command_name_parse` 等三个回调 | 可替换 | 命令名、`--delim`、`--output-charset` 的解析都委托给挂在 `ctx` 上的回调，见[扩展机制](#扩展机制) |

命令之外取当前上下文用 `cli_context_holder`：`main_cli` 执行期间已把 `ctx` 挂上去，
深层辅助函数拿不到 `ctx` 参数时用它。按线程、asyncio Task 隔离，get/using 的机制见
[context](../context/README.md)。

```python
from pykunlun.cli import cli_context_holder

cli_context_holder.get()   # None —— main_cli 执行期间才是当前 CliContext，其余时候是 None
```

命令里看一眼参数的实际形态：

```python
import sys
from pykunlun.cli import Command, CommandManager, CliContext


class Show(Command):
    @property
    def name(self): return "show"

    @property
    def description(self): return "查看上下文"

    def execute(self, ctx: CliContext):
        print("current_args:", ctx.current_args)
        print("command_name:", ctx.command_name)
        print("raw_args:", ctx.raw_args)
        ctx.get_storage()["last"] = ctx.command_name   # 键值存储随便挂
        return True


manager = CommandManager()
manager.register(Show())
sys.argv = ["app", "--output-charset=utf-8", "--delim=@@", "show", "a", "b"]
manager.main_cli()
# 打印：
# current_args: ['a', 'b'] —— 全局标记（两种写法都认）和命令名都已剥掉
# command_name: show
# raw_args: ['--output-charset=utf-8', '--delim=@@', 'show', 'a', 'b']
```

## 扩展机制

### 换帮助命令

帮助是框架内置的第二个扩展点。默认格式：全部命令是一张两列清单（名称、描述），
单个命令是三行（命令、描述、用法）。两种改法：

改文本——继承 `HelpCommand`，重写 `full_help_text`（全部命令的清单）或
`single_help_text`（单个命令的详情），再用 `set_help_command` 装回去：

```python
from pykunlun.cli import CommandManager, HelpCommand


class ToolHelp(HelpCommand):
    def full_help_text(self, commands) -> str:
        # super() 拿默认格式，头部加一行工具简介
        return "mytool —— 我的命令行工具\n\n" + super().full_help_text(commands)


manager = CommandManager()
manager.set_help_command(ToolHelp(manager))   # None —— 直接覆盖旧的帮助命令
```

`set_help_command` 要求实例非空、`name` 有值，否则 `ValueError`。上层包 baibao 就是这么做的：
重写 `full_help_text`，头部加项目简介、尾部加常用示例，并让名称列按最长命令名对齐。

### 替换全局解析

命令名、`--delim`、`--output-charset` 的解析都是挂在 `ctx` 上的回调
（`command_name_parse`、`delim_str_parse`、`output_charset_parse`），默认实现取首个参数作
命令名、扫描对应的标记。要换标记名或关掉某项解析，在 `on_startup` 里替换或置 `None`：

```python
def on_startup(ctx):
    ctx.delim_str_parse = None   # 置 None 关掉 --delim 解析；换标记名就换成自己的函数
```

回调的形状都是 `Callable[[CliContext], None]`：收 `ctx`，把结果写回 `ctx` 的字段。

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| 参数值恰好是 `-v` 或 `--version`（如 `--delim -v`），命令没执行，打印了版本号 | 版本标记在构建上下文之前按整词逐个匹配 `sys.argv`，优先于一切 | 换等号写法 `--delim=-v`：整词是 `--delim=-v`，不等于 `-v`，不会误触 |
| 命令明明失败了，脚本拿到的退出码却是 0 | `execute` 的失败分支忘了 `return False`，隐式返回 `None` 按成功算 | 失败路径显式 `return False` |
| 用 argparse 解析参数，参数写错时退出码是 2 不是 1 | `parser.parse_args()` 解析失败自己 `sys.exit(2)`，不经框架的退出码约定 | 脚本侧把非 0 一律当失败；或不用 argparse、自己解析 `current_args` |
| `--output-charset not-a-charset` 让命令没跑就 traceback | 编码名不存在，改编码时抛 `LookupError`，框架不拦 | 用标准编码名（`utf-8`、`gbk` 等） |
| `on_startup` 里读 `ctx.command_name` 得到 `None` | 启动回调在命令名解析之前执行 | 需要命令名的逻辑放进 `execute` |
| Windows 控制台中文乱码 | 终端编码与程序输出编码不一致 | 加 `--output-charset` 对齐到终端编码（GBK 控制台用 `gbk`） |

| 组件 | 要求 | 说明 |
|------|------|------|
| Python | ≥ 3.10 | `str \| None` 联合类型等语法 |
| 第三方依赖 | 无 | 只用标准库 |
| 平台 | Windows / macOS / Linux | 输出编码的默认值随终端环境不同，跨平台脚本建议显式传 `--output-charset` |

## 完整示例

一个小工具 `wct`：`count` 命令统计文本文件的行数与词数，自定义帮助加工具简介，
生命周期回调打点，`--delim` 包裹结果。

```python
import sys
from pathlib import Path

from pykunlun.cli import Command, CommandManager, CliContext, HelpCommand

# 先准备一个示例文件（真实使用时是用户自己的文件）
Path("notes.txt").write_text("first line\nsecond one\nthird", encoding="utf-8")


class Count(Command):
    @property
    def name(self) -> str:
        return "count"

    @property
    def abbr(self) -> str | None:
        return "c"

    @property
    def description(self) -> str:
        return "统计文本文件的行数与词数"

    @property
    def usage(self) -> str:
        return "count <文件路径>"

    def execute(self, ctx: CliContext):
        if not ctx.current_args:
            print("缺少文件路径")
            return False                        # 失败显式返回 False → 退出码 1
        path = Path(ctx.current_args[0])
        if not path.exists():
            print(f"文件不存在: {path}")
            return False
        text = path.read_text(encoding="utf-8")
        ctx.print_delim()
        print(f"{len(text.splitlines())} 行 {len(text.split())} 词")
        ctx.print_delim()
        return True


class WctHelp(HelpCommand):
    def full_help_text(self, commands) -> str:
        return "wct —— 词数统计小工具\n\n" + super().full_help_text(commands)


manager = CommandManager()
manager.register(Count())
manager.set_help_command(WctHelp(manager))

sys.argv = ["wct", "count", "notes.txt", "--delim", "===CUT==="]   # 真实程序里由解释器带入
manager.main_cli(
    on_startup=lambda ctx: print(f"wct 启动，参数 {ctx.raw_args}"),
    on_shutdown=lambda ctx: print("wct 结束"),
)
# 打印五行：
# wct 启动，参数 ['count', 'notes.txt', '--delim', '===CUT===']
# ===CUT===
# 3 行 5 词
# ===CUT===
# wct 结束
```

应用侧通常再配一个 `python -m` 入口——包里的 `__main__.py`，两行：

```bash
# wct/__main__.py 的内容：
#   from wct.cli import manager
#   manager.main_cli()

python -m wct count notes.txt --delim ===CUT===   # 同上，走真实入口
python -m wct                                      # 不带命令，打印 wct 的命令清单
python -m wct help count                           # 单个命令的三行详情
```

## 待确认事项

- [待确认：`--output-charset` 与各平台终端默认编码的组合只在 Windows 上实测过（GBK 控制台转 gbk、乱码消除）；macOS、Linux 终端默认 UTF-8，行为按源码语义写出]
- [待确认：帮助提示的 `python -m 包名 help` 形式依赖调用方包提供 `__main__` 入口，在打包成 console_script（不走 `python -m`）的应用里是否还能识别出包名，未实测]
