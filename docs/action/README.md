# action — 按名字注册、查找、执行动作

> `pykunlun.action` 提供一张按名字存取可调用对象的表：把动作（任意可调用对象）注册进
> `ActionManager`，业务代码只认动作名，实现可替换、可包装增强。只用标准库，零第三方依赖。

## 模块概述

| 名称 | 干什么 |
|------|--------|
| `ActionManager` | 动作管理器：注册、覆盖、注销、查询、清空、按名执行。普通类，可多实例，各实例的动作表互不串扰 |

和别的包的分工：

- 要给"实现类 + 配置"做统一注册、凭配置创建实例，用 [registry](../registry/README.md)
  的管理器骨架；本包不分类型、不带配置，只有一张名字到可调用对象的表。
- 命令行命令的定义与分发在 [cli](../cli/README.md)：那边带参数解析、全局标记和退出码约定，
  是面向命令行的另一套框架。

## 快速上手

```python
from pykunlun.action import ActionManager

manager = ActionManager()
manager.register("greet", lambda name: f"你好，{name}")
manager.has_action("greet")              # True
manager.execute("greet", "张三")         # '你好，张三'
manager.get_names("gre*")                # ['greet']
```

三步：注册、（按需）查询、执行。动作的入参和返回值由调用方自行约定，管理器只负责存取和转发。

## 注册、注销与清空

### 注册与覆盖

先注册后执行；同名重复注册是覆盖，不报错：

```python
from pykunlun.action import ActionManager

manager = ActionManager()


def ping() -> str:
    return "pong"


def pong2() -> str:
    return "pong-2"


manager.register("ip.query", ping)                     # None —— 首次注册，没有旧动作
manager.has_action("  ip.query  ")                     # True —— 名称前后空格会被去除
old = manager.register("ip.query", pong2)              # 覆盖注册，返回被顶掉的旧动作
old is ping                                            # True
manager.unregister("ip.query") is pong2                # True —— 注销返回被移除的动作
manager.unregister("ip.query")                         # None —— 已不存在，幂等
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `name` | str | 是 | - | 动作名；前后空格去除后入库，`None` 或纯空白抛 `ValueError` |
| `action_obj` | Callable | 是 | - | 任意可调用对象；不可调用抛 `TypeError` |

返回值：`register` 返回被覆盖的旧动作，没有则 `None`；`unregister` 返回被移除的动作，
不存在则 `None`，不抛异常。名称非法抛的 `ValueError` 对 `register`、`unregister`、
`get_action`、`has_action`、`execute` 一视同仁。

### 清空

`clear` 按通配符批量清，无模式时清空全部，返回实际清除的数量：

```python
from pykunlun.action import ActionManager

manager = ActionManager()
for name in ("ip.query1", "ip.query2", "dns.resolve"):
    manager.register(name, lambda: None)

manager.clear("ip.*")                    # 2 —— 按模式清空
manager.get_names()                      # ['dns.resolve']
manager.clear()                          # 1 —— 无模式清空全部
manager.get_names()                      # []
```

## 查询动作

```python
from pykunlun.action import ActionManager

manager = ActionManager()
for name in ("ip.query2", "ip.query1", "dns.resolve"):
    manager.register(name, lambda: None)

manager.get_names()                      # ['dns.resolve', 'ip.query1', 'ip.query2'] —— 升序
manager.get_names("ip.*")                # ['ip.query1', 'ip.query2']
manager.get_names("ip.?uery1")           # ['ip.query1'] —— ? 匹配单个字符
manager.get_names("gre*")                # [] —— 没有匹配返回空列表
```

| 方法 | 返回 | 动作不存在时 |
|------|------|--------------|
| `get_action(name)` | 动作本身 | `None`（不抛异常） |
| `has_action(name)` | `bool` | `False` |
| `get_names(name_pattern=None)` | `list[str]`，按名称升序 | 空列表 |

通配符按标准库 `fnmatch` 的规则：`*` 任意长度、`?` 单个字符，`[abc]`、`[!abc]` 字符集。
大小写敏感性随平台不同（Windows 不区分，Linux/macOS 区分），见坑表。

## 执行动作

参数原样透传给动作本体，返回动作的返回值：

```python
from pykunlun.action import ActionManager

manager = ActionManager()
manager.register("math.add", lambda a, b, *, offset=0: a + b + offset)

manager.execute("math.add", 1, 2)               # 3
manager.execute("math.add", 1, 2, offset=10)    # 13
manager.execute("not.exist")                    # KeyError —— 报错文本只有带引号的名字
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `name` | str | 是 | - | 动作名；前后空格去除后查找，非法名称抛 `ValueError` |
| `*args`, `**kwargs` | Any | 否 | - | 透传给动作本体的参数 |

线程安全：所有公开方法内部用一把 `threading.Lock` 保护动作表，可多线程并发调用。
`execute` 只在锁内查找动作，动作本体在锁外调用——动作执行期间不占锁，别的线程照常注册
和执行；动作回调里再访问同一个管理器（嵌套执行、查名字）也不会死锁。动作自身是否线程
安全由动作作者负责。

## 运行时替换与包装增强

覆盖注册返回被顶掉的旧动作，接住它就能包装增强：调用方照旧按名执行，被包的实现一行不改。

```python
from pykunlun.action import ActionManager

manager = ActionManager()


def fetch(sku: str) -> str:
    return f"原始数据 {sku}"


manager.register("stock.fetch", fetch)


def fetch_with_cache(sku: str) -> str:
    return f"缓存[{previous(sku)}]"          # previous 由下面 register 的返回值接住


previous = manager.register("stock.fetch", fetch_with_cache)

manager.execute("stock.fetch", "A1")             # '缓存[原始数据 A1]'
```

新实现通过 `register` 的返回值转调旧实现，形成"新套旧"的链条；不覆盖只取当前实现，
用 `get_action`。

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| Windows 上 `get_names("IP.*")` 能查到 `ip.query1`，Linux 上查不到 | 通配符匹配走标准库 `fnmatch`，Windows 折叠大小写，Linux/macOS 区分 | 模式按注册名原样写；要跨平台一致，统一用小写注册和查询 |
| 两个模块注册了同一个动作名，先注册的悄悄没了 | 覆盖注册不报错，直接顶掉 | 动作名按"模块.动作"分前缀；排查时 `get_names()` 列全表 |
| `execute("not.exist")` 的报错只有一行 `'not.exist'` | `KeyError` 的参数就是动作名，没有额外说明 | 看到裸名字的报错先想到动作没注册，拿不准先 `has_action` |

| 组件 | 要求 | 说明 |
|------|------|------|
| 语言 | Python ≥ 3.10 | 只用标准库（`threading`、`fnmatch`），零第三方依赖 |
| 平台 | 三平台可用 | 通配符的大小写行为随平台不同，见坑表 |

## 完整示例

一个导出工具的钩子表：各模块注册自己的渲染步骤，调度方按前缀列出并执行；样式升级用
覆盖注册包一层，下线的步骤注销掉，收尾按前缀清空：

```python
from pykunlun.action import ActionManager

hooks = ActionManager()

# 各模块注册自己的步骤，名字按"模块.步骤"分前缀
hooks.register("export.header", lambda title: f"=== {title} ===")
hooks.register("export.footer", lambda title: f"— {title} 完 —")

# 调度方只认名字，不 import 任何具体实现
hooks.get_names("export.*")                      # ['export.footer', 'export.header'] —— 升序
hooks.execute("export.header", "月度报表")       # '=== 月度报表 ==='
hooks.execute("export.footer", "月度报表")       # '— 月度报表 完 —'


def fancy_header(title: str) -> str:
    return f"★★ {old_header(title)} ★★"         # old_header 由下面 register 的返回值接住


old_header = hooks.register("export.header", fancy_header)
hooks.execute("export.header", "月度报表")       # '★★ === 月度报表 === ★★'

hooks.unregister("export.footer")                # 返回被移除的 footer 动作
hooks.unregister("export.footer")                # None —— 再注销就没了
hooks.get_names()                                # ['export.header']
hooks.clear("export.*")                          # 1
hooks.get_names()                                # []
```

## 待确认事项

- [待确认：通配符的大小写行为只在 Windows 实测（不区分）；Linux/macOS 按标准库 fnmatch
  的平台语义应为区分大小写，未实测]
