# cacheutil — 函数结果缓存装饰器与默认缓存实例

> `pykunlun.util.cacheutil` 是缓存的便捷门面：`@cached` 装饰器给函数结果加缓存，
> 模块级默认实例 `cache_manager`、`default_cache` 开箱即用。缓存类本身（容量、过期、
> 淘汰的细节）在 [data 篇](../data/README.md#缓存)，本篇写门面和装饰器。

## 模块概述

| 名称 | 干什么 |
|------|--------|
| `cached(ttl=None, ...)` | 函数结果缓存装饰器：同样的参数再调用直接返回缓存值 |
| `default_cache` | 模块级默认缓存实例（`MemoryCache`，名 `'default'`） |
| `cache_manager` | 模块级默认管理器（`CacheManager` 实例），`default_cache` 已注册在它名下 |
| `register_cache()` / `get_cache()` / `unregister_cache()` / `get_cache_names()` / `clear_all()` | 转发到 `cache_manager` 的注册表函数 |

分工：

- 缓存抽象 `Cache[K, V]`、纯内存实现 `MemoryCache`（TTL 过期、LRU 淘汰、命中统计）、
  命名注册表 `CacheManager` 定义在 `pykunlun.data.cache`，存取方法、过期规则、淘汰规则、
  统计键的含义见 [data 篇的缓存](../data/README.md#缓存)；本篇不复述。
- 想接 Redis、磁盘这类远程缓存：实现 `Cache` 接口就能被 `CacheManager` 统一管理，也用
  `cached(cache=...)` 挂进装饰器，见 [data 篇的扩展机制](../data/README.md#扩展机制)；
  带第三方依赖的实现由上层包 baibao 提供。

导入：`from pykunlun.util import cacheutil`。装饰器在包顶层也有转发，
`from pykunlun.util import cached` 同样可用。

## 快速上手

```python
from pykunlun.util import cached

calls = []


@cached(ttl=60)
def get_rate(code):
    calls.append(code)
    return 0.85


get_rate("USD")    # 首次调用：执行函数，结果缓存 60 秒
get_rate("USD")    # 同样的参数：直接返回缓存值，函数不再执行
calls              # ['USD']
```

## 用 @cached 缓存函数结果

被装饰函数每次调用：按参数算 key → 查缓存 → 命中直接返回；未命中执行原函数、
结果回填缓存。缓存返回的是同一个对象，参数为空、结果为 `None` 各有说法，见下文。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `ttl` | float \| None | 否 | `None` | 每条缓存值的有效期秒数；`None` 或 `0` 永久，正数为该秒数 |
| `cache` | Cache \| None | 否 | `None` | 存取用的缓存实例；`None` 时为该函数新建一个独立的 `MemoryCache`，见下文 |
| `cacheable` | Callable[[Any], bool] \| None | 否 | `None` | 结果是否值得缓存；`None` 全部缓存（含 `None`）。`lambda v: v is not None` 实现"`None` 不缓存" |
| `key_builder` | Callable[..., Any] \| None | 否 | `None` | 自定义 key 函数，入参同原函数；`None` 用默认构造 |

返回装饰后的原函数（签名不变），函数对象上多一个 `cache` 属性，指向实际使用的缓存实例，
可以查统计、手动清空。关键字参数的顺序不影响 key：`f(1, b=2)` 与 `f(b=2, a=1)` 算同一条
缓存（默认 key 是位置参数加排序后的关键字参数）。命中判断与回填没有整体加锁：并发未命中
时可能各执行一次原函数，以后写入缓存的为准；传入的 `cache` 实例自身的存取是线程安全的。

### 默认缓存从哪来

不传 `cache` 时，每个被装饰函数各得一个独立的 `MemoryCache`：缓存名是
`'@cached:模块名.函数名'`，默认有效期取装饰时的 `ttl`。各函数互不影响；
这些私有缓存**不注册**进 `cache_manager`，所以 `clear_all()` 清不到，要清走 `函数.cache`：

```python
from pykunlun.util import cached


@cached(ttl=60)
def get_config(key):
    return "v-" + key


get_config.cache.name.startswith("@cached:")    # True —— 自动新建的缓存
get_config.cache.stats()["size"]                # 0 —— 还没被调用过
get_config("a")
get_config.cache.stats()["size"]                # 1
get_config.cache.clear()                        # 手动清空
get_config.cache.stats()["size"]                # 0
```

`ttl` 的过期语义（`0` 强制永久、懒清理要等下一次调用才检查）与 `MemoryCache` 一致，
规则见 [data 篇的存取与过期](../data/README.md#存取与过期)。

### None 值的缓存

装饰器内部用哨兵区分"未命中"和"缓存了 None"，所以原函数返回 `None` 也照常缓存，
下次不再执行。想改成"`None` 不缓存、下次重试"，传 `cacheable`：

```python
from pykunlun.util import cached

calls = []


@cached()
def find_user(uid):
    calls.append(uid)
    return None


find_user("u1")
find_user("u1")
calls    # ['u1'] —— None 也被缓存，第二次没有执行

calls2 = []


@cached(cacheable=lambda v: v is not None)
def find_user2(uid):
    calls2.append(uid)
    return None


find_user2("u1")
find_user2("u1")
calls2   # ['u1', 'u1'] —— None 不缓存，每次都执行
```

### 换成自己的缓存实例

传 `cache=` 指定存取用的实例：容量、默认 TTL 用你自己的配置，多个函数也能共用一份
注册进 `cache_manager` 的缓存：

```python
from pykunlun.data import MemoryCache
from pykunlun.util import cached

mine = MemoryCache(name="lookup", maxsize=100, default_ttl=30)


@cached(cache=mine)
def lookup(key):
    return "v-" + key


lookup("a")
lookup("a")
mine.size()             # 1 —— 存进了自己的缓存
mine.stats()["hits"]    # 1 —— 第二次调用命中
```

共用实例时注意：key 只由参数构成，两个函数的相同参数会互相命中，见
[已知坑与版本兼容](#已知坑与版本兼容)。`Cache` 抽象的其他实现（Redis、磁盘）同样适用，
见 [data 篇的扩展机制](../data/README.md#扩展机制)。

### 自定义 key

参数含列表、字典这类不可哈希的对象时，默认 key 构造不了，当场抛 `TypeError`：

```python
from pykunlun.util import cached


@cached()
def total(items):
    return sum(items)


total([1, 2])    # TypeError —— 列表不可哈希
```

给一个能哈希的 `key_builder`（入参同原函数，返回可哈希的 key）：

```python
from pykunlun.util import cached

calls = []


@cached(key_builder=lambda items: tuple(sorted(items)))
def total(items):
    calls.append(items)
    return sum(items)


total([3, 1, 2])
total([1, 2, 3])    # 排序后同一个 key：命中
calls               # [[3, 1, 2]]
```

## 管理缓存注册表

注册表函数转发到模块级默认管理器 `cache_manager`；`default_cache` 是模块级默认缓存实例
（`MemoryCache`，名 `'default'`），模块加载时就注册在它名下。注册表读写加锁，多线程可用。

```python
from pykunlun.data import MemoryCache
from pykunlun.util import cacheutil

cacheutil.default_cache.put("token", "abc123", ttl=60)
cacheutil.default_cache.get("token")              # 'abc123'
cacheutil.get_cache("default") is cacheutil.default_cache    # True

c = MemoryCache(name="session", maxsize=10)
cacheutil.register_cache(c)                       # None —— 'session' 是新名字
cacheutil.get_cache_names()                       # ['default', 'session'] —— 按名升序
cacheutil.get_cache(" session ") is c             # True —— 名字首尾空白自动去掉
cacheutil.unregister_cache("session") is c        # True —— 返回被移除的实例
cacheutil.unregister_cache("session")             # None —— 已不存在
cacheutil.clear_all()                             # 清空所有已注册缓存的内容
cacheutil.default_cache.get("token")              # None —— 默认实例也被清了
```

| 函数 | 返回 | 说明 |
|------|------|------|
| `register_cache(cache)` | 被覆盖的旧缓存或 `None` | 按缓存的 `name` 存放，覆盖同名 |
| `get_cache(name)` | 缓存实例或 `None` | 名字首尾空白自动去掉 |
| `unregister_cache(name)` | 被移除的缓存或 `None` | 本来就不存在返回 `None` |
| `get_cache_names()` | list[str] | 按名升序 |
| `clear_all()` | `None` | 清空全部已注册缓存的内容，注册关系保留 |

顶层函数固定转发到模块级 `cache_manager`，不支持在调用时指定别的实例。要完全隔离，
自己 `CacheManager()`，用管理器自己的方法：

```python
from pykunlun.data import CacheManager, MemoryCache

manager = CacheManager()
manager.register_cache(MemoryCache(name="user", maxsize=100))
manager.get_cache_names()    # ['user'] —— 与 cacheutil.cache_manager 互不影响
```

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| `f([1, 2])` 抛 `TypeError: unhashable type: 'list'` | 默认 key 要求参数可哈希 | 传 `key_builder` 给个可哈希的 key |
| 两个函数共用 `cache=` 同一实例，`f2(7)` 返回了 `f1` 的结果 | key 只由参数构成，不含函数身份，同参数互相命中 | 各用各的缓存（不传 `cache=`）；或 `key_builder` 里把函数身份编进 key |
| `cacheutil.clear_all()` 清不掉 `@cached` 的缓存 | 不传 `cache=` 时各函数的缓存是私有的，没注册进 `cache_manager` | `函数.cache.clear()`；或给函数传共享的 `cache=` 并注册 |
| 缓存的对象被调用方改了，下次拿到的也变了 | 缓存存的是对象引用，命中返回同一个对象 | 返回可变对象时自己复制，或缓存前转成不可变形态 |
| 返回 `None` 的函数看起来"没缓存" | `None` 默认照常缓存（哨兵区分未命中） | `cacheable=lambda v: v is not None` |
| `cached(ttl=60)` 过了 60 秒还返回旧值 | 过期是懒清理，下一次调用才检查 | 预期行为；强时效数据把 `ttl` 调小或不缓存 |
| `@cached` 装饰实例方法后调用抛 `TypeError` | `self` 是位置参数，默认 key 含它；普通 dataclass 实例不可哈希，构造 key 当场报错 | 想跨实例共享就在 `key_builder` 里去掉 `self`；按实例隔离是预期行为 |

| 组件 | 要求 | 说明 |
|------|------|------|
| Python | ≥ 3.10 | |
| 依赖 | 无第三方依赖 | 依赖本库 `data.cache` |
| 平台 | 无差异 | 纯内存操作 |
| 线程 | 可并发 | `MemoryCache` 存取在锁内；`cached` 的未命中执行在锁外，并发未命中可能各执行一次原函数 |

## 完整示例

给一个读配置的服务函数加缓存：容量、TTL 用自己的命名缓存，登记进默认管理器方便测试清空，
缺配置返回 `None` 时不缓存：

```python
from pykunlun.data import MemoryCache
from pykunlun.util import cacheutil, cached

# 应用启动时建缓存并登记：跨模块可按名取用，测试收尾一键清空
cfg_cache = MemoryCache(name="app:config", maxsize=500, default_ttl=60)
cacheutil.register_cache(cfg_cache)


@cached(cache=cfg_cache, cacheable=lambda v: v is not None)
def get_setting(key):
    # 实际项目里这里读数据库或文件；演示返回编造值，缺配置返回 None
    return {"site.name": "demo"}.get(key)


get_setting("site.name")       # 'demo' —— 首次执行并缓存 60 秒
get_setting("site.name")       # 命中，不再执行
get_setting("site.missing")    # None —— cacheable 不缓存，下次重试
cfg_cache.stats()              # {'hits': 1, 'misses': 2, 'evictions': 0, 'expired': 0, 'size': 1}

cacheutil.clear_all()          # 测试收尾：连同 default_cache 一起清空
cfg_cache.stats()["size"]      # 0
```

## 待确认事项

- [待确认：cacheutil 没有单元测试（tests/ 下没有 test_cacheutil），上文行为按源码并在 Windows 上实跑核对；容量、过期、淘汰的细节同 data 篇的待确认事项]
