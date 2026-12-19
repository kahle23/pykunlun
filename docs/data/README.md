# data — 内存缓存、内容脱敏与字节单位

> `pykunlun.data` 提供三块互不依赖的通用件：带 TTL 过期和 LRU 淘汰的纯内存缓存（`cache`），按内容自动识别的脱敏策略（`mask`），字节单位枚举 `ByteUnit`（`enums`）。只用标准库，无第三方依赖。

## 模块概述

| 名称 | 干什么 |
|------|--------|
| `cache` | 缓存抽象 `Cache[K, V]`、纯内存实现 `MemoryCache`、命名缓存注册表 `CacheManager` |
| `mask` | 脱敏策略抽象 `Masker[T]`、编排器 `MaskManager`、6 个内置脱敏器 |
| `enums` | `ByteUnit` 字节单位枚举（B 到 YB），给字节计数换算用 |

导入路径：`cache` 和 `mask` 的公开类在包顶层转发，用 `from pykunlun.data import MemoryCache, MaskManager`；`ByteUnit` 只在子包 `pykunlun.data.enums` 里，用 `from pykunlun.data.enums import ByteUnit`。

分工：

- 本篇写 `data` 包里这些类本身。便捷入口在 util 的两个门面模块：`pykunlun.util.cacheutil`（默认缓存实例、`@cached` 结果缓存装饰器）、`pykunlun.util.maskutil`（命令行、环境变量两类脱敏策略和统一脱敏入口），见 [util 篇](../util/README.md)。
- 两个管理器 `CacheManager`、`MaskManager` 都是普通类，自己实例化；整库自带模块级默认实例的只有这两个门面模块（`cache_manager`、`mask_manager`），见[总索引的通用约定](../README.md#通用约定)。
- 把字节数转成 `"1.5 MB"` 这类可读字符串的 `format_bytes` 在 `pykunlun.util.fmtutil`，单位用的就是本包的 `ByteUnit`，见 [util 篇](../util/README.md)。

## 快速上手

脱敏、缓存、字节单位各跑一步，复制即可：

```python
from pykunlun.data import MaskManager, MemoryCache
from pykunlun.data.enums import ByteUnit

manager = MaskManager()
manager.mask("13812345678")             # '138****5678' —— 自动认出手机号
manager.mask("hello, world")            # '***' —— 认不出的字符串整体屏蔽

cache = MemoryCache(name="demo", maxsize=1000, default_ttl=60)
cache.compute_if_absent("pi", lambda k: 3.14159)   # 没命中就算一次并回填，得 3.14159
cache.stats()                           # {'hits': 0, 'misses': 1, 'evictions': 0, 'expired': 0, 'size': 1}

ByteUnit.from_str("mb")                 # <ByteUnit.MB: 2> —— 单位标签换枚举
```

## 缓存

要给"算一遍要花时间"的数据（查询结果、读过的文件）加个内存缓存，用 `MemoryCache`：条目按 TTL 过期，超出容量按 LRU 淘汰，全程线程安全。多个缓存要按名字统一管理（跨模块取用、一键清空），再配上 `CacheManager`。

### 存取与过期

```python
from pykunlun.data import MemoryCache

cache = MemoryCache(name="session")
cache.put("uid", 42)           # 新键：没有旧值，返回 None
old = cache.put("uid", 43)     # 覆盖：返回被覆盖的旧值
old                            # 42
cache.get("uid")               # 43
cache.contains_key("uid")      # True
removed = cache.remove("uid")  # 删除：返回被删的值
removed                        # 43
cache.remove("uid")            # 已不存在：返回 None，不报错
cache.size()                   # 0
```

构造参数：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `name` | str \| None | 是 | - | 缓存名；`None`、空串或纯空白抛 `ValueError`，首尾空白会去掉 |
| `maxsize` | int \| None | 否 | `None` | 容量上限，超出按 LRU 淘汰，见下文；`None` 不设上限；`0` 或负数抛 `ValueError` |
| `default_ttl` | float \| None | 否 | `None` | 默认有效期（秒），`put` 不传 `ttl` 时用它；`None` 永久；负数抛 `ValueError` |

存取方法：

| 方法 | 返回 | 说明 |
|------|------|------|
| `get(key, default=None)` | 值或 `default` | 未命中或已过期返回 `default` |
| `put(key, value, ttl=None)` | 被覆盖的旧值或 `None` | 覆盖已有键不新增条目，不触发容量淘汰 |
| `remove(key)` | 被删的旧值或 `None` | 本来就不存在返回 `None`，不报错 |
| `contains_key(key)` | bool | 键存在且未过期才算 |
| `size()` | int | 存储条目数，可能略大于有效条目数（懒过期） |
| `clear()` | None | 清空全部条目 |

过期时间在 `put` 的 `ttl` 参数上设，一个参数三种意思：

```python
import time

from pykunlun.data import MemoryCache

cache = MemoryCache(name="ttl-demo", default_ttl=0.2)
cache.put("k1", "v")           # 不传 ttl：沿用 default_ttl，0.2 秒后过期
cache.put("k2", "v", ttl=0)    # ttl=0 强制永久：就算有默认 TTL 也不过期
cache.put("k3", "v", ttl=1)    # 正数：这一条按给的秒数过期
time.sleep(0.3)
cache.get("k1")                # None —— 已过期
cache.get("k2")                # 'v' —— ttl=0 不受默认 TTL 影响
cache.get("k3")                # 'v' —— 还没到期
```

过期是懒清理：没有后台扫描，`get`、`contains_key` 碰到过期条目时顺手删掉。所以 `size()` 里可能还留着没被碰到的过期条目，这个数只适合粗看体量。键需可哈希。

`None` 值有个坑：约定"未命中返回 `None`"，存进去的 `None` 和没存分不出来。要区分就给 `get` 传一个哨兵当 `default`：

```python
from pykunlun.data import MemoryCache

cache = MemoryCache(name="none-demo")
miss = object()                    # 哨兵：一个和任何值都不同的对象
cache.get("nope", miss) is miss    # True —— 没存过
cache.put("k", None)
cache.get("k", miss) is miss       # False —— 存过，值是 None
cache.get("k")                     # None —— 不带哨兵时两种情况看着一样
```

### compute-if-absent

"没有就算一遍、存进缓存"是最常见的用法，`compute_if_absent` 一步做完。loader 返回 `None` 也照常回填，同一个键下次不会重复执行：

```python
from pykunlun.data import MemoryCache

cache = MemoryCache(name="rates")
calls = []


def load_rate(key):
    calls.append(key)
    return 0.85


rate = cache.compute_if_absent("USD", load_rate)   # 未命中，执行 loader 并回填
rate                                               # 0.85
cache.compute_if_absent("USD", load_rate)          # 命中，loader 不再执行
calls                                              # ['USD']

cache.compute_if_absent("N", lambda k: None)   # loader 返回 None 也照常回填
calls                                          # ['USD'] —— 还是只执行过一次
```

loader 在锁外执行：里面可以放心再调本缓存的方法，不会死锁。代价是并发未命中时两个调用方可能各执行一遍 loader，loader 自己保证这样不出问题（幂等）即可。

### 容量与 LRU 淘汰

设了 `maxsize`，装满之后再放新键，淘汰**最久未访问**的那一条。`get` 命中和 `put` 写入都算"刚访问"；覆盖已有键不新增条目，不触发淘汰：

```python
from pykunlun.data import MemoryCache

cache = MemoryCache(name="lru-demo", maxsize=2)
cache.put("a", 1)
cache.put("b", 2)
cache.get("a")         # 1 —— a 变成最近访问过的
cache.put("c", 3)      # 满了，淘汰最久未访问的 b
cache.get("a")         # 1
cache.get("b")         # None —— 被淘汰了
cache.get("c")         # 3
```

缓存起没起作用，用 `stats()` 看：

```python
from pykunlun.data import MemoryCache

cache = MemoryCache(name="stat-demo")
cache.put("k", "v")
cache.get("k")
cache.get("nope")
cache.stats()   # {'hits': 1, 'misses': 1, 'evictions': 0, 'expired': 0, 'size': 1}
```

| 键 | 含义 |
|----|------|
| `hits` | `get` 命中次数 |
| `misses` | `get` 未命中次数（含碰到已过期条目的） |
| `evictions` | 因超容量被淘汰的条目数 |
| `expired` | 因过期被清理的条目数 |
| `size` | 当前存储条目数 |

计数用于观测，不承诺并发下分毫不差。

### 用 CacheManager 按名管理多个缓存

应用各处各建各的 `MemoryCache`，统一登记到 `CacheManager`：跨模块按名取用，测试和运维一键清空。

```python
from pykunlun.data import CacheManager, MemoryCache

manager = CacheManager()
manager.register_cache(MemoryCache(name="meta"))
manager.register_cache(MemoryCache(name="user", maxsize=100))
manager.has_cache("user")             # True
manager.get_cache(" meta ").name      # 'meta' —— 名字首尾空白自动去掉
manager.get_cache_names()             # ['meta', 'user'] —— 按名升序
manager.register_cache(MemoryCache(name="meta", maxsize=10))   # 同名覆盖，返回旧缓存
manager.clear_all()                   # 清空全部缓存的内容，注册关系保留
manager.get_cache("user").size()      # 0
manager.unregister_cache("user")      # 返回被移除的缓存
manager.unregister_cache("user")      # None —— 已不存在
```

| 调用 | 行为 |
|------|------|
| `register_cache` 传的不是 `Cache` 实例 | 现场 `TypeError` |
| 缓存名或 `name` 参数是空串、纯空白 | `ValueError` |
| `get_cache`、`unregister_cache` 没找到 | 返回 `None`，不报错 |

`MemoryCache` 的所有存取都在可重入锁内完成，多线程可以同时用一个实例；`CacheManager` 同样锁内读写。两个类都没有需要调用方释放的资源。

## 脱敏

日志、报文里带着手机号、身份证这类敏感值，出场前要替换掉。`MaskManager` 管一组脱敏策略：给一个值，按优先级逐个问"这个归你吗"，第一个认领的就地脱敏；谁都不认领就原样返回——识别不了就不乱改。明确知道字段类型时，也可以指定策略直接处理。

### 自动探测与按名脱敏

```python
from pykunlun.data import MaskManager

manager = MaskManager()
manager.mask("13812345678")            # '138****5678'
manager.mask("110101199001011234")     # '110101********1234' —— 18 位数字认成身份证
manager.mask("hello, world")           # '***' —— 认不出的字符串由 default 兜底
manager.mask(12345)                    # 12345 —— 非字符串原样返回
manager.mask_by_name("email", "user@example.com")   # 'u****@example.com'
manager.mask_by_name("nope", "x")      # KeyError
```

| 方法 | 返回 | 说明 |
|------|------|------|
| `mask(value)` | 脱敏后的值或原值 | 按优先级从大到小试探，首个认领的策略执行；都不认领原样返回 |
| `mask_by_name(name, value)` | 脱敏后的值 | 跳过识别直接用指定策略；名字没注册抛 `KeyError`，首尾空白自动去掉 |

### 六个内置脱敏器

每个新建的 `MaskManager` 都自带这 6 个策略，各自认领什么、保留哪几位、位数不对时怎么处理：

| 策略名 | 类 | 认领什么 | 脱敏成什么样 | 位数（形态）不对时 |
|--------|-----|----------|--------------|--------------------|
| `phone` | `PhoneMasker` | `1` 开头的 11 位数字 | 保前 3 位和后 4 位：`13812345678` → `138****5678` | 不认领 |
| `idcard` | `IdCardMasker` | 18 位身份证号：前 17 位数字 + 末位数字或 `X`、`x` | 保前 6 位（地区码）和后 4 位：`110101199001011234` → `110101********1234` | 不认领 |
| `bankcard` | `BankCardMasker` | 16~19 位纯数字 | 保前 4 位和后 4 位：`6222123456789012` → `6222********9012` | 不认领 |
| `email` | `EmailMasker` | `名字@域名.后缀`，域名要带点 | 保名字首字符，接 4 个占位符，再接 `@` 起的整个后半段：`user@example.com` → `u****@example.com` | 不认领 |
| `name` | `NameMasker` | 2~4 个汉字 | 保首字，其余逐字替换：`张三` → `张*`、`欧阳锋` → `欧**` | 不认领 |
| `default` | `UniversalMasker` | 一切字符串（兜底） | 整体替换为 `***`，不留任何原文字符 | 非字符串不认领 |

位数和形态的几个关键点：

- 18 位纯数字同时长得像身份证和银行卡，身份证优先级高（200 对 100）先认领，所以按身份证脱敏。
- "不认领"是指这个策略跳过，交给更低优先级的策略接着认；字符串一路落到 `default` 整体屏蔽。比如 15 位数字串，身份证（要 18 位）和银行卡（要 16~19 位）都不认领，最后得 `***`。
- `mask_by_name` 跳过识别，值形态不对时各策略自己接：手机号这类保首尾的策略，保留位数加起来不低于串长时原样返回，不追加占位符（`mask_by_name("phone", "abc")` 得 `"abc"`）；邮箱的值里没有 `@` 时降级为整体 `***`。

所有策略实例化时都可以传 `mask_placeholder` 定制占位字符（单个字符，默认 `'*'`）：整体屏蔽固定 3 个，中段屏蔽按被掩掉的字符数逐字符给。

### 管理策略注册表

```python
from pykunlun.data import EmailMasker, MaskManager

manager = MaskManager()
manager.get_masker_names()            # ['bankcard', 'default', 'email', 'idcard', 'name', 'phone']
manager.get_masker_names("e*")        # ['email'] —— 支持通配符 * 和 ?
manager.get_masker("email")           # 取策略实例，不执行脱敏；找不到返回 None
manager.register_masker(EmailMasker(mask_placeholder="#"))   # 同名覆盖，返回旧策略
manager.has_masker("phone")           # True
manager.unregister_masker("phone")    # 返回被移除的策略
manager.unregister_masker("default")  # 注销兜底
manager.mask("hello")                 # 'hello' —— 没人认领，原样返回
```

| 调用 | 行为 |
|------|------|
| `register_masker` 传的不是 `Masker` 实例 | 现场 `TypeError` |
| 策略名为空串、纯空白 | `ValueError` |
| `register_masker` 注册新名字 | 返回 `None`；覆盖同名返回旧策略 |
| `get_masker`、`unregister_masker` 没找到 | 返回 `None`，不报错 |

探测顺序：优先级大者先试探，同优先级按注册顺序；同名覆盖不改变顺序。注册表读写加锁，脱敏的探测和执行在锁外：策略的 `support`、`apply` 里可以放心再调管理器，不会死锁。

日常不想自己管实例，用 `pykunlun.util.maskutil` 的模块级默认管理器 `mask_manager`：它在 6 个内置策略之外还注册了命令行、环境变量两个工具型策略，顶层 `mask()` 一个入口全包，见 [util 篇](../util/README.md)。本篇的类就是它背后的构件。

## ByteUnit 字节单位

`ByteUnit` 是字节单位的 `IntEnum`（`B` 到 `YB` 九个成员），成员值是该单位相对 B 的 1024 次幂指数，直接参与换算；成员名就是显示标签。

```python
from pykunlun.data.enums import ByteUnit

ByteUnit.MB.value                    # 2 —— 1 MB = 1024 ** 2 B
ByteUnit.MB.name                     # 'MB'
ByteUnit.KB == 1                     # True —— IntEnum，和整数直接比较
4096 / (1024 ** ByteUnit.KB.value)   # 4.0
ByteUnit.from_str("kb")              # <ByteUnit.KB: 1> —— 大小写不敏感，首尾空白先去掉
ByteUnit["MB"]                       # <ByteUnit.MB: 2> —— 下标写法大小写敏感
ByteUnit.from_str("TiB")             # ValueError
ByteUnit["mb"]                       # KeyError
```

构造失败的报错原文：

```text
ValueError: 不支持的单位: 'TiB'，支持: ['B', 'KB', 'MB', 'GB', 'TB', 'PB', 'EB', 'ZB', 'YB']
```

要把字节数直接转成 `'1.5 KB'` 这样的字符串，用 `pykunlun.util.fmtutil` 的 `format_bytes(size, unit)`，单位就吃 `ByteUnit` 或它的标签字符串，参数说明见 [util 篇](../util/README.md)。

## 扩展机制

### 自己实现一个缓存

想接远程缓存（Redis、磁盘）复用同一套用法，继承 `Cache`，实现 6 个抽象方法：`get`、`put`、`remove`、`contains_key`、`size`、`clear`。基类已备好 `compute_if_absent`、`stats`（默认空 dict，按能力覆写）、`name` 标识和统一的空名校验。抽象只管存取语义：TTL 怎么过期、容量怎么淘汰、值要不要序列化，都由实现自己的构造参数决定。带第三方依赖的实现由上层包 baibao 提供，实现同一个 `Cache` 接口即可被 `CacheManager` 统一管理。

```python
from pykunlun.data import Cache


class CountingCache(Cache):
    """演示实现：只计数，不真存。"""

    def __init__(self, name):
        super().__init__(name)     # 空名在这一步抛 ValueError
        self.writes = 0

    def get(self, key, default=None):
        return default

    def put(self, key, value, ttl=None):
        self.writes += 1
        return None

    def remove(self, key):
        return None

    def contains_key(self, key):
        return False

    def size(self):
        return 0

    def clear(self):
        return None


cache = CountingCache("demo")
cache.name                                      # 'demo'
value = cache.compute_if_absent("k", lambda key: "v")   # 未命中走 loader，回填经 put
value                                           # 'v'
cache.writes                                    # 1
```

### 自己写一个脱敏器

内置策略认不了的数据形态（工单号、内部编号），写一个 `Masker` 子类，实现两个方法：`support` 判断认不认领，`apply` 执行脱敏。值类型自选：`Masker[str]` 处理字符串值，`Masker[list[str]]` 这类处理复杂对象。

```python
from pykunlun.data import MaskManager, Masker


class OrderNoMasker(Masker[str]):
    """工单号：保前 4 位，其余逐字掩掉。"""

    def support(self, value):
        return isinstance(value, str) and value.startswith("WO-")

    def apply(self, value):
        return value[:4] + self.mask_placeholder * (len(value) - 4)


manager = MaskManager()
manager.register_masker(OrderNoMasker(name="order_no", priority=150))
manager.mask("WO-20240001")           # 'WO-2*******'
```

规则要点：

- `name`、`priority`、`mask_placeholder` 都是实例属性，构造时指定：同一策略类可以换不同名字、优先级、占位符注册多份。`name` 空白抛 `ValueError`；`priority` 不传默认 100。
- `support` 先判类型再认内容：自动探测时它可能收到别的类型的值，要自己排除（上面的 `isinstance` 就是干这个的）。
- 保首尾、掩中段这种常见脱敏，基类备了两个帮手方法复用占位符：`_mask_all(value)` 整段替换为 3 个占位符；`_mask_part(value, keep_first, keep_last)` 保首尾、中段按字符数填占位符，首尾区间重叠时原样返回。内置策略全靠它们实现。
- 策略名冲突时后注册的覆盖旧的。管理器的名字校验规则要改（比如统一转大写），覆写管理器的 `_resolve_name` 方法。

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| 存了 `None` 再取，和"没存过"分不清 | 缓存约定未命中返回 `None` | `get(key, sentinel)` 传哨兵对象再比对；或约定不缓存 `None` |
| `size()` 比有效条目多 | 懒过期：没人碰的过期条目不清理，也没有后台扫描 | 只拿 `get`、`contains_key` 的结果判断有效性 |
| 18 位数字串被脱成身份证样式 | 身份证优先级 200 高于银行卡 100，18 位纯数字两者都匹配 | 确知是卡号就用 `mask_by_name("bankcard", ...)` |
| 认不出的字符串都被换成 `***` | `default` 兜底策略吃掉所有字符串 | 不想要兜底就注销：`unregister_masker("default")`；或绕开管理器直接用策略实例 |
| 并发下 `compute_if_absent` 的 loader 执行了多次 | loader 在锁外跑，允许并发未命中各执行一次 | loader 自己保证幂等；昂贵资源在 loader 内去重 |

| 组件 | 要求 | 说明 |
|------|------|------|
| 语言 | Python ≥ 3.10 | 纯标准库，零第三方依赖 |
| 平台 | 无差异 | 纯内存结构，不碰文件系统与网络 |

## 完整示例

导出任务：用户资料查一次缓存 60 秒，写日志前逐字段脱敏，导出完把文件大小换算成可读字符串：

```python
from pykunlun.data import CacheManager, MaskManager, MemoryCache
from pykunlun.data.enums import ByteUnit

masks = MaskManager()
caches = CacheManager()
result_cache = MemoryCache(name="export:results", maxsize=100, default_ttl=60)
caches.register_cache(result_cache)


def load_profile(uid):
    # 实际项目里这里查数据库；演示返回一组待脱敏字段
    return {"phone": "13812345678", "idcard": "110101199001011234", "email": "user@example.com"}


def get_profile(uid):
    return result_cache.compute_if_absent(uid, load_profile)


profile = get_profile("u-1")
masked = {key: masks.mask(value) for key, value in profile.items()}
masked                                # {'phone': '138****5678', 'idcard': '110101********1234', 'email': 'u****@example.com'}
again = get_profile("u-1")            # 第二次调用：命中缓存，拿到同一个对象，不再执行 load_profile
caches.get_cache("export:results").stats()   # {'hits': 1, 'misses': 1, 'evictions': 0, 'expired': 0, 'size': 1}
caches.clear_all()                    # 测试收尾一键清空

file_size = 5 * 1024 ** 2 + 300 * 1024
round(file_size / (1024 ** ByteUnit.MB.value), 1)                     # 5.3 —— 即 5.3 MB
f"{file_size / (1024 ** ByteUnit.MB.value):.1f} {ByteUnit.MB.name}"   # '5.3 MB'
```

## 待确认事项

- [待确认：cache 与 enums 两个子模块没有对应的单元测试（mask 有 tests/data、tests/util 两处测试覆盖），上文缓存与字节单位的行为按当前源码逐条实跑核对，升级版本时留意]
