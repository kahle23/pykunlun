# registry — 按名存取的注册表和管理器基类

> `pykunlun.registry` 提供"双层注册表"通用件：一张线程安全的存取表 `Registry`，一个领域管理器基类 `RegistryManager`。要给一组"实现类 + 配置"做统一的注册、按名取用，就用它派生一个自己的管理器。零第三方依赖。

## 模块概述

| 名称 | 干什么 |
|------|--------|
| `Registry` | 注册表原子：线程安全的 `str -> T` 存取表，只管存取和校验，不懂领域 |
| `RegistryManager` | 管理器基类：类注册表（类型 → 实现类）加实例注册表（实例名 → 实例），注册、获取、注销、列举、按配置创建实例、配置加载器回退都已备好 |
| `ConfigLoader` | 配置加载器的类型：`(manager, name) -> None`，实例按名没找到时被调用 |

三个名字都从包顶层导入：`from pykunlun.registry import ConfigLoader, Registry, RegistryManager`。

分工：`pykunlun.oss`、`pykunlun.db.rdb`、`pykunlun.ai.ocr` 的管理器各自管领域对象（存对象、查数据库、识别图片），本包提供管理器的注册表骨架。库内现成的派生例子是 `pykunlun.oss.OssManager`；`RdbManager`、`OcrManager` 目前是写法相似的独立实现，没有继承这个基类。安装和通用约定见[总索引](../README.md)。

## 快速上手

本包不带具体领域，最小流程是：定义一个小领域，派生管理器，注册，取用。把下面的 `Store` 换成你的领域，照抄即可：

```python
from dataclasses import dataclass

from pykunlun.registry import RegistryManager


@dataclass
class StoreCfg:
    kind: str = "ram"          # 类型键


class Store:
    kind = ""                  # 类型键，实现类必须覆写

    def __init__(self, cfg: StoreCfg) -> None:
        self.cfg = cfg


class RamStore(Store):
    kind = "ram"


class StoreManager(RegistryManager[Store, StoreCfg]):
    TYPE_ATTR = "kind"                                    # 类型键在实现类与配置上的属性名
    ITEM_BASE = Store                                     # 只接受 Store 的子类注册
    CFG_CLS = StoreCfg                                    # 凭它区分传来的是配置还是实例
    REGISTER_CLASS_METHOD_NAME = "register_store_class"   # 报错里指路用
    REGISTER_INSTANCE_METHOD_NAME = "register_store"      # 报错里指路用


manager = StoreManager()
manager.register_class(RamStore)                # 注册实现类，键取类自身的 kind
manager.register_instance("main", StoreCfg())   # 传配置注册实例，自动 RamStore(cfg)
manager.get_instance("main").cfg.kind           # 'ram'
manager.get_registered_names()                  # ['main']
```

## 只要一张按名存取的表

不需要"类 + 实例"双层，只想按名字存取对象，直接用 `Registry`：

```python
from pykunlun.registry import Registry

reg: Registry[str] = Registry()      # 默认把键小写折叠入库
reg.register("Local", "本地目录")
reg.get("local")                     # '本地目录' —— 任意大小写等价
reg.get("LOCAL")                     # '本地目录'
reg.keys()                           # ['local']
removed = reg.unregister("LOCAL")
removed                              # True —— 真删了
reg.unregister("LOCAL")              # False —— 已不存在，幂等
```

- `fold_case=False` 保留键的原样大小写，大小写不同的键互不混淆。
- 键必须是 `str`，不是就抛 `TypeError`；值不允许 `None`，传了抛 `ValueError`——`get` 用返回 `None` 表示没找到。
- `keys()` 按注册顺序返回折叠后的键。`lock=` 参数可注入外部锁，让几张表共用一把。

## 扩展机制

oss 等包的"扩展机制"只写自己领域要实现什么，共通的注册表用法和派生方法都链接到本节。

### 通过管理器注册、获取、移除

两条键规则先记住：

- 实现类按**类型**注册：键取类自身的 `TYPE_ATTR` 属性（oss 是 `oss_type`，数据库是 `db_type`），入库前小写折叠，查找大小写不敏感；
- 实例按**实例名**注册：名字保留原样大小写，`"ReportFiles"` 和 `"reportfiles"` 是两个名字；名字省略或为空串时用默认名 `"default"`（类常量 `DEFAULT_INSTANCE_NAME`，子类可改）。

本节用的是基座通用方法名。各领域管理器保留自己的叫法——比如 `pykunlun.oss` 的 `register_client` 对应这里的 `register_instance`——名字和形参差异见各自篇。

完整走一遍：

```python
from dataclasses import dataclass

from pykunlun.registry import RegistryManager


@dataclass
class StoreCfg:
    kind: str = "ram"


class Store:
    def __init__(self, cfg: StoreCfg) -> None:
        self.cfg = cfg


class RamStore(Store):
    kind = "ram"


class DiskStore(Store):
    kind = "disk"


class StoreManager(RegistryManager[Store, StoreCfg]):
    TYPE_ATTR = "kind"
    ITEM_BASE = Store
    CFG_CLS = StoreCfg
    REGISTER_CLASS_METHOD_NAME = "register_store_class"
    REGISTER_INSTANCE_METHOD_NAME = "register_store"


manager = StoreManager()

# 注册实现类（一次性）：键取类自身的 kind，小写折叠
manager.register_class(RamStore)
manager.register_class(DiskStore)
manager.get_registered_types()             # ['ram', 'disk']
manager.get_class("RAM") is RamStore       # True —— 类型键大小写不敏感

# 注册实例：传配置则按 cfg.kind 工厂化创建，传现成实例则直接注册
manager.register_instance("main", StoreCfg(kind="ram"))
manager.register_instance("backup", StoreCfg(kind="disk"))
manager.register_instance("tmp", RamStore(StoreCfg()))
manager.get_registered_names()             # ['main', 'backup', 'tmp']

# name 传空串或 None 都落到默认名 "default"
manager.register_instance("", StoreCfg(kind="ram"))
manager.get_instance().cfg.kind            # 'ram'
manager.get_instance("main").cfg.kind      # 'ram'
manager.get_instance("backup").cfg.kind    # 'disk'

# 同名重复注册默认覆盖；注销返回是否真的删了
manager.register_instance("main", StoreCfg(kind="disk"))
manager.get_instance("main").cfg.kind      # 'disk'
removed = manager.unregister_instance("tmp")
removed                                    # True
manager.unregister_instance("tmp")         # False —— 已不存在，幂等
removed = manager.unregister_class("disk") # 注销类型不影响已创建的实例
removed                                    # True
manager.get_registered_types()             # ['ram']
```

注册实现类 `register_class(item_cls, *, replace=True)`：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `item_cls` | type[T] | 是 | - | 实现类（类对象，不是实例），必须是 `ITEM_BASE` 的子类；类型键取类自身的 `TYPE_ATTR` 属性 |
| `replace` | bool | 否 | `True` | 类型键已注册时是否覆盖；`False` 且已注册时抛 `ValueError`，旧类保留 |

注册实例 `register_instance(name, item, *, replace=True)`：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `name` | str | 是 | - | 实例名；空串按默认名 `"default"` 处理 |
| `item` | 实例或配置 | 是 | - | 二选一：现成实例直接注册；配置对象按 `cfg.TYPE_ATTR` 从类注册表取出实现类并创建 |
| `replace` | bool | 否 | `True` | 同名已注册时是否覆盖；`False` 且已注册时抛 `ValueError`，旧实例保留 |

获取与列举：

| 方法 | 返回 | 说明 |
|------|------|------|
| `get_instance(name=None)` | 实例 | `None` 或空串取默认名实例；配置了加载器时，没找到先加载再重试一次，见下文配置加载器 |
| `get_class(type_key)` | 实现类 | 类型键大小写不敏感 |
| `get_registered_types()` | list[str] | 已注册的类型键，折叠后的小写形态，按注册顺序 |
| `get_registered_names()` | list[str] | 已注册的实例名，保留注册时的原名，按注册顺序 |
| `get_config_loader()` | 加载器或 None | 构造时传入的配置加载器 |

移除：`unregister_class(type_key)` 和 `unregister_instance(name=None)` 都返回 `bool`，删了返回 `True`，本来就不存在返回 `False`（幂等，不报错）。注销只把引用从表里移除，不调用实例的任何清理方法；实例占着连接之类的资源要释放的，先取出来自己关，见各包篇。

没找到时报错长这样（方法名按派生类声明的词汇常量插值；表为空时显示 `（无）`）：

```text
ValueError: 未找到实例 'nope'，已注册的实例: main, backup；请先通过 register_instance() 注册
ValueError: kind 不能为空
```

边界行为一览：

| 调用 | 行为 |
|------|------|
| `item` 不是实例也不是配置（传 `None`、参数传反都是这种） | 注册现场抛 `TypeError`，报错里能看到落错位置的值，如 `收到: None` |
| 注册的不是 `ITEM_BASE` 的子类 | `TypeError`，报错写明只接受谁的子类 |
| 实现类自身没有类型属性，或是空串 | `ValueError`，报错写明 `X.TYPE_ATTR` 必须是非空字符串 |
| 传了配置但 `cfg.TYPE_ATTR` 为空 | `ValueError`，提示必须显式提供类型键 |
| 对应类型还没注册就传配置 | `ValueError`，报错列出已注册类型并指路注册方法 |
| 取没注册的实例名且没配加载器 | `ValueError`，报错列出已注册实例名并指路注册方法 |
| 取、注、销实例时名字传 `None` 或空串 | 都按默认名 `"default"` 处理 |
| 取、注、销实例时名字是其他非字符串值 | 快速失败抛 `TypeError` |
| `get_class` 的类型键不是字符串或为空 | `ValueError`，与空串同一条报错 |
| `unregister_class` 的类型键不是字符串或为空 | 返回 `False`，不报错 |

线程安全：两张表共用一把可重入锁，所有读写都在锁内完成，多线程可以同时用一个管理器。管理器本身没有需要释放的资源。

### 派生自己的领域管理器

照快速上手的形式写一个子类，要做的只有三件事：声明五个词汇常量、（如需）用别名保持既有方法名、（如需）覆盖钩子。领域专属的便捷方法（带 `name` 参数转发给实例的那种）基座不管，自己写。

**要声明的词汇常量**（缺失或为空串，`class` 语句执行时就抛 `TypeError`，不用等到运行；缺几个报错列几个）：

| 常量 | 说明 |
|------|------|
| `TYPE_ATTR` | 类型键在实现类与配置类上的属性名，如 `oss_type`、`db_type`、`kind` |
| `ITEM_BASE` | 注册的实现类必须是它的子类 |
| `CFG_CLS` | 配置类；注册实例时凭 `isinstance(item, CFG_CLS)` 区分传来的是配置还是实例 |
| `REGISTER_CLASS_METHOD_NAME` | 注册实现类的领域方法名，未注册报错里用它指路 |
| `REGISTER_INSTANCE_METHOD_NAME` | 注册实例的领域方法名，未注册报错里用它指路 |

```python
from pykunlun.registry import RegistryManager


class IncompleteManager(RegistryManager[object, object]):
    TYPE_ATTR = "kind"    # 只声明了一个，缺四个 —— 定义即抛 TypeError
```

继承处的 `RegistryManager[ItemBase, CfgCls]` 不是实例化，是给基类贴上具体类型标签，让类型检查器按具体类型校验继承来的方法，照抄这个形式即可。中间还要垫抽象层的，抽象层同样要把五个常量声明全。

**用别名保持既有方法名**：在类体里从带类型参数的基类取方法赋给类属性，调用时操作的是自己这张表。写法见文末完整示例，库内的完整例子是 `pykunlun.oss.OssManager`。两条约定：

- 取方法时基类要带类型参数（`RegistryManager[Exporter, ExportCfg]`），类型检查器才能给出完整签名；
- 注册动词一律位置传参：基座形参名是通用名（`item_cls`、`item`），和领域里的旧形参名不同，关键字传参会在换名时出问题。

**可覆盖的钩子只有一个：`_wrap_item`**。它是工厂化创建和实例注册共用的后处理，默认原样返回。要让所有进入注册表的实例统一加工（比如套一层只读代理），就覆盖它，两条注册路都会经过。

**配置加载器 `ConfigLoader`**：构造时经 `config_loader=` 传入，签名 `(manager, name) -> None`。

- 什么时候被调用：`get_instance` 按名没找到时调一次 `loader(manager, name)`，然后重试查找一次，还没有才抛 `ValueError`；找得到就不调。
- 在管理器的锁**外**调用：loader 里可以放心再调管理器的注册方法，不会死锁；加载耗时也不阻塞其他读写。
- 会不会被重复调用：会，而且可能并发地重复。三种情形：同一名字并发没命中，各自触发一次；这次没注册成功，下次取还会再调；注销后再取会再调——想借"注销后重取"换新配置，靠的就是这条。
- 因此 loader 必须自己保证幂等和线程安全；要避免重复创建昂贵资源（连接池这类），在 loader 里自己做并发去重。基座不缓存 loader 的结果。
- 不需要回退就不传，没找到直接报错。

```python
from dataclasses import dataclass

from pykunlun.registry import RegistryManager


@dataclass
class StoreCfg:
    kind: str = "ram"


class Store:
    def __init__(self, cfg: StoreCfg) -> None:
        self.cfg = cfg


class RamStore(Store):
    kind = "ram"


class StoreManager(RegistryManager[Store, StoreCfg]):
    TYPE_ATTR = "kind"
    ITEM_BASE = Store
    CFG_CLS = StoreCfg
    REGISTER_CLASS_METHOD_NAME = "register_store_class"
    REGISTER_INSTANCE_METHOD_NAME = "register_store"


loaded: list[str] = []


def load_store(manager: StoreManager, name: str) -> None:
    loaded.append(name)
    manager.register_instance(name, StoreCfg(kind="ram"))


manager = StoreManager(config_loader=load_store)
manager.register_class(RamStore)
manager.get_instance("lazy").cfg.kind   # 'ram' —— 没找到，加载器补建后再查一次
loaded                                  # ['lazy']
manager.get_instance("lazy")            # 已注册，不再触发加载器
loaded                                  # ['lazy']
```

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| 取实例报 `未找到实例 'xxx'`，注册时明明用的是大写名 | 实例名区分大小写，查找不做折叠 | 用注册时的原名；拿不准先 `get_registered_names()` 核对 |
| 派生类刚写完 `class` 就 `TypeError: 缺少注册表词汇常量声明` | 五个常量没声明全，或写成了空串 | 按上面的常量表补齐，报错里列了缺哪些 |
| 覆盖了 `__init__`，配置加载器不生效 | 覆盖时没把 `config_loader` 转给基类 | 接收 `config_loader` 参数并传给 `super().__init__()`，见完整示例 |
| `register_instance` 报 `TypeError`，报错里是配置对象 | 参数传反，配置落到了名字的位置 | 顺序是先名字后实例或配置 |
| 配置加载器被调了多次 | 锁外调用、允许重复是设计：失败重试、注销后重载、并发未命中都会再调 | loader 自己保证幂等与线程安全，昂贵资源在 loader 内去重 |

| 组件 | 要求 | 说明 |
|------|------|------|
| 语言 | Python ≥ 3.10 | 纯标准库，零第三方依赖 |
| 平台 | 无差异 | 纯内存结构，不涉及文件系统与网络 |

## 完整示例

一个报表导出领域：CSV 和内存两种实现，管理器保留领域方法名（别名写法），在钩子里统计进表的实例个数，再配上懒加载：

```python
from dataclasses import dataclass

from pykunlun.registry import ConfigLoader, RegistryManager


@dataclass
class ExportCfg:
    kind: str = "csv"          # csv / memory


class Exporter:
    kind = ""                  # 类型键，实现类必须覆写

    def __init__(self, cfg: ExportCfg) -> None:
        self.cfg = cfg

    def render(self) -> str:
        return "exported"


class CsvExporter(Exporter):
    kind = "csv"


class MemoryExporter(Exporter):
    kind = "memory"


class ExportManager(RegistryManager[Exporter, ExportCfg]):
    TYPE_ATTR = "kind"
    ITEM_BASE = Exporter
    CFG_CLS = ExportCfg
    REGISTER_CLASS_METHOD_NAME = "register_exporter_class"
    REGISTER_INSTANCE_METHOD_NAME = "register_exporter"

    # 领域方法名以别名保持，取方法的基类带类型参数
    register_exporter_class = RegistryManager[Exporter, ExportCfg].register_class
    register_exporter = RegistryManager[Exporter, ExportCfg].register_instance
    get_exporter = RegistryManager[Exporter, ExportCfg].get_instance

    def __init__(self, config_loader: ConfigLoader | None = None) -> None:
        super().__init__(config_loader)     # 覆盖 __init__ 时记得转发 config_loader
        self.created = 0

    def _wrap_item(self, item: Exporter) -> Exporter:
        self.created += 1                   # 每个进注册表的实例都经过这里
        return item


manager = ExportManager(config_loader=lambda m, name: m.register_exporter(name, ExportCfg()))
manager.register_exporter_class(CsvExporter)
manager.register_exporter_class(MemoryExporter)
manager.register_exporter("daily", ExportCfg(kind="csv"))        # 传配置，工厂化创建
manager.register_exporter("adhoc", MemoryExporter(ExportCfg()))  # 传实例，直接注册
manager.get_exporter("nightly").cfg.kind    # 'csv' —— nightly 没注册，加载器按默认配置补建
manager.created                             # 3 —— 工厂化、预构造、懒加载各一次
manager.get_exporter("daily").render()      # 'exported'
```
