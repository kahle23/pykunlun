# context — 跨切面状态挂载与线程/协程隔离的"当前值"容器

> `pykunlun.context` 提供上下文的两个原语：抽象基类 `Context`（约定一个通用键值存储）
> 和泛型容器 `ContextHolder`（"当前值"槽位，按线程与 asyncio 任务隔离）。只用标准库，
> 零第三方依赖。

## 模块概述

| 名称 | 干什么 |
|------|--------|
| `Context` | 上下文抽象基类：只约定一个 `get_storage()`，返回 `MutableMapping[str, Any]`，供跨切面状态挂载；具体键由上层约定 |
| `ContextHolder` | 泛型"当前值"容器：封装一个 `ContextVar`，get / set / reset / using，按线程和 asyncio 任务各自隔离 |

和别的包的分工：

- 具体的上下文形态由上层提供：`pykunlun.cli.CliContext` 继承 `Context`，
  `cli_context_holder` 是框架持有的 `ContextHolder` 实例。两者的用法见 cli 篇的
  [命令上下文 CliContext](../cli/README.md#命令上下文-clicontext)。
- 本包不持有"当前上下文"全局态：要几个槽位，上层自己实例化几个 `ContextHolder`。
- 和模块级全局变量比：全局变量全进程一份，多线程互相覆盖；`ContextHolder` 每线程、
  每任务各一份。

## 快速上手

```python
from pykunlun.context import ContextHolder

holder = ContextHolder[str]("current_user", default="anonymous")

holder.get()                         # 'anonymous' —— 未 set，返回默认值

with holder.using("zhang"):
    current = holder.get()
current                              # 'zhang'
holder.get()                         # 'anonymous' —— 出了 with 自动还原
```

## 扩展机制

本包的扩展点是 `Context`：只有一个抽象方法 `get_storage()`。子类实现它，把要跨模块取用的
状态放进返回的映射里，键名由上层约定（如结果分隔符、输出编码这类跨切面状态）：

```python
from collections.abc import MutableMapping
from typing import Any

from pykunlun.context import Context


class MyContext(Context):
    def __init__(self) -> None:
        self.data: dict[str, Any] = {}

    def get_storage(self) -> MutableMapping[str, Any]:
        return self.data


ctx = MyContext()
ctx.get_storage()["sep"] = "\n"
ctx.get_storage()                    # {'sep': '\n'}
```

返回一个可变映射（`MutableMapping`）即可，内置 `dict` 就满足。基类不可直接实例化：

```python
from pykunlun.context import Context

Context()                            # TypeError —— 缺 get_storage 实现
```

## 用 ContextHolder 承载"当前值"

构造时给一个名字和默认值；名字只用于调试回溯，两个实例用同一个名字也互不串扰，
隔离按实例算：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `name` | str | 是 | - | 内部 `ContextVar` 的名字，调试/回溯用；不参与隔离 |
| `default` | T \| None | 否 | `None` | 未 set（或已 reset）时 `get()` 的返回值 |

| 方法 / 属性 | 说明 |
|-------------|------|
| `get()` | 当前值；未 set 返回 `default` |
| `set(value)` | 设为当前值，返回 Token，需原样交给 `reset` |
| `reset(token)` | 恢复到对应 `set` 之前的状态；Token 只能用一次 |
| `using(value)` | 上下文管理器：with 块内生效，退出（含异常）自动还原，yield 传入值本身 |
| `name` | 属性，构造时给的 `name` |

`ContextHolder[str](...)` 的下标只是给类型检查器看的，不写也能用。

### set / reset 手动管理

```python
from pykunlun.context import ContextHolder

holder = ContextHolder[str]("current_user", default="anonymous")

holder.get()                         # 'anonymous'
token = holder.set("zhang")
holder.get()                         # 'zhang'
holder.reset(token)
holder.get()                         # 'anonymous' —— 回到 set 之前，恢复默认值

t1 = holder.set("a")
t2 = holder.set("b")
holder.reset(t2)
holder.get()                         # 'a' —— 每个 Token 记各自的现场
holder.reset(t1)
holder.get()                         # 'anonymous'
```

### using 自动还原

多数场景用 `using`，不用碰 Token，异常时也能还原：

```python
from pykunlun.context import ContextHolder

holder = ContextHolder[str]("current_user")

with holder.using("zhang") as current:
    held = holder.get()
current                              # 'zhang' —— yield 的就是传入值
held                                 # 'zhang'
holder.get()                         # None —— 出了 with 自动还原
```

with 块内抛异常同样还原：

```python
from pykunlun.context import ContextHolder

holder = ContextHolder[str]("current_user")

try:
    with holder.using("zhang"):
        raise RuntimeError("业务出错")
except RuntimeError:
    pass
holder.get()                         # None
```

### 嵌套

逐层 using 逐层还原：

```python
from pykunlun.context import ContextHolder

holder = ContextHolder[str]("current_user")

with holder.using("outer"):
    with holder.using("inner"):
        inner_value = holder.get()
    outer_value = holder.get()
holder.get()                         # None
inner_value                          # 'inner'
outer_value                          # 'outer'
```

## 线程与 asyncio 任务的隔离行为

- 线程：每线程一份当前值。主线程 set 过的值，新线程看不到（拿到默认值）；线程里 set
  的值也只在本线程内可见。
- asyncio 任务：任务在创建那一刻拿到当前上下文的快照，此后任务内外的改动互不影响。
  要让任务看到某个值，先 set 再 `create_task`。

```python
import threading

from pykunlun.context import ContextHolder

holder = ContextHolder[str]("worker", default="none")
holder.set("main")

seen = {}


def worker():
    seen["start"] = holder.get()         # 新线程从默认值开始
    holder.set("thread")
    seen["after"] = holder.get()


t = threading.Thread(target=worker)
t.start()
t.join()

seen["start"]                            # 'none'
seen["after"]                            # 'thread'
holder.get()                             # 'main' —— 线程里的 set 不影响主线程
```

```python
import asyncio

from pykunlun.context import ContextHolder

holder = ContextHolder[str]("job", default="idle")


async def job(tag: str) -> tuple[str, str]:
    before = holder.get()                # 任务创建那一刻的快照
    holder.set(tag)
    await asyncio.sleep(0.01)
    return before, holder.get()


async def main() -> list[tuple[str, str]]:
    holder.set("parent")
    tasks = [asyncio.create_task(job(f"job-{i}")) for i in (0, 1)]
    holder.set("parent-later")           # 创建之后再改，任务里看不到
    return await asyncio.gather(*tasks)


results = asyncio.run(main())
results                                  # [('parent', 'job-0'), ('parent', 'job-1')]
holder.get()                             # 'idle' —— asyncio.run 里的 set 不漏到外面
```

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| set 之后忘了还原，后面的代码都读到了这个值 | `set` 不自动还原 | 优先用 `using`；必须手动时用 try/finally 包住 `set` / `reset` |
| `reset` 报 `RuntimeError: ... has already been used once` | Token 只能用一次，重复 reset 报错 | Token 原样、一次性传回 `reset`；不想碰 Token 就用 `using` |
| `reset` 报 `ValueError: ... was created by a different ContextVar` | 把 A 槽位的 Token 传给了 B 槽位 | Token 只传回产生它的那个实例 |
| 任务里读到的值和创建之后外层 set 的不一致 | 任务在创建时拷贝上下文快照 | 先 set 再 `create_task`；或任务内自己 set |

| 组件 | 要求 | 说明 |
|------|------|------|
| 语言 | Python ≥ 3.10 | `contextvars` 为标准库，零第三方依赖 |
| 平台 | 无差异 | 纯内存结构，不碰文件系统与网络 |

## 完整示例

异步批处理：`ContextHolder` 记"当前任务"，深层函数拿不到参数时从槽位取；每个 worker
一份 `Context`，把各自的计数器挂进键值存储：

```python
import asyncio
from collections.abc import MutableMapping
from typing import Any

from pykunlun.context import Context, ContextHolder

job_holder = ContextHolder[str]("current_job", default="无任务")


class JobContext(Context):
    def __init__(self, job: str) -> None:
        self.data: dict[str, Any] = {"job": job, "done": 0}

    def get_storage(self) -> MutableMapping[str, Any]:
        return self.data


async def worker(tag: str) -> str:
    ctx = JobContext(tag)
    with job_holder.using(tag):
        await asyncio.sleep(0.01)            # 模拟耗时
        ctx.get_storage()["done"] += 1
        return f"{job_holder.get()} 处理 {ctx.get_storage()['done']} 项"


async def main() -> list[str]:
    tasks = [asyncio.create_task(worker(f"job-{i}")) for i in (0, 1)]
    return await asyncio.gather(*tasks)


results = asyncio.run(main())
results                                    # ['job-0 处理 1 项', 'job-1 处理 1 项']
job_holder.get()                           # '无任务' —— 任务退出自动还原
```

## 待确认事项

- [待确认：线程与 asyncio 任务的隔离行为只在 Windows 实测；contextvars 是标准库语义、
  代码无平台分支，Linux/macOS 未跑过本篇示例]
