# db.rdb — 关系型数据库的统一驱动与备份，内置零依赖的 SQLite 实现

> `pykunlun.db.rdb` 把"换数据库不改调用代码"拆成两个抽象：`RdbClient` 定一套 query/execute 的驱动接口，
> `RdbBackupService` 定一套 dump/restore 的备份接口；`RdbCfg` 装连接配置，`RdbManager` 把两条线都管起来。
> 本库自带只依赖标准库的 SQLite 实现（`SqliteClient`、`SqliteBackupService`），开箱即用；
> MySQL、PostgreSQL 的驱动与备份实现由上层包 baibao 提供。

## 模块概述

| 名称 | 干什么 |
|------|--------|
| `RdbCfg` | 连接配置，纯数据容器：各数据库的公共连接参数，另带只读开关和实例别名 |
| `RdbClient` | 驱动抽象基类：query/execute/get_connection 等通用执行逻辑在基类，连哪个库、怎么连是子类钩子 |
| `RdbReadOnlyClient` | 只读代理：包裹任意客户端，在客户端层拦截写操作 |
| `RdbManager` | 管理器：按数据库类型注册实现类，按实例名管理客户端实例，按数据库类型管理备份服务，操作可按名转发 |
| `RdbBackupService` | 备份/恢复抽象基类：执行、压缩、超时等通用逻辑在基类，备份命令是子类钩子 |
| `RdbBackupResult` | 备份/恢复结果：是否成功、输出文件、大小、耗时、失败原因 |
| `RdbDumpOptions` | 备份设置：备份哪些表、压缩格式、超时等 |
| `RdbDumpProgress` | 进度快照：备份过程中传给进度回调的已转储字节数、文件大小、已用时间 |
| `SqliteClient` | 内置 SQLite 驱动，只用标准库 sqlite3 |
| `SqliteBackupService` | 内置 SQLite 备份，用 sqlite3 导出 SQL 文本，不需要装命令行工具 |

十个名字都从包顶层导入：`from pykunlun.db import RdbCfg, RdbManager, ...`；写 `from pykunlun.db.rdb import ...` 等价。

`RdbManager` 管两条线，取用方式不同，这是本包最重要的分工：

- **客户端实例按实例名走**。一个实例绑定一份配置（连哪个库、什么账号），注册后用实例名或别名执行 query/execute。典型场景是按环境隔离：同一个 SQLite 实现类，开发库、生产库各注册一个实例，各配各的连接。
- **备份服务按数据库类型走**。dump/restore 是一次性操作，不依赖已建立的连接，配置直接作参数传入，管理器按 `cfg.db_type` 找到对应的备份服务执行。

依赖与分工：零必需依赖，SQLite 的驱动和备份都只用标准库。配置文件加载用的是 [util](../../util/README.md) 的 loadutil，通用约定见[总索引](../../README.md)。MySQL、PostgreSQL 的驱动与备份实现、模块级默认管理器实例在上层包 baibao，它们继承本包的抽象基类；占位符写法与本包不同，见坑表。

## 快速上手

```python
import os
import tempfile

from pykunlun.db import RdbCfg, RdbManager, SqliteClient

db_path = os.path.join(tempfile.mkdtemp(), "app.db")   # SQLite 用文件路径当数据库
manager = RdbManager()
manager.register_client_class(SqliteClient)            # 注册实现类，键取类自身的 db_type
manager.register("main", RdbCfg(db_type="sqlite", database=db_path))

manager.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)", name="main")
manager.execute("INSERT INTO users (name) VALUES (?)", ("张三",), name="main")   # 1 —— 受影响行数
manager.query("SELECT * FROM users", name="main")      # [{'id': 1, 'name': '张三'}]
```

三步：`RdbCfg` 给一个文件路径，注册成实例，然后 query/execute。`?` 是 SQLite 的参数占位符。备份和恢复再加两行，见"备份与恢复"一节。没有现成 SQLite 文件也没关系：普通连接指向不存在的路径会新建空库。

## 执行 SQL：query 与 execute

读写分开：`query` 只做查询（SELECT、SHOW、WITH、EXPLAIN 等读操作），`execute` 只做写（INSERT、UPDATE、DELETE 和建表、删表这类 DDL）。两个方法每次执行都新开一个连接、用完就关，调用方不需要管连接，见"连接与事务"。

管理器把客户端的同名方法按实例名转发了一遍，末尾多一个 `name` 参数选实例：

| 方法 | 签名 | 返回 |
|------|------|------|
| `query` | `(sql, params=None, converters=None, name=None)` | `list[dict]`，一行一个字典，键为列名 |
| `execute` | `(sql, params=None, name=None)` | `int`，受影响行数 |
| `get_connection` | `(name=None)` | 数据库连接，生命周期归调用方 |

客户端 `RdbClient` 上还有 `close()`（内置 SQLite 实现是空操作，连接池实现用它释放资源）。

### 参数化查询与占位符

`params` 传一个元组，按位置填进 SQL 里的占位符，值由驱动转义，防 SQL 注入。占位符写法跟驱动走：SQLite 是 `?`；MySQL、PostgreSQL 是 `%s`（baibao 的实现）。SQL 里没有占位符时 `params` 省略。

```python
import os
import tempfile

from pykunlun.db import RdbCfg, RdbManager, SqliteClient

work = tempfile.mkdtemp()
manager = RdbManager()
manager.register_client_class(SqliteClient)
manager.register("main", RdbCfg(db_type="sqlite", database=os.path.join(work, "q.db")))

manager.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT, age INTEGER)", name="main")
manager.execute("INSERT INTO users (name, age) VALUES (?, ?)", ("张三", 30), name="main")   # 1
manager.execute("INSERT INTO users (name, age) VALUES (?, ?)", ("李四", 25), name="main")   # 1
manager.query("SELECT * FROM users WHERE age > ?", (26,), name="main")   # [{'id': 1, 'name': '张三', 'age': 30}]
manager.query("SELECT count(*) AS n FROM users", name="main")            # [{'n': 2}]
```

### 返回值、行数与异常

`query` 返回字典列表，没有查到就是空列表；列名取自游标描述，取不到列名时退化成 `field_0`、`field_1` 这样的位置名。`execute` 返回受影响的行数；DDL 没有行数概念，SQLite 对建表这类语句返回 `-1`，别拿它判断 DDL 成败——出错会抛异常。

执行失败时连接、游标在 `finally` 里关闭，`execute` 还会回滚当前事务，然后原样抛出驱动的异常（SQLite 是 `sqlite3.OperationalError`、`sqlite3.IntegrityError` 这些），同时打一条 error 日志。

```python
import os
import tempfile

from pykunlun.db import RdbCfg, RdbManager, SqliteClient

work = tempfile.mkdtemp()
manager = RdbManager()
manager.register_client_class(SqliteClient)
manager.register("main", RdbCfg(db_type="sqlite", database=os.path.join(work, "t.db")))

manager.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)", name="main")   # -1 —— DDL 没有行数
manager.execute("INSERT INTO t (id, v) VALUES (1, 'a')", name="main")             # 1
try:
    manager.execute("INSERT INTO t (id, v) VALUES (1, 'b')", name="main")         # 主键冲突，自动回滚
except Exception:
    pass
manager.query("SELECT count(*) AS n FROM t", name="main")   # [{'n': 1}] —— 失败那句没留下半截数据
```

### converters：结果值转换

`query` 多收一个 `converters`，是 `{原始类型: 转换函数}` 映射，查询结果里的值按精确类型匹配转换，匹配不到父类的按继承关系回退再找一次；`None` 值不参与转换。金额、时间这类驱动返回的特殊类型想换成 Python 常用类型时用它。

```python
import os
import tempfile

from pykunlun.db import RdbCfg, RdbManager, SqliteClient

work = tempfile.mkdtemp()
manager = RdbManager()
manager.register_client_class(SqliteClient)
manager.register("main", RdbCfg(db_type="sqlite", database=os.path.join(work, "c.db")))

manager.execute("CREATE TABLE orders (item TEXT, amount REAL)", name="main")
manager.execute("INSERT INTO orders VALUES (?, ?)", ("打印机", 1299.0), name="main")
manager.query("SELECT item, amount FROM orders", name="main")               # [{'item': '打印机', 'amount': 1299.0}]
manager.query("SELECT item, amount FROM orders", name="main",
              converters={float: int})                                      # [{'item': '打印机', 'amount': 1299}] —— REAL 列转成整数
```

## 连接与事务

### 连接归谁管

query/execute 是"每次一条连接"：执行前打开、`finally` 里关闭，并发调用互不干扰，调用方不需要释放任何资源。要自己掌控连接（多语句一个事务、或想复用连接），用 `get_connection(name)` 拿裸连接，用完自己关：

```python
import os
import tempfile

from pykunlun.db import RdbCfg, RdbManager, SqliteClient

work = tempfile.mkdtemp()
manager = RdbManager()
manager.register_client_class(SqliteClient)
manager.register("main", RdbCfg(db_type="sqlite", database=os.path.join(work, "tx.db")))
manager.execute("CREATE TABLE accounts (name TEXT, balance REAL)", name="main")

conn = manager.get_connection(name="main")
try:
    conn.execute("INSERT INTO accounts VALUES (?, ?)", ("甲", 100))
    conn.execute("UPDATE accounts SET balance = balance - 30 WHERE name = ?", ("甲",))
    conn.commit()              # 两条语句一起提交
except Exception:
    conn.rollback()            # 任一条失败，整体回滚
    raise
finally:
    conn.close()               # 裸连接的生命周期归调用方
```

只读实例上拿裸连接会绕过写拦截（只打一条 warning 日志不阻止），见"只读实例"。

### 内存库 :memory:

`database` 写 `":memory:"` 就是内存库，不落盘。因为 query/execute 每次开关新连接，而每个内存库连接互不相通，前后两条语句见不到彼此的数据：

```python
import os
import tempfile

from pykunlun.db import RdbCfg, RdbManager, SqliteClient

manager = RdbManager()
manager.register_client_class(SqliteClient)
manager.register("mem", RdbCfg(db_type="sqlite", database=":memory:"))
manager.execute("CREATE TABLE s (v INTEGER)", name="mem")
try:
    manager.query("SELECT * FROM s", name="mem")     # sqlite3.OperationalError —— 连接已换，内存库是空的
except Exception:
    pass
manager.get_client("mem").cfg.database               # ':memory:'
```

内存库要跨语句共享数据，就把多条语句放进同一个连接（上面的 `get_connection` 写法），或者干脆用文件库。

## 配置：RdbCfg

`RdbCfg` 是纯数据容器，自己不做校验；必填性和默认值由实现类在构造客户端时校验并补全。下表"必填"列是对内置 SQLite 实现说的——它只读 `database` 一个字段；网络型数据库按基类默认校验，见下文。

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `database` | str \| None | 是 | `None` | 数据库文件路径（SQLite），或库名（MySQL、PostgreSQL）；SQLite 另认 `":memory:"` 内存库 |
| `db_type` | str \| None | 视注册方式 | `None` | 数据库类型标识（`sqlite`、`mysql`、`postgresql`…）。直接构造实现类时省缺由实现类推导并写回；经管理器传配置注册实例时必须显式写，见坑表 |
| `host` | str \| None | 网络库必填 | `None` | 服务器地址；SQLite 不读 |
| `port` | int \| None | 网络库必填 | `None` | 端口，1-65535；标准端口由各实现补（MySQL 3306、PostgreSQL 5432） |
| `username` | str \| None | 网络库必填 | `None` | 用户名；SQLite 不读 |
| `password` | str \| None | 网络库必填 | `None` | 密码；SQLite 不读 |
| `charset` | str \| None | 否 | `None` | 字符集；省略时由实现类按库补默认（MySQL `utf8mb4`、PostgreSQL `utf8`） |
| `validation_query` | str \| None | 否 | `None` | 连接探活 SQL，网络库缺省补 `SELECT 1`；SQLite 不需要 |
| `read_only` | bool | 否 | `False` | 只读打开，用法见"只读实例" |
| `aliases` | list[str] | 否 | `[]` | 实例别名，只用于按名字找实例，不会传给数据库驱动 |
| `dump_options` | dict \| None | 否 | `None` | 备份设置，写成 RdbDumpOptions 各字段名到取值的字典；只在备份时用，不参与连接，见"备份与恢复"一节 |

校验在构造客户端那一刻完成，构造出来的实例配置一定完整；配置也可以从 JSON 文件加载：

```python
import json
import os
import tempfile

from pykunlun.db import RdbCfg, SqliteClient
from pykunlun.util import loadutil

cfg = RdbCfg(database=os.path.join(tempfile.mkdtemp(), "app.db"), aliases=["主库"])
client = SqliteClient(cfg)
cfg.db_type           # 'sqlite' —— 省缺时由实现类推导并写回
cfg.aliases           # ['主库']
cfg.read_only         # False

work = tempfile.mkdtemp()
path = os.path.join(work, "db.config")
with open(path, "w", encoding="utf-8") as f:
    json.dump({"db_type": "sqlite", "database": os.path.join(work, "app.db"),
               "aliases": ["主库"]}, f, ensure_ascii=False)
loaded = loadutil.load_dataclass_from_json_file(path, RdbCfg)
loaded.aliases        # ['主库']
```

字段缺失和类型写错的报错原文（网络库的必填项按基类默认校验）：

```text
ValueError: 数据库配置 字段 'database' 不能为空
ValueError: 数据库配置缺少必填字段: port
ValueError: 端口号必须在 1-65535 范围内，当前值: 70000
ValueError: 数据库类型不匹配：配置 db_type='mysql'，实现类 SqliteClient 仅支持 'sqlite'
```

构造完成后 `client.cfg` 不可替换（赋值抛 `AttributeError`），绑定配置已通过校验，要换配置就重新构造一个实例；实现类的 `db_type` 类常量同样禁止运行时赋值。

## 用 RdbManager 管理实例

### 注册与注销

管理器维护两张表：**类注册表**（数据库类型 → 实现类）和**实例注册表**（实例名 → 客户端实例）。注册实现类是一次性的，之后传配置注册实例就能按 `cfg.db_type` 自动创建，不用手动构造；也可以直接传现成实例。

| 方法 | 返回 | 说明 |
|------|------|------|
| `register_client_class(client_cls)` | None | 注册实现类，键取类常量 `db_type`（入库转小写），重复注册覆盖；不是 `RdbClient` 子类抛 `TypeError` |
| `unregister_client_class(db_type)` | bool | 类型大小写不敏感；删了返回 `True`，本来就没有返回 `False` |
| `get_client_class(db_type)` | type[RdbClient] | 未注册抛 `ValueError` |
| `get_registered_client_types()` | list[str] | 已注册的数据库类型 |
| `register(name, rdb_client)` | None | `rdb_client` 传 `RdbCfg`（按 `db_type` 工厂化创建）或现成 `RdbClient` 实例；同名覆盖 |
| `unregister(name=None)` | bool | 同时清掉该实例的全部别名；幂等 |
| `get_client(name=None)` | RdbClient | 实例名或别名，省略用默认名 `"default"`；没找到抛 `ValueError` |
| `get_registered_names()` | list[str] | 已注册的实例名 |

```python
import os
import tempfile

from pykunlun.db import RdbCfg, RdbManager, SqliteClient

work = tempfile.mkdtemp()
manager = RdbManager()
manager.register_client_class(SqliteClient)
manager.get_registered_client_types()                     # ['sqlite']
manager.get_client_class("SQLite") is SqliteClient        # True —— 类型键大小写不敏感

manager.register("main", RdbCfg(db_type="sqlite", database=os.path.join(work, "a.db")))
manager.register("spare", SqliteClient(RdbCfg(database=os.path.join(work, "b.db"))))   # 传现成实例
manager.get_registered_names()                            # ['main', 'spare']

manager.register("main", RdbCfg(db_type="sqlite", database=os.path.join(work, "c.db")))   # 同名覆盖
manager.get_client("main").cfg.database.endswith("c.db")   # True
manager.unregister("spare")                               # True
manager.unregister("spare")                               # False —— 已不存在，幂等
```

实例名是 `register` 的必填位置参数，漏传直接 `TypeError`；传空串按默认名 `"default"` 处理。之后 `get_client`、`query`、`execute`、`get_connection` 的 `name` 都可省略，省略时操作默认名实例——注册时起了别的名字，就每次都要带 `name`。

### 实例名与别名

实例名之外，还可以在配置里给实例配别名（`aliases` 字段）。注册时管理器把别名登记进别名索引，之后 `get_client`、`query`、`execute`、`get_connection` 按名字找实例时，实例名和别名都认。别名只是本库内的名字映射，不参与数据库连接。别名冲突都按"实例名优先"处理，冲突的别名跳过并打 warning 日志：

| 情形 | 结果 |
|------|------|
| 别名与某个实例名相同 | 该别名不登记，实例名优先 |
| 别名已被其他实例占用 | 后注册的拿不到，先注册者优先 |
| 新实例名撞上别人已有的别名 | 那个别名移除，改指新实例 |
| 别名带首尾空白 | 去空白后登记；去完是空串的不登记 |
| 同一实例名重复注册 | 旧别名全部清掉，只留新配置里的别名 |
| `register` / `unregister` | 只认实例名，不做别名解析 |

```python
import os
import tempfile

from pykunlun.db import RdbCfg, RdbManager, SqliteClient

work = tempfile.mkdtemp()
manager = RdbManager()
manager.register_client_class(SqliteClient)
manager.register("dev", RdbCfg(db_type="sqlite", database=os.path.join(work, "dev.db")))
manager.register("prod", RdbCfg(db_type="sqlite", database=os.path.join(work, "prod.db"),
                                aliases=["生产库", "线上"]))

manager.get_client("生产库") is manager.get_client("prod")   # True —— 别名与实例名等价
manager.get_alias_map()   # {'dev': [], 'prod': ['生产库', '线上']} —— 没有别名的实例对应空列表

manager.register("prod2", RdbCfg(db_type="sqlite", database=os.path.join(work, "p2.db"),
                                 aliases=["dev"]))           # 别名撞了实例名，跳过并打 warning
manager.get_client("dev").cfg.database.endswith("dev.db")    # True —— "dev"仍指实例 dev 本身
manager.get_alias_map()   # {'dev': [], 'prod': ['生产库', '线上'], 'prod2': []}

manager.unregister("prod")
manager.get_alias_map()   # {'dev': [], 'prod2': []} —— 注销时别名一并清掉
```

### 配置加载器

构造管理器时传 `config_loader`，签名 `(manager, name) -> None`。`get_client` 按名字没找到时调它一次，加载器自行注册实例（通常一次性注册全部实例），然后管理器把名字重新解析一遍再找——别名是在加载后才登记的，所以要重新解析。加载器挡不住的没找到照样抛 `ValueError`；已注册的名字不会触发加载器，同一个名字反复没找到就会反复触发，加载器自己保证幂等。

```python
import os
import tempfile

from pykunlun.db import RdbCfg, RdbManager, SqliteClient


def load_instances(manager: RdbManager, name: str) -> None:
    """按名字没找到时补注册全部实例。"""
    work = tempfile.mkdtemp()
    manager.register("prod", RdbCfg(db_type="sqlite",
                                    database=os.path.join(work, "prod.db"), aliases=["生产库"]))
    manager.register("dev", RdbCfg(db_type="sqlite", database=os.path.join(work, "dev.db")))


manager = RdbManager(config_loader=load_instances)
manager.register_client_class(SqliteClient)
manager.get_client("生产库") is manager.get_client("prod")   # True —— 别名没命中，触发加载后重新解析
manager.get_client("dev").cfg.database.endswith("dev.db")    # True —— 加载器已注册过的直接命中
```

线程安全：类、实例、别名、备份服务四张注册表共用一把可重入锁，多线程可以同时用一个管理器。配置加载器在锁内被调用（锁可重入，加载器里可以放心调 `register`），加载期间其他线程的查找会等待。

## 只读实例

配置 `read_only=True` 注册的实例是只读的，适合查询别人正在写的库（比如另一个进程的 SQLite 文件），不参与写事务、不锁库，也防误写。管理器注册时会自动给这类实例套一层 `RdbReadOnlyClient` 代理，无论实例是传配置创建的还是传现成实例注册的。

只读对不同入口的拦截不一样：

| 调用 | 行为 |
|------|------|
| `query("SELECT / SHOW / WITH / EXPLAIN ...")` | 照常执行 |
| `query` 的 SQL 首动词是写操作 | 抛 `ValueError`，比对禁止动词集合；SQLite 的只读连接在引擎层还有一道硬保障（URI 以 `mode=ro` 打开，写操作被引擎拒绝） |
| `execute`，无论 SQL 是什么 | 抛 `ValueError`——`execute` 定位为写，一律拒绝，`SELECT` 也该走 `query` |
| `dump(cfg)` | 正常执行，导出数据不改源库 |
| `restore(cfg)` | 抛 `ValueError`，恢复是写操作，只读配置直接拒绝 |
| `get_connection()` | 返回裸连接，绕过客户端层拦截，只打一条 warning 日志 |

```python
import os
import tempfile

from pykunlun.db import RdbCfg, RdbManager, RdbReadOnlyClient, SqliteClient

work = tempfile.mkdtemp()
db_path = os.path.join(work, "app.db")
manager = RdbManager()
manager.register_client_class(SqliteClient)
manager.register("main", RdbCfg(db_type="sqlite", database=db_path))
manager.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)", name="main")
manager.execute("INSERT INTO users (name) VALUES ('张三')", name="main")

# 只读实例指向同一个文件：注册时自动套上只读代理
manager.register("report", RdbCfg(db_type="sqlite", database=db_path, read_only=True))
isinstance(manager.get_client("report"), RdbReadOnlyClient)      # True
manager.query("SELECT count(*) AS n FROM users", name="report")   # [{'n': 1}]
manager.execute("DELETE FROM users", name="report")               # ValueError —— execute 一律拒绝
```

指向不存在的文件时，只读连接打不开直接报错，也不会误建一个空库：

```python
import os
import tempfile

from pykunlun.db import RdbCfg, RdbManager, SqliteClient

work = tempfile.mkdtemp()
manager = RdbManager()
manager.register_client_class(SqliteClient)
manager.register("ghost", RdbCfg(db_type="sqlite",
                                 database=os.path.join(work, "ghost.db"), read_only=True))
manager.query("SELECT 1", name="ghost")   # sqlite3.OperationalError —— 只读连接不建库
```

写拦截是启发式的：只比对 SQL 首动词，`SELECT ... INTO`、CTE 里带写、一条字符串塞多条语句这些伪装写拦不住；`get_connection` 的裸连接也绕过拦截。要硬保障，靠数据库账号权限。手动包裹也行，还能自定义禁止的动词集合：

```python
import os
import tempfile

from pykunlun.db import RdbCfg, RdbReadOnlyClient, SqliteClient

client = SqliteClient(RdbCfg(database=os.path.join(tempfile.mkdtemp(), "ro.db")))
ro = RdbReadOnlyClient(client, forbidden_verbs={"TRUNCATE"})   # 默认集合是十六个常见写动词
sorted(ro.get_forbidden_verbs())                               # ['TRUNCATE'] —— 传了就整体替换默认集合
ro.query("SELECT 1 AS one")                                    # [{'one': 1}]
```

## 备份与恢复

备份走 `RdbBackupService`，按数据库类型注册，dump/restore 时把配置当参数传。内置的 `SqliteBackupService` 用标准库 sqlite3 导出 SQL 文本，不用装任何命令行工具。

### 备份 dump

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `cfg` | RdbCfg | 是 | - | 数据库配置；`cfg.db_type` 决定用哪个备份服务。只读配置也可备份 |
| `output_path` | str | 是 | - | 输出文件路径；父目录不存在会自动创建。已有同名文件时，新备份完整写出后才替换它 |
| `options` | RdbDumpOptions \| None | 否 | `None` | 本次备份的设置，字段见下表。`None` 表示取 `cfg.dump_options` 里的设置，没配置时用内置默认值 |
| `verbose` | bool | 否 | `False` | 打详细日志，命令和环境变量自动脱敏 |
| `on_progress` | Callable \| None | 否 | `None` | 进度回调，每读到一块数据调用一次，两次之间至少隔 1 秒。收到一个 `RdbDumpProgress`：已转储的字节数、备份文件当前大小、已用秒数。备份不到 1 秒就结束时，可能一次都不回调 |

备份设置 `RdbDumpOptions` 的字段：

| 字段 | 类型 | 默认值 | 说明 |
|------|------|--------|------|
| `tables` | list[str] \| None | `None` | 只备份这些表；`None` 不限 |
| `exclude_tables` | list[str] \| None | `None` | 不备份这些表 |
| `schema_only` | bool | `False` | 只备份结构，不备份数据 |
| `compress` | str | `'gz'` | 压缩格式：`none`、`gz`、`xz`、`7z`。`7z` 要本机装有 7-Zip 程序 |
| `timeout` | int \| None | `None` | 超时秒数；`None` 用备份服务的默认值 3600 |
| `extra_args` | list[str] | `[]` | 追加给转储命令的参数，排在内置参数之后。SQLite 内置实现不走命令行，这个字段不生效 |

备份先写进临时文件（文件名后面加 `.part`），转储正常结束、输出完整才改成正式文件名。所以正式文件一旦存在就是完整的；中途失败会删掉临时文件，已有的同名文件不受影响。

```python
import os
import tempfile

from pykunlun.db import RdbCfg, RdbManager, SqliteBackupService, SqliteClient

work = tempfile.mkdtemp()
db_path = os.path.join(work, "app.db")
manager = RdbManager()
manager.register_client_class(SqliteClient)
manager.register_backup_service(SqliteBackupService())    # 键取服务类常量 db_type
manager.register("main", RdbCfg(db_type="sqlite", database=db_path))
manager.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)", name="main")
manager.execute("INSERT INTO users (name) VALUES ('张三'), ('李四')", name="main")

result = manager.dump(RdbCfg(db_type="sqlite", database=db_path),
                      os.path.join(work, "app.sql.gz"))
result.success         # True
result.output_path     # 备份文件路径（临时目录内，具体值随运行环境）
result.file_size       # 备份文件字节数，随内容变化
result.error_message   # '' —— 成功时是空串
```

dump 不抛备份失败的异常，失败也返回 `RdbBackupResult`，看 `success` 和 `error_message`：

```python
import os
import tempfile

from pykunlun.db import RdbCfg, RdbDumpOptions, RdbManager, SqliteBackupService, SqliteClient

work = tempfile.mkdtemp()
db_path = os.path.join(work, "app.db")
manager = RdbManager()
manager.register_client_class(SqliteClient)
manager.register_backup_service(SqliteBackupService())
manager.register("main", RdbCfg(db_type="sqlite", database=db_path))
manager.execute("CREATE TABLE t (v INTEGER)", name="main")

# 只备份结构、不压缩；只读库同样可以备份
r = manager.dump(RdbCfg(db_type="sqlite", database=db_path, read_only=True),
                 os.path.join(work, "schema.sql"), RdbDumpOptions(compress="none", schema_only=True))
r.success             # True
r.output_path.endswith(".sql")   # True

# 输出目录不存在：自动建目录，照样备份成功
r2 = manager.dump(RdbCfg(db_type="sqlite", database=db_path),
                  os.path.join(work, "nested", "dir", "x.sql"))
r2.success            # True
os.path.isfile(r2.output_path)   # True

# 库文件不存在：返回失败结果，不抛异常
r3 = manager.dump(RdbCfg(db_type="sqlite", database=os.path.join(work, "missing.db")),
                  os.path.join(work, "y.sql.gz"))
r3.success            # False
r3.error_message      # 失败原因：SQLite 数据库文件不存在（含路径）
```

选表和排除表按语句属于哪张表来过滤：建表、建视图、建索引、建触发器和 INSERT 这些语句，看它归属的表；`BEGIN TRANSACTION`、`COMMIT`、`PRAGMA` 这类不属于任何表的语句一律保留。只备份指定表时，建在这些表上的索引和触发器也留着。表名不区分大小写。

备份设置也可以写进数据库配置的 `dump_options`。调用时不传 `options` 就用配置里的；传了就整个按传的来，配置里的不再读。想在配置的基础上只改几项，先取配置里的设置，再用 `overridden` 改：

```python
import os
import tempfile
from pathlib import Path

from pykunlun.db import RdbCfg, RdbDumpOptions, RdbManager, SqliteBackupService, SqliteClient

work = tempfile.mkdtemp()
manager = RdbManager()
manager.register_client_class(SqliteClient)
manager.register_backup_service(SqliteBackupService())

cfg = RdbCfg(db_type="sqlite", database=os.path.join(work, "app.db"),
             dump_options={"exclude_tables": ["log"], "compress": "none"})
manager.register("main", cfg)
manager.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)", name="main")
manager.execute("CREATE TABLE log (id INTEGER, msg TEXT)", name="main")

# 不传 options：用 cfg.dump_options，log 表没有备份进去
r = manager.dump(cfg, os.path.join(work, "app.sql"))
"CREATE TABLE log" in Path(r.output_path).read_text(encoding="utf-8")    # False

# 传了 options：整个按传的来，cfg.dump_options 不再生效，log 表又备份进去了
r2 = manager.dump(cfg, os.path.join(work, "app2.sql"), RdbDumpOptions(compress="none"))
"CREATE TABLE log" in Path(r2.output_path).read_text(encoding="utf-8")   # True

# 在配置的基础上只改一项：先取配置里的设置，再用 overridden 改
r3 = manager.dump(cfg, os.path.join(work, "app3.sql"),
                  RdbDumpOptions.from_cfg(cfg).overridden(schema_only=True))
sql = Path(r3.output_path).read_text(encoding="utf-8")
"CREATE TABLE log" in sql    # False —— 仍然不备份 log 表
"INSERT INTO" in sql         # False —— 这次只备份结构

# 配置里写错了：不抛异常，失败原因在结果里
bad = RdbCfg(db_type="sqlite", database=os.path.join(work, "app.db"), dump_options={"table": ["users"]})
r4 = manager.dump(bad, os.path.join(work, "bad.sql"))
r4.success            # False
r4.error_message      # 失败原因：备份设置里有不认识的键 table，并列出可用的键
```

### 恢复 restore

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `cfg` | RdbCfg | 是 | - | 恢复到哪个库；`read_only=True` 的配置直接抛 `ValueError` |
| `input_path` | str | 是 | - | 备份文件路径；按后缀认压缩格式，`.gz`、`.xz`、`.7z` 自动解压，其余按不压缩读 |
| `verbose` | bool | 否 | `False` | 打详细日志 |
| `timeout` | int \| None | 否 | `None` | 命令超时秒数；SQLite 内置实现在当前进程里执行，中途没法终止，这个参数不生效 |

恢复是把备份里的 SQL 重新执行一遍（建表加插数），所以目标库不能已有同名表。恢复成功没有产出文件，结果对象里 `output_path` 为空串、`file_size` 为 0；失败照样封装在结果里，不抛异常：

```python
import os
import tempfile

from pykunlun.db import RdbCfg, RdbManager, SqliteBackupService, SqliteClient

work = tempfile.mkdtemp()
db_path = os.path.join(work, "app.db")
manager = RdbManager()
manager.register_client_class(SqliteClient)
manager.register_backup_service(SqliteBackupService())
manager.register("main", RdbCfg(db_type="sqlite", database=db_path))
manager.execute("CREATE TABLE users (id INTEGER PRIMARY KEY, name TEXT)", name="main")
manager.execute("INSERT INTO users (name) VALUES ('张三'), ('李四')", name="main")
backup_path = os.path.join(work, "app.sql.gz")
manager.dump(RdbCfg(db_type="sqlite", database=db_path), backup_path)

# 恢复到一份新库
fresh_path = os.path.join(work, "fresh.db")
r = manager.restore(RdbCfg(db_type="sqlite", database=fresh_path), backup_path)
r.success            # True
r.output_path        # '' —— 恢复没有产出文件
str(r)               # '恢复成功'
manager.register("fresh", RdbCfg(db_type="sqlite", database=fresh_path))
manager.query("SELECT count(*) AS n FROM users", name="fresh")   # [{'n': 2}]

# 目标库已有同名表：备份里没有 DROP，重放建表语句失败
r2 = manager.restore(RdbCfg(db_type="sqlite", database=db_path), backup_path)
r2.success            # False
r2.error_message      # 失败原因含 table users already exists

# 备份文件不存在
r3 = manager.restore(RdbCfg(db_type="sqlite", database=fresh_path),
                     os.path.join(work, "nope.sql.gz"))
r3.success            # False
r3.error_message      # 失败原因：备份文件不存在（含路径）
```

### 备份结果 RdbBackupResult

| 字段 | 类型 | 说明 |
|------|------|------|
| `success` | bool | 是否成功 |
| `output_path` | str | 备份文件路径；成功时非空，恢复时为空串 |
| `file_size` | int | 备份文件字节数；恢复时为 0 |
| `error_message` | str | 失败原因；成功时为空串 |
| `raw_size` | int | 转储输出的原始大小（没压缩），单位字节；恢复时为 0 |
| `duration` | float | 耗时，单位秒 |

`to_dict()` 把结果转成能直接序列化成 JSON 的字典，字段名和属性名一致。`str(result)` 给人看的三种文案：备份成功是 `备份成功: <路径> (<大小>)`，恢复成功是 `恢复成功`，失败是 `操作失败: <原因>`。

## 扩展机制

接入一种新数据库要写两个子类：驱动（`RdbClient` 的子类）和备份（`RdbBackupService` 的子类），各自注册进 `RdbManager` 后按名使用。基类把通用的执行、压缩、异常处理都写好了，子类只填"因数据库而异"的部分。

### 写一个新的驱动：继承 RdbClient

必须提供的只有三样：

| 要写的 | 形式 | 约定 |
|--------|------|------|
| `db_type` | 类级常量，如 `db_type = "mysql"` | 本类代表的数据库类型，注册类时作键；禁止运行时给实例赋值 |
| `get_driver()` | 方法 | 返回驱动模块对象；第三方驱动未安装时可用 `modutil.import_module` 自动安装 |
| `build_connect_kwargs()` | 方法 | 返回驱动 `connect()` 的关键字参数（字符集叫法、库名参数名各库不同，在这里转换） |

按需覆盖的：

| 钩子 | 默认行为 | 什么时候覆盖 |
|------|----------|--------------|
| `_validate_and_prepare_cfg()` | 按网络库校验：`host`、`username`、`password`、`database` 必填，`port` 必填且在 1-65535，补 `validation_query` | 要补本库的默认值（端口、字符集）就覆盖，先填再调 `super()`；文件型数据库可以像 SQLite 那样整体覆盖成只查 `database` |
| `is_connection_open(connection)` | 鸭子类型看 `open` / `closed` 属性，都没有就乐观返回 `True` | 驱动的连接对象有别的状态判断方式时 |
| `_normalize_rows(cursor, rows, converters)` | 结果整形成 `list[dict]`，兼容字典游标与元组游标 | 需要额外的行加工时 |
| `close()` | 空操作 | 持有连接池等长期资源的实现要在这里释放 |

基类的 `query`、`execute`、`get_connection` 不用动：它们按"取驱动 → 建连接 → 执行 → 整形/提交"的固定流程组合上面的钩子，每次执行开关一个连接，异常时回滚。`cfg` 构造后不可替换的保护也在基类。

下面是 MySQL 驱动的最小骨架，照这个形式补齐钩子（本库不带第三方依赖，完整实现由上层包 baibao 提供）：

```python
from types import ModuleType
from typing import Any

from pykunlun.db import RdbClient, RdbCfg, RdbManager
from pykunlun.util import modutil


class MysqlClient(RdbClient):
    """MySQL 驱动最小骨架。"""

    db_type = "mysql"                        # 类级常量：本类代表的数据库类型

    def _validate_and_prepare_cfg(self) -> None:
        # 先补本库的默认值，再走基类的必填校验
        if self.cfg.port is None:
            self.cfg.port = 3306
        if self.cfg.charset is None:
            self.cfg.charset = "utf8mb4"
        super()._validate_and_prepare_cfg()

    def get_driver(self) -> ModuleType:
        return modutil.import_module("pymysql")   # 未安装时自动安装

    def build_connect_kwargs(self) -> dict[str, Any]:
        return {"host": self.cfg.host, "port": self.cfg.port,
                "user": self.cfg.username, "password": self.cfg.password,
                "database": self.cfg.database, "charset": self.cfg.charset}


manager = RdbManager()
manager.register_client_class(MysqlClient)
# 构造只校验配置，不建立连接；连接在每次 query/execute 时打开
manager.register("main", RdbCfg(db_type="mysql", host="localhost",
                                username="root", password="your_password", database="app"))
manager.get_client("main").cfg.port        # 3306 —— 缺省值已补全
```

### 写一个备份服务：继承 RdbBackupService

必须提供的三个类级常量：

| 要写的 | 形式 | 约定 |
|--------|------|------|
| `db_type` | 类级常量 | 注册进 `RdbManager` 后按它归档，dump/restore 按 `cfg.db_type` 找到本服务 |
| `tool_name` | 类级常量 | 转储工具名（如 `mysqldump`），基类按它在 PATH 上找工具 |
| `install_hints` | 类级常量，dict | 转储工具的安装提示，按包管理器分组，如 `{"yum": "sudo yum install mysql", "windows": "从官网下载安装"}`。工具没装时只给当前系统适用的那一条；键 `"windows"` 是 Windows 上 winget 和 choco 都没有时用的 |

走命令行的实现要实现两个方法：

| 方法 | 约定 |
|------|------|
| `_build_dump_command(cfg, options, work_dir)` | 返回转储命令的参数列表，首个元素写 `tool_name`，基类会换成找到的工具路径。`options` 里的选表、只备份结构、额外参数，在这里翻译成转储工具自己的参数。要落临时文件（比如存密码的选项文件）就放 `work_dir`，命令结束后整个目录自动删除 |
| `_build_restore_command(cfg, work_dir)` | 返回恢复命令的参数列表，SQL 经标准输入喂给它，首个元素是恢复工具名 |

按需覆盖：

| 钩子 | 默认行为 | 什么时候覆盖 |
|------|----------|--------------|
| `_get_env(cfg)` | 继承当前进程的环境变量 | 执行命令要额外的环境变量，比如 PostgreSQL 的 `PGPASSWORD` |
| `_is_dump_complete(tail, options)` | 只看退出码，一律算完整 | 转储工具正常结束时会写一行固定的标记（`tail` 是输出的末尾若干字节），认这个标记能多挡住一类“退出码是 0 但输出不全”的情况 |
| `_check_tools(compress_format)` | 查转储工具；压缩格式是 7z 时再查 7z 程序 | 不依赖命令行工具的实现覆盖它 |
| `_run_dump(ctx)` | 启动转储命令，把输出边读边压缩写进临时文件，检查通过后改成正式文件 | 不依赖命令行工具的实现覆盖它 |
| `is_available()` | 按 `tool_name` 查 PATH | 判断方式不同时 |
| `DEFAULT_TIMEOUT` | 3600 秒 | 要改默认超时 |

三个类级常量都禁止运行时给实例赋值。

执行细节不用碰。基类的 `dump` 串好“解析设置 → 检查工具 → 转储输出边读边压缩写进临时文件 → 检查退出码和完成标记 → 改成正式文件名”，任何一步出错都不留下正式文件；`restore` 串好“查文件 → 构建命令 → 按后缀解压 → SQL 经标准输入喂给恢复命令”。失败统一封装成 `RdbBackupResult`，报错信息带上转储命令输出的最后 2000 字节。

不依赖命令行工具的实现（像内置的 `SqliteBackupService` 那样）不用从零写：覆盖 `_check_tools` 和 `_run_dump`，设置检查、临时文件、压缩和改名照常复用基类的，两个 `_build_*_command` 返回空列表。恢复在当前进程里做的，整体覆盖 `restore`：

```python
import os
import shutil
import tempfile
from pathlib import Path

from pykunlun.db import RdbBackupResult, RdbBackupService, RdbCfg, RdbDumpOptions, RdbManager, SqliteClient
from pykunlun.db.rdb import compress
from pykunlun.db.rdb.backup import RdbDumpContext


class SqliteFileBackup(RdbBackupService):
    """整文件拷贝式备份：直接复制数据库文件，不走 SQL 导出。"""

    db_type = "sqlite-file"
    tool_name = "copy"            # 不启动任何命令，这个名字只出现在日志和报错里
    install_hints = {}            # 不依赖命令行工具，没有安装提示

    def is_available(self) -> bool:
        return True               # 不依赖外部工具，随时可用

    def _check_tools(self, compress_format: str) -> str | None:
        return None               # 不用转储工具，没有什么要检查的

    def _build_dump_command(self, cfg: RdbCfg, options: RdbDumpOptions, work_dir: str) -> list[str]:
        return []                 # 不走命令行，仅供接口兼容

    def _build_restore_command(self, cfg: RdbCfg, work_dir: str) -> list[str]:
        return []                 # 恢复在当前进程里做，见下面整体覆盖的 restore

    def _run_dump(self, ctx: RdbDumpContext) -> RdbBackupResult:
        """把库文件复制进临时文件；压缩、完成检查、改名都由基类接着做。"""
        source = Path(ctx.cfg.database)
        if not source.is_file():
            return self._dump_failed(ctx.temp_path, f"数据库文件不存在: {source}", 0, ctx.started)
        raw_size = source.stat().st_size
        with open(source, "rb") as f_in, self._open_output(ctx.temp_path, ctx.options.compress, None) as sink:
            shutil.copyfileobj(f_in, sink)
        return self._finish_dump(ctx, raw_size)

    def restore(self, cfg: RdbCfg, input_path: str, verbose: bool = False,
                timeout: int | None = None) -> RdbBackupResult:
        """把备份文件复制回库文件。在当前进程里执行，中途没法终止，timeout 不生效。"""
        path = Path(input_path)
        if not path.is_file():
            return RdbBackupResult(False, error_message=f"备份文件不存在: {input_path}")
        try:
            fmt = compress.detect_compress(path)          # 按后缀认出压缩格式
            with self._open_input(path, fmt, None) as source, open(cfg.database, "wb") as out:
                shutil.copyfileobj(source, out)
        except (OSError, compress.CompressError) as e:
            return RdbBackupResult(False, error_message=f"恢复失败: {e}")
        return RdbBackupResult(True)


work = tempfile.mkdtemp()
db_path = os.path.join(work, "app.db")
manager = RdbManager()
manager.register_client_class(SqliteClient)
manager.register_backup_service(SqliteFileBackup())
manager.register("main", RdbCfg(db_type="sqlite", database=db_path))
manager.execute("CREATE TABLE t (v INTEGER)", name="main")
manager.execute("INSERT INTO t VALUES (1)", name="main")

# 压缩、临时文件、改名都是基类做的：这里只负责把文件复制进去
result = manager.dump(RdbCfg(db_type="sqlite-file", database=db_path),
                      os.path.join(work, "app.db.bak.gz"))
result.success         # True
result.file_size > 0   # True

# 恢复时按后缀认出 gzip，解压后写回库文件
fresh_path = os.path.join(work, "copy.db")
manager.restore(RdbCfg(db_type="sqlite-file", database=fresh_path),
                os.path.join(work, "app.db.bak.gz")).success   # True
manager.register("copy", RdbCfg(db_type="sqlite", database=fresh_path))
manager.query("SELECT count(*) AS n FROM t", name="copy")   # [{'n': 1}]
```

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| 调用报 `未找到实例 'default'` | `name` 省略时用默认名 `"default"`，注册时却起了别的名字 | 注册成 `"default"`，或每次调用带 `name=` |
| `register` 报 `TypeError: missing 1 required positional argument` | 实例名是必填位置参数，不能只传配置 | `register("main", cfg)`；传空串按默认名处理 |
| 经管理器传 `RdbCfg` 注册，报 `必须显式提供 cfg.db_type` | 工厂化创建按 `cfg.db_type` 查类注册表，此时没经过实现类构造，类型不会被推导 | 写全 `RdbCfg(db_type="sqlite", ...)`，或直接传现成实例 |
| `:memory:` 库第二条语句报 `no such table` | query/execute 每次开关新连接，内存库跨连接不可见 | 用文件库；或多条语句放进 `get_connection` 拿的同一个连接 |
| 路径写错时 `query` 不报文件不存在，而是 SQL 报 `no such table` | 普通连接指向不存在的 SQLite 路径会静默新建空库 | 用 `read_only=True` 打开（不存在的库直接报错不建库）；或执行前自己核对路径 |
| 建表这类 DDL 的 `execute` 返回 `-1` | 行数只有 INSERT/UPDATE/DELETE 有意义，SQLite 对 DDL 给 -1 | 出错会抛异常，别拿返回值判断 DDL 成败 |
| `dump` 的结果里写 `未找到 7z 程序` | 压缩格式选了 `7z`，本机没装 7-Zip | 装 7-Zip，或者改用 `gz`、`xz` |
| `dump` 的结果里写 `备份设置里有不认识的键` | `dump_options` 里的键名写错了 | 改成 `RdbDumpOptions` 的字段名，报错里列了可用的键 |
| 备份 `:memory:` 库报 `SQLite 数据库文件不存在` | 内存库没有文件可导 | 先落成文件库再备份 |
| 恢复报 `table xxx already exists` | 恢复是重放备份里的 SQL，备份里没有 DROP | 恢复到空库，或恢复前清掉目标表 |
| 调用时传了 `options`，配置里的 `dump_options` 就不生效 | 传了设置就整个按传的来，不和配置里的合并 | 要在配置的基础上改，用 `RdbDumpOptions.from_cfg(cfg).overridden(...)` |
| 只读实例传进 `SELECT ... INTO`、CTE 写、多语句还是写进去了 | 只读拦截比对 SQL 首动词，是启发式的，伪装写拦不住；裸连接也绕过拦截 | 硬保障靠数据库账号权限 |
| `restore` 的 `timeout` 不生效 | SQLite 内置实现在当前进程里执行恢复，中途没法终止 | 这个参数只对走外部命令的恢复（MySQL、PostgreSQL）有意义 |
| 配置好的别名 `get_client` 找不到 | 别名与某个实例名相同被跳过（实例名优先），或已被其他实例占用（先注册者优先），都打 warning 日志 | 换不冲突的别名；用 `get_alias_map()` 核对实际登记结果 |

| 组件 | 要求 | 说明 |
|------|------|------|
| 语言 | Python ≥ 3.10 | SQLite 驱动与备份只用标准库 |
| 平台 | 三平台可用 | 只读打开的 `file:` URI 兼容空格、中文与 Windows 盘符路径；本篇示例只在 Windows 上实测 |
| MySQL / PostgreSQL | 上层包 baibao | 驱动依赖 PyMySQL、psycopg2，占位符是 `%s`，带连接池 |

## 完整示例

一个小型订单库：生产库带业务别名，报表实例只读指向同一个文件，备份指定表再恢复到一份新库，最后跨实例归档：

```python
import os
import tempfile

from pykunlun.db import RdbCfg, RdbDumpOptions, RdbManager, SqliteBackupService, SqliteClient

work = tempfile.mkdtemp()
manager = RdbManager()
manager.register_client_class(SqliteClient)
manager.register_backup_service(SqliteBackupService())

# 三个实例：生产库（带别名）、归档库、指向生产库文件的只读报表实例
manager.register("prod", RdbCfg(db_type="sqlite",
                                database=os.path.join(work, "prod.db"), aliases=["生产库"]))
manager.register("archive", RdbCfg(db_type="sqlite", database=os.path.join(work, "archive.db")))
manager.register("report", RdbCfg(db_type="sqlite",
                                  database=os.path.join(work, "prod.db"), read_only=True))

# 建表写数：占位符传参，值由驱动转义
manager.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, item TEXT, amount REAL)", name="prod")
manager.execute("INSERT INTO orders (item, amount) VALUES (?, ?)", ("打印机", 1299.0), name="prod")
manager.execute("INSERT INTO orders (item, amount) VALUES (?, ?)", ("扫描仪", 899.0), name="prod")

# 查询：别名等价于实例名；只读实例读同一个文件；REAL 列按需转整数
manager.query("SELECT count(*) AS n FROM orders", name="生产库")     # [{'n': 2}]
manager.query("SELECT count(*) AS n FROM orders", name="report")    # [{'n': 2}]
manager.query("SELECT item, amount FROM orders", name="report",
              converters={float: int})                              # [{'item': '打印机', 'amount': 1299}, {'item': '扫描仪', 'amount': 899}]

# 备份指定表，恢复到一份新库
backup_path = os.path.join(work, "orders.sql.gz")
manager.dump(RdbCfg(db_type="sqlite", database=os.path.join(work, "prod.db")),
             backup_path, RdbDumpOptions(tables=["orders"])).success   # True
fresh = RdbCfg(db_type="sqlite", database=os.path.join(work, "fresh.db"))
manager.restore(fresh, backup_path).success                         # True
manager.register("fresh", fresh)
manager.query("SELECT count(*) AS n FROM orders", name="fresh")     # [{'n': 2}]

# 跨实例归档：从生产库读出，写进归档库
rows = manager.query("SELECT item, amount FROM orders", name="prod")
manager.execute("CREATE TABLE orders (id INTEGER PRIMARY KEY, item TEXT, amount REAL)", name="archive")
for row in rows:
    manager.execute("INSERT INTO orders (item, amount) VALUES (?, ?)",
                    (row["item"], row["amount"]), name="archive")
manager.query("SELECT count(*) AS n FROM orders", name="archive")   # [{'n': 2}]

# 只读实例拒绝写（预期异常放最后，它会中断本块后续语句）
manager.execute("DELETE FROM orders", name="report")                # ValueError
```

## 待确认事项

- [待确认：只读拦截与网络库字段校验在真实 MySQL、PostgreSQL 上的行为——本库不带网络库实现，未实测；baibao 的实现类继承本包抽象基类，字段校验、字符集默认值、连接池以那边的实现为准]
- [待确认：SQLite 驱动没有专门的单元测试（tests/db 下有管理器与别名的用例，备份另有专门的用例），驱动部分的行为以源码加示例实跑核对为准，且仅在 Windows 上实测]
