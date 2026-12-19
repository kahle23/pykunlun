# ai_agent — 自治 agent 的跨会话记忆

> `pykunlun.ai_agent` 让 agent 把"事实类知识"存进可检索的记忆库，跨会话地记（remember）、忆（recall）、
> 改（update）、忘（forget）：`MemoryRecord` 是一条记忆，`MemoryStore` 定一套与存储后端无关的接口，
> 内置 `SqliteMemoryStore` 用一个 SQLite 文件持久化，`MemoryManager` 按实例名管理多个存储。
> 它不调任何模型，和模型推理不是一回事：把图片读成文字在 [ai.ocr](../ai/ocr/README.md)。

## 模块概述

| 名称 | 干什么 |
|------|--------|
| `MemoryRecord` | 一条记忆的数据类：作用域、类别、标题、正文，加上归属、关键词、置信度、置顶、命中计数 |
| `MemoryStore` | 存储抽象基类：定 remember / recall / get / update / forget 等统一接口，换后端不改调用方 |
| `SqliteMemoryStore` | 内置实现：SQLite 单文件持久化，只依赖标准库 `sqlite3`，开箱即用 |
| `MemoryManager` | 管理器：维护实例名 → 存储的注册表并转发调用；recall 命中后自动累加命中计数 |
| `tokenize_query` | 检索分词：把查询文本拆成关键词列表 |
| `visibility_clause` / `permission_clause` | 可见范围与写权限的判定规则，读写两边共用一套 |
| `VALID_CATEGORIES` | 类别的全部合法取值 |
| `VALID_SOURCES` | 来源的全部合法取值 |
| `UPDATABLE_FIELDS` | update 允许修改的字段白名单 |
| `PATH_LIKE_CATEGORIES` | 记为本机绑定的类别（去重维度自动判定的依据） |

这些名字都从包顶层导入：`from pykunlun.ai_agent import MemoryManager, MemoryRecord, SqliteMemoryStore`。

本包只提供库 API，没有命令行入口。实际部署里，基于 rdb 的 MySQL、PostgreSQL 存储实现和记忆命令
`python -m baibao agent_memory` 都在上层包 baibao，用法见 baibao 自己的文档；本篇只写本包怎么用。

一条记忆解决的是"事实"的存取：某个约定、某个决策、某条路径、某个坑。要记的是过程和计划，不在本包，
在 [task.plan](../task/plan/README.md)。

## 快速上手

```python
from pykunlun.ai_agent import MemoryManager, MemoryRecord, SqliteMemoryStore

store = SqliteMemoryStore("memory.db")   # 当前工作目录下的 SQLite 文件
store.init_store()                       # 幂等建表，首次使用前调一次

mgr = MemoryManager()
mgr.register("default", store)

rid = mgr.remember(MemoryRecord(scope="myproj", category="quirk",
                                title="登录接口并发超时",
                                content="并发超过 5 时网关 504，需限流",
                                keywords="登录,超时"))

hits = mgr.recall("登录 超时", scope="myproj")
hits[0]["title"]                         # '登录接口并发超时'
hits[0]["_score"]                        # 10 —— 标题、关键词都命中
```

三步：建存储并注册、`remember` 记一条、`recall` 按关键词回忆。日常走 `MemoryManager` 转发；
不经管理器、直接在 `store` 上调同样这几个方法也行（区别见"按关键词回忆"一节）。

## 记忆记录：MemoryRecord

四个字段必填，其余都有默认值：

```python
from pykunlun.ai_agent import MemoryRecord

rec = MemoryRecord(scope="myproj", category="quirk", title="登录接口并发超时",
                   content="并发超过 5 时网关 504，需限流", keywords="登录,超时", confidence=90)
rec.source        # 'user-told'
rec.pinned        # 0
rec.id            # None —— 新建为空，记入后的 id 从 remember 的返回值拿
rec.use_count     # 0
```

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `scope` | str | 是 | - | 作用域，通常为项目名或模块名，检索时可限定 |
| `category` | str | 是 | - | 事实类型，取值见下表 `VALID_CATEGORIES` |
| `title` | str | 是 | - | 一句话摘要，检索的主命中点 |
| `content` | str | 是 | - | 完整内容 |
| `owner` | str \| None | 否 | `None` | 所有者，唯一的鉴权字段。新建留空，由 `remember` 按角色盖章，见"可见范围与权限" |
| `owner_group` | str \| None | 否 | `None` | 团队/组，纯标签不参与鉴权，由 `remember` 盖章，用于归类筛选 |
| `machine` | str \| None | 否 | `None` | 物理机标识，纯标签不参与鉴权。路径类事实绑定具体机器时用，也参与去重维度 |
| `agent_name` | str \| None | 否 | `None` | 记下本条的 agent 外壳标识（如 `opencode`），纯标签不参与鉴权与过滤 |
| `keywords` | str | 否 | `""` | 逗号分隔的关键词，检索的第二命中点 |
| `source` | str | 否 | `"user-told"` | 来源，取值见下表 `VALID_SOURCES` |
| `confidence` | int | 否 | `80` | 置信度 0~100 |
| `pinned` | int | 否 | `0` | 是否置顶（1/0）；置顶项召回时永远排最前 |
| `id` | int \| None | 否 | `None` | 主键，由存储插入后生成，从 `remember` 的返回值拿 |
| `use_count` | int | 否 | `0` | 被命中次数；经 `MemoryManager` 的 recall 自动累加，只增不减 |
| `last_used_at` | datetime \| None | 否 | `None` | 最近一次命中时间；记入时盖当前时间 |
| `is_deleted` | int | 否 | `0` | 软删除标记（1/0）；forget 只置 1，不物理删除 |
| `created_at` / `updated_at` | datetime \| None | 否 | `None` | 创建、更新时间，由存储盖章 |

类别（`VALID_CATEGORIES`）与来源（`VALID_SOURCES`）的全部取值：

| 取值 | 含义 |
|------|------|
| `convention` | 约定 |
| `decision` | 决策 |
| `file-path` | 路径；唯一的"本机绑定"类别，见 `PATH_LIKE_CATEGORIES` |
| `history` | 历史 |
| `no-go` | 禁忌 |
| `other` | 其他 |
| `quirk` | 怪癖 |

| 取值 | 含义 |
|------|------|
| `user-told` | 用户明确告知的 |
| `code-derived` | 从代码里看出来的 |
| `inferred` | 推断出来的 |

`PATH_LIKE_CATEGORIES` 里只有 `file-path`：绝对路径天然绑定具体机器，同一标题在不同机器上各自有效。
它是"哪些类别默认按本机绑定去重"的判定依据（上层包 baibao 的命令行按它自动判）；本包里查重按不按机器隔离，由 `find_by_scope_title` 的 `machine_bound` 参数决定，见"查单条与查重"。

`to_dict()` 转字典（全字段），`from_dict(d)` 从字典还原（忽略未知键）。

```python
from pykunlun.ai_agent import MemoryRecord

rec = MemoryRecord(scope="myproj", category="quirk", title="T", content="c")
len(rec.to_dict())               # 18 —— 全部字段
MemoryRecord.from_dict(rec.to_dict()) == rec   # True
```

## 记一条：remember

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `record` | MemoryRecord | 是 | - | 待记的记忆，四个必填字段写全 |
| `shared_mode` | bool | 否 | `False` | 是否以共享角色记入；`True` 生成共享记忆（owner 置空） |

返回新记录的 id（自增主键）；传入的 `record.id` 不会被改写。归属字段按"盖章"规则补齐：

| 字段 | 盖章规则 |
|------|----------|
| `owner` | 共享角色置空（→ 共享记忆）；正常角色盖存储绑定的当前身份；`record` 显式给了以 `record` 为准 |
| `owner_group` | 盖存储绑定的当前组；`record` 显式给了以 `record` 为准 |
| `machine` / `agent_name` | 盖存储绑定的当前值；`record` 显式给了非 `None` 的值则保留 |

```python
from pykunlun.ai_agent import MemoryRecord, SqliteMemoryStore

store = SqliteMemoryStore("stamp.db", owner="alice", owner_group="backend",
                          machine="pc-a", agent_name="opencode")
store.init_store()

rid = store.remember(MemoryRecord(scope="myproj", category="decision",
                                  title="选 SQLite", content="轻量部署先 SQLite"))
store.get(rid).owner          # 'alice' —— 正常角色盖当前身份
store.get(rid).owner_group    # 'backend'
store.get(rid).machine        # 'pc-a'

sid = store.remember(MemoryRecord(scope="myproj", category="convention",
                                  title="分支命名规范", content="feature/<ticket>-<slug>"),
                     shared_mode=True)
store.get(sid, shared_mode=True).owner          # None —— 共享角色置空 = 共享记忆
store.get(sid, shared_mode=True).owner_group    # 'backend' —— 组标签照盖
```

`remember` 本身不去重：同 scope+title 再记一次就是两条。记之前先查一遍（见"查单条与查重"）；
上层 baibao 的命令行里"查重 + 拒绝/强制追加"就是建在这个组合上。

## 按关键词回忆：recall

想不起 id、只记得零星关键词时用 recall。调用方需要知道的行为：

- **分词**：查询先经 `tokenize_query` 拆成关键词——按空格和中英文标点切分、去停用词、统一转小写、
  连续中文算一个词（`"登录 超时"` 是两个词，`"登录超时"` 是一个整词）。
- **匹配**：任一关键词在标题、关键词或正文中出现（包含匹配，英文不分大小写）即算命中；多关键词命中
  越多的排越前；同一关键词命中标题的排得比命中关键词、正文的靠前；同分时最近使用过的排前。
- **置顶最前**：`pinned=1` 的条目无论相关度高低都排在最前。
- **空查询 = 浏览**：`query` 给空串或 `None` 不过滤关键词，可见范围内按置顶、最近使用排序返回，
  仍受 `scope`、`category`、`limit` 约束。
- **返回字典列表**：每项含记录全部字段外加 `_score`（相关度分）。与 `get`、`find_by_scope_title`
  返回 `MemoryRecord` 不同，recall 返回的是字典。
- **不计入命中数**：`store.recall` 不改任何计数；经 `MemoryManager.recall` 调用才默认对命中项累加
  `use_count`（想只读浏览就传 `touch=False`）。

```python
from pykunlun.ai_agent import MemoryRecord, SqliteMemoryStore, tokenize_query

tokenize_query("th-core-web 路由 权限")   # ['th', 'core', 'web', '路由', '权限']
tokenize_query("the, 路由；了 web！")      # ['路由', 'web'] —— 停用词、标点滤掉
tokenize_query("登录超时")                # ['登录超时'] —— 连续中文算一个整词

store = SqliteMemoryStore("recall.db")
store.init_store()
store.remember(MemoryRecord(scope="app", category="decision", title="用 Hutool",
                            content="字符串用 StrUtil", keywords="hutool,工具"))
store.remember(MemoryRecord(scope="app", category="no-go", title="别动 auth",
                            content="auth 模块禁区", keywords="auth,禁区", pinned=1))

store.recall("hutool", scope="app")[0]["_score"]      # 5 —— 标题、关键词都命中
store.recall("StrUtil")[0]["_score"]                  # 1 —— 只命中正文
[r["title"] for r in store.recall("auth")]            # ['别动 auth'] —— 置顶项排最前
len(store.recall(""))                                 # 2 —— 空查询浏览全部
len(store.recall("", scope="app", category="no-go"))  # 1 —— scope、category 可叠加过滤
len(store.recall("", limit=1))                        # 1
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `query` | str | 是 | - | 查询文本，自动分词；空串或 `None` 表示浏览 |
| `scope` | str \| None | 否 | `None` | 限定作用域；`None` 不限 |
| `category` | str \| None | 否 | `None` | 限定事实类型；`None` 不限 |
| `limit` | int | 否 | `20` | 最多返回条数 |
| `include_deleted` | bool | 否 | `False` | 是否包含已遗忘（软删除）的条目 |
| `shared_mode` | bool | 否 | `False` | 是否按共享角色检索（只查共享数据），见"可见范围与权限" |

## 查单条与查重：get / find_by_scope_title

`get` 按 id 取单条，返回 `MemoryRecord`；id 不存在、已遗忘、或在当前角色下不可见，都返回 `None`
（不抛异常）。软删除的条目 `get` 没有入口可见；`recall`、`count`、`find_by_scope_title`
显式传 `include_deleted=True` 才能把它们带出来。

`find_by_scope_title` 按 scope+title 精确查找（仍受可见范围过滤），返回 `MemoryRecord` 列表，
主要用来在 `remember` 之前查重。`machine_bound` 决定查重维度：

| `machine_bound` | 判重键 | 语义 |
|------|--------|------|
| `False`（默认） | scope + title | 全局判重：通用知识，A 机记过 B 机就不记 |
| `True` | scope + title + machine | 本机隔离：路径类事实，各机各记一份 |

存储没绑定 `machine` 时，`machine_bound=True` 自动退化为全局判重（不报错）。

```python
from pykunlun.ai_agent import MemoryRecord, SqliteMemoryStore

a = SqliteMemoryStore("dedup.db", owner="alice", machine="pc-a")
a.init_store()
a.remember(MemoryRecord(scope="myproj", category="file-path", title="项目根", content="E:/mine"))

len(a.find_by_scope_title("myproj", "项目根"))                      # 1 —— 默认全局判重
len(a.find_by_scope_title("myproj", "项目根", machine_bound=True))  # 1 —— 本机（pc-a）记过
b = SqliteMemoryStore("dedup.db", owner="alice", machine="pc-b")
b.find_by_scope_title("myproj", "项目根", machine_bound=True)       # [] —— pc-b 没记过，不算重复
b.find_by_scope_title("myproj", "不存在的标题")                     # []
```

## 更新：update

按 id 部分更新。能改的字段只有白名单 `UPDATABLE_FIELDS` 里的八个：
`scope`、`category`、`title`、`content`、`keywords`、`source`、`confidence`、`pinned`。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `id` | int | 是 | - | 待更新的记录 id |
| `fields` | dict | 是 | - | 待更新字段；白名单外的键静默忽略 |
| `shared_mode` | bool | 否 | `False` | 改共享记忆须切共享角色 |

返回是否命中并更新。返回 `False` 的三种情况都不报错：id 不存在；id 无权限（别人的、或没切对角色）；
`fields` 里的键全在白名单外（没有任何可改的）。`id`、`use_count`、`is_deleted`、时间戳不在白名单，
改不了——命中数只能靠真实命中累加，删除只能走 `forget`。更新成功会刷新 `updated_at`。

```python
from pykunlun.ai_agent import UPDATABLE_FIELDS, MemoryRecord, SqliteMemoryStore

sorted(UPDATABLE_FIELDS)   # ['category', 'confidence', 'content', 'keywords', 'pinned', 'scope', 'source', 'title']

store = SqliteMemoryStore("update.db")
store.init_store()
rid = store.remember(MemoryRecord(scope="app", category="other", title="旧标题",
                                  content="c", confidence=70))

store.update(rid, {"title": "新标题", "confidence": 95, "use_count": 999})   # True —— use_count 被忽略
rec = store.get(rid)
rec.title          # '新标题'
rec.confidence     # 95
rec.use_count      # 0 —— 计数改不动，只能靠命中累加
store.update(rid, {"id": 1, "is_deleted": 0})   # False —— 全是白名单外字段，无可改项
store.update(99999, {"content": "x"})           # False —— id 不存在
```

## 遗忘：forget

按 id 软删除（`is_deleted` 置 1），不物理删除；权限规则与 update 相同。返回是否命中——已删除、
不存在、无权限都返回 `False`。删除后 `get` 查不到、`recall` 与 `count` 默认都不算它，
要看见得显式传 `include_deleted=True`。

```python
from pykunlun.ai_agent import MemoryRecord, SqliteMemoryStore

store = SqliteMemoryStore("forget.db")
store.init_store()
rid = store.remember(MemoryRecord(scope="app", category="other", title="过期的坑", content="c"))

store.forget(rid)                                 # True
store.get(rid)                                    # None —— 默认查不到软删除项
store.count()                                     # 0
store.count(include_deleted=True)                 # 1
len(store.recall("过期的坑", include_deleted=True))   # 1 —— 检索同样要显式带上
store.forget(rid)                                 # False —— 已删除，再删不命中
```

## 可见范围与权限

归属只认 `owner` 一个字段：`owner` 为空的是**共享**数据，有值的是**个人**数据。
`owner_group`、`machine`、`agent_name` 都是标签，不参与鉴权，recall 也不按它们过滤。
角色由"存储绑定的 owner + 调用时的 `shared_mode`"决定：

| 角色 | 读得到（recall / get / count） | 改得动（update / forget） |
|------|------------------------------|--------------------------|
| 正常角色（绑了 owner，`shared_mode=False`） | 自己的 + 共享 | 仅自己的 |
| 共享角色（`shared_mode=True`） | 仅共享 | 仅共享 |
| 无身份（owner 为 `None` 或空白） | 仅共享 | 仅共享 |

换一种说法：共享数据人人可读，但改、删要切到共享角色（或本来就无身份）；别人的个人数据在哪种角色下
都不可见、不可改。典型的多身份场景是几个人（或几个 agent 外壳）共用一个库文件，各自建各自绑身份的
存储实例。

```python
from pykunlun.ai_agent import MemoryRecord, SqliteMemoryStore

alice = SqliteMemoryStore("roles.db", owner="alice")
alice.init_store()
a_own = alice.remember(MemoryRecord(scope="app", category="other", title="alice的笔记", content="x"))
shared = alice.remember(MemoryRecord(scope="app", category="other", title="团队规范", content="x"),
                        shared_mode=True)

bob = SqliteMemoryStore("roles.db", owner="bob")
b_own = bob.remember(MemoryRecord(scope="app", category="other", title="bob的笔记", content="x"))

sorted(r["title"] for r in alice.recall("", scope="app"))   # ['alice的笔记', '团队规范']
alice.get(b_own)                                # None —— 别人的个人记忆不可见
alice.update(shared, {"content": "改"})         # False —— 正常角色改不了共享的
alice.update(a_own, {"content": "改"})          # True —— 自己的可以改

anon = SqliteMemoryStore("roles.db")            # 无身份
sorted(r["title"] for r in anon.recall("", scope="app"))   # ['团队规范'] —— 只见共享
anon.update(shared, {"content": "改"})          # True —— 无身份在共享域内读写
```

自己写存储后端时，这两套规则不用重新实现：模块级函数 `visibility_clause(shared_mode, owner, ph)`
和 `permission_clause(shared_mode, owner, ph)` 把它们描述成 SQL 片段加参数，返回 `(sql, params)`
二元组，`ph` 是占位符风格（SQLite 用 `?`，MySQL、PostgreSQL 用 `%s`）。`MemoryStore` 的各实现
直接把返回值拼进 WHERE，读写鉴权就不会随实现漂移：

```python
from pykunlun.ai_agent import permission_clause, visibility_clause

visibility_clause(False, "alice", "?")   # ('(owner = ? OR owner IS NULL OR owner = ?)', ['alice', ''])
visibility_clause(True, "alice", "?")    # ('(owner IS NULL OR owner = ?)', [''])
permission_clause(False, "alice", "?")   # ('owner = ?', ['alice'])
permission_clause(True, None, "%s")      # ('(owner IS NULL OR owner = %s)', [''])
```

## 存储实例：SqliteMemoryStore

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `db_path` | str | 是 | - | SQLite 数据库文件路径；**不支持 `':memory:'`**，传了抛 `ValueError` |
| `owner` | str \| None | 否 | `None` | 当前身份；空白按 `None` 处理（无身份） |
| `owner_group` | str \| None | 否 | `None` | 当前团队/组（标签） |
| `machine` | str \| None | 否 | `None` | 当前物理机标识（标签）；空白按 `None` 处理 |
| `agent_name` | str \| None | 否 | `None` | 当前 agent 外壳标识（标签）；空白按 `None` 处理 |
| `table` | str | 否 | `"ai_memory"` | 记忆表名 |

`db_path` 给文件路径，相对路径基于当前工作目录；文件不存在时第一次操作自动建空库文件。
每次操作各建一条连接、用完即关，没有需要调用方管理的长连接，也没有 close 方法；
数据落在文件里，跨进程可读、重启不丢。

表什么时候建：`init_store()` 幂等建表加索引，首次使用前调一次，重复调不报错、不丢数据；
指向已有库文件的新实例不调它也能直接读（表已在）。库文件有了但表没建时，任何查询都会报
`sqlite3.OperationalError`。老版本的库缺新列时，`init_store` 会自动补列，老数据不动。

```python
from pykunlun.ai_agent import MemoryRecord, SqliteMemoryStore

store = SqliteMemoryStore("persist.db")
store.init_store()
rid = store.remember(MemoryRecord(scope="app", category="decision", title="跨重启存活", content="c"))

again = SqliteMemoryStore("persist.db")   # 新实例指向同一文件（模拟重启后再打开）
again.get(rid).title                      # '跨重启存活' —— 不调 init_store 也能读
again.count()                             # 1

SqliteMemoryStore(":memory:")             # ValueError —— 不支持内存库
```

## 用 MemoryManager 管理多个存储

管理器维护一张"实例名 → 存储实例"的注册表并转发调用。要接多种后端（比如 SQLite 加一份
baibao 的 rdb 实现）时，用实例名区分；只用一个存储时，注册成默认名就行。

| 方法 | 返回 | 说明 |
|------|------|------|
| `register(name, store)` | None | 注册实例；`name` 空串或 `None` 落到默认名 `default`；同名覆盖 |
| `unregister(name=None)` | bool | 注销实例；本来就没有返回 `False` |
| `get_store(name=None)` | MemoryStore | 取实例；未注册抛 `KeyError` |
| `get_registered_names()` | list[str] | 已注册的实例名（排序） |
| `init_store(name=None)` | None | 转发建表 |
| `remember(record, name=None, shared_mode=False)` | int | 转发记入，返回新 id |
| `recall(query, ..., name=None, touch=True, shared_mode=False)` | list[dict] | 转发检索；**`touch=True`（默认）对每条命中累加 `use_count`、刷新 `last_used_at`** |
| `get(id, name=None, shared_mode=False)` | MemoryRecord \| None | 转发取单条 |
| `find_by_scope_title(scope, title, ..., name=None, shared_mode=False, machine_bound=False)` | list[MemoryRecord] | 转发查重 |
| `update(id, fields, name=None, shared_mode=False)` | bool | 转发更新 |
| `forget(id, name=None, shared_mode=False)` | bool | 转发遗忘 |
| `count(include_deleted=False, name=None, shared_mode=False)` | int | 转发计数 |

各转发方法的 `name` 省略时操作默认名实例——注册时起了别的名字，调用就得每次带 `name`。
命中计数发生在查询之后：同一次 recall 返回的行里，`use_count` 还是本次查询前的值，下次查询才能看到。

```python
from pykunlun.ai_agent import MemoryManager, SqliteMemoryStore

mgr = MemoryManager()
mgr.register("default", SqliteMemoryStore("main.db"))
mgr.register("archive", SqliteMemoryStore("archive.db"))
mgr.init_store()   # 建默认实例的表；多实例逐个 init_store(name)

mgr.get_registered_names()                  # ['archive', 'default']
mgr.get_store("") is mgr.get_store(None)    # True —— 空名、None 都落到默认名
mgr.get_store("archive").backend_type       # 'sqlite' —— 实现自报的后端类型
mgr.count(name="default")                   # 0
mgr.unregister("archive")                   # True
mgr.unregister("archive")                   # False
mgr.get_store("archive")                    # KeyError
```

## 扩展机制

接自己的后端（rdb、向量库等）= 继承 `MemoryStore`，用类级常量 `backend_type` 自报类型
（如 `"rdb"`、`"sqlite"`），实现九个抽象方法：`init_store`、`remember`、`recall`、`get`、
`find_by_scope_title`、`update`、`forget`、`touch`、`count`。两件事直接复用模块级函数，不要自己写：

- 鉴权：WHERE 条件用 `visibility_clause`（读）和 `permission_clause`（写）的返回值拼，
  与内置实现的可见范围、权限行为保持一致；
- 分词：recall 的查询先用 `tokenize_query` 拆词。

子类通常在构造时绑定 `owner`、`owner_group`、`machine`、`agent_name`（基类以只读属性的形式
暴露这四个绑定值），并在 `remember` 里按"记一条"一节的盖章规则补归属字段。
上层 baibao 的 `RdbMemoryStore`（MySQL、PostgreSQL）就是这么实现的。

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| `SqliteMemoryStore(":memory:")` 抛 `ValueError` | 每次操作独立连接，内存库的数据不跨连接留存 | 用文件路径；测试用 `tempfile` 建临时文件 |
| 查询报 `sqlite3.OperationalError: no such table: ai_memory` | 库文件有了但表没建 | 首次使用前调 `init_store()`（幂等） |
| 查"登录超时"查不到标题"登录接口并发超时"的记录 | 连续中文算一个整词，包含匹配没凑上 | 关键词之间留空格或标点（`"登录 超时"`）；记入时把词写进 `keywords` |
| `update` 想改的字段没生效也不报错 | 传的键不在 `UPDATABLE_FIELDS` 白名单，被静默忽略 | 只改白名单内的八个字段；命中数靠真实命中累加 |
| 正常角色改、删共享记忆返回 `False` | 共享数据要显式切共享角色才可改 | `update(id, fields, shared_mode=True)`；命令行里对应 baibao 的 `--shared` |
| 明明传了 `owner=" "` 却记出了共享数据 | 空白身份按 `None` 处理（无身份），读写只落共享域 | 绑非空白的 `owner` |
| `machine_bound=True` 没按机器隔离 | 存储没绑定 `machine`，自动退化为全局判重 | 构造时传 `machine`；不想要隔离就用默认的 `False` |
| 时间戳字段读回来是字符串不是 `datetime` | SQLite 实现按 ISO 文本存取，`from_dict` 不做类型转换 | 要比较先后直接比字符串即可（ISO 按字典序就是时间序）；要对象自己 `datetime.fromisoformat` |
| 刚 `recall` 完看 `use_count` 还是旧值 | 命中计数在查询之后才落库，当次返回的是查询前的快照 | 下次查询（或 `touch=False` 的只读查询）再看 |

| 组件 | 要求 | 说明 |
|------|------|------|
| 语言 | Python ≥ 3.10 | |
| 依赖 | 仅标准库（`sqlite3`） | 无需安装数据库服务；MySQL、PostgreSQL 实现在上层包 baibao |
| 平台 | 三平台可用 | 本篇示例只在 Windows 上实测 |

## 完整示例

一个团队记忆池：共享规范和怪癖入共享池（全员可见），路径类事实记个人（带机器标签），
然后回忆、更新、遗忘、统计，从头到尾：

```python
from pykunlun.ai_agent import MemoryManager, MemoryRecord, SqliteMemoryStore

store = SqliteMemoryStore("team.db", owner="alice", owner_group="backend", machine="pc-a")
store.init_store()
mgr = MemoryManager()
mgr.register("default", store)

# 1. 团队共享池两条：共享角色写入，owner 为空，全员可见
mgr.remember(MemoryRecord(scope="myproj", category="convention", title="分支命名规范",
                          content="feature/<ticket>-<slug>", keywords="分支,规范"),
             shared_mode=True)
quirk = mgr.remember(MemoryRecord(scope="myproj", category="quirk", title="登录接口并发超时",
                                  content="并发超过 5 时网关 504，需限流",
                                  keywords="登录,超时,网关", confidence=90, pinned=1),
                     shared_mode=True)

# 2. 个人记忆：路径类事实只在本机有意义，machine 标签标明归属
cert = mgr.remember(MemoryRecord(scope="myproj", category="file-path", title="本地证书路径",
                                 content="C:/Users/xxx/certs/myproj.pem", keywords="证书"))

# 3. 回忆：置顶的怪癖排最前；命中计数已自动累加，再查一次能看到
rows = mgr.recall("登录 超时", scope="myproj")
rows[0]["title"]        # '登录接口并发超时'
rows[0]["pinned"]       # 1
rows[0]["owner"]        # None —— 共享记忆
mgr.recall("登录 超时", scope="myproj", touch=False)[0]["use_count"]   # 1

# 4. 更新置信度（共享记忆要切共享角色）；5. 过期的个人记忆软删除；6. 统计
mgr.update(quirk, {"confidence": 95}, shared_mode=True)   # True
mgr.forget(cert)                        # True
mgr.count()                             # 2 —— 默认不含已遗忘的
mgr.count(include_deleted=True)         # 3
```

## 待确认事项

- [待确认：多进程同时写同一个 SQLite 库文件——本包每次操作独立连接，写冲突靠 SQLite 的文件锁兜底，并发写入行为没有实测]
- [待确认：大库（上万条）下的 recall 检索耗时——检索按关键词做包含匹配、逐条比对，没有专门做量级测试]
