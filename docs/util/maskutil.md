# maskutil — 脱敏统一入口：命令、环境变量与字符串值

> `pykunlun.util.maskutil` 是脱敏的门面模块：字符串值、命令行参数、环境变量字典统一走
> `mask()` 一个入口自动脱敏，注册表可增删策略。它自带模块级默认管理器 `mask_manager`，
> 不实例化就能用顶层函数。

## 模块概述

| 名称 | 干什么 |
|------|--------|
| `mask()` | 统一脱敏入口：按值的内容自动挑策略 |
| `mask_by_name()` | 按策略名显式脱敏，跳过自动探测 |
| `register_masker()` / `unregister_masker()` / `get_masker()` / `has_masker()` / `get_masker_names()` | 管理默认管理器的策略注册表 |
| `mask_manager` | 模块级默认管理器（`MaskManager` 实例），顶层函数都转发到它 |
| `CommandPasswordMasker` | 命令行密码参数脱敏策略（`Masker[list[str]]`） |
| `EnvMasker` | 环境变量脱敏策略（`Masker[dict[str, str]]`） |

分工：

- 6 个内置数据脱敏器（`phone`、`idcard`、`bankcard`、`email`、`name`、`default`）和抽象基类
  `Masker`、编排器 `MaskManager` 定义在 `pykunlun.data.mask`，各自认领什么、保留哪几位，
  见 [data 篇的六个内置脱敏器](../data/README.md#六个内置脱敏器)；本篇不复述。
- 自己写一个脱敏器（`Masker` 子类，实现 `support`、`apply` 两个钩子方法）见
  [data 篇的扩展机制](../data/README.md#扩展机制)；写好后用本篇的 `register_masker` 注册。
- 打日志前脱敏命令和环境变量的 `cmdutil.log_command`，内部就是用本模块，
  见 [util 篇的 cmdutil](./README.md#命令与环境变量脱敏打印cmdutil)。

导入：`from pykunlun.util import maskutil`。两个策略类在包顶层也有转发，
`from pykunlun.util import CommandPasswordMasker, EnvMasker` 同样可用。

## 快速上手

```python
from pykunlun.util import maskutil

maskutil.mask("13812345678")                       # '138****5678' —— 认出手机号
maskutil.mask(["mysqldump", "-psecret", "db"])     # ['mysqldump', '-p***', 'db'] —— 命令里的密码参数
maskutil.mask({"PGPASSWORD": "pw", "FOO": "bar"})  # {'PGPASSWORD': '***', 'FOO': 'bar'} —— 敏感环境变量
maskutil.mask("any unrecognized string")           # '***' —— 认不出的字符串整体屏蔽
```

## 统一脱敏入口

### 自动探测 mask

给一个值，按优先级从大到小逐个问各策略"这个归你吗"，第一个认领的就地脱敏。
字符串、命令列表、环境变量字典三类值各走各的路：

```python
from pykunlun.util import maskutil

maskutil.mask("13812345678")         # '138****5678' —— 字符串走数据脱敏器
maskutil.mask("user@example.com")    # 'u****@example.com'
maskutil.mask("张三")                 # '张*'
maskutil.mask("123456789012345678")  # '123456********5678' —— 18 位数字按身份证脱敏（优先级高于银行卡）
maskutil.mask("no idea")             # '***' —— 都不认识，default 策略兜底
maskutil.mask(["mysqldump", "-psecret", "db"])      # ['mysqldump', '-p***', 'db'] —— 列表走命令脱敏
maskutil.mask({"PGPASSWORD": "pw", "FOO": "bar"})   # {'PGPASSWORD': '***', 'FOO': 'bar'} —— 字典走环境变量脱敏
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `value` | Any | 是 | - | 待脱敏的值：字符串、命令列表（`list[str]`）、环境变量字典（`dict[str, str]`），或其他任意类型 |

返回脱敏后的值。边界行为：

- 未被任何策略认领的值**原样返回**，不报错：数字、`None`、空列表、不含敏感键的环境变量字典都是这条路。
- 空字符串和认不出的字符串由 `default` 策略兜底成 `'***'`。
- 传进来的对象不被修改：命令返回新列表，环境变量返回新字典，字符串本身不可变。
- 数据脱敏器的识别规则和优先级消歧（18 位数字按身份证）见
  [data 篇的自动探测与按名脱敏](../data/README.md#自动探测与按名脱敏)。

### 按名指定 mask_by_name

明确知道字段类型时，跳过探测直接用指定策略处理：

```python
from pykunlun.util import maskutil

maskutil.mask_by_name("phone", "13812345678")                       # '138****5678'
maskutil.mask_by_name("default", "secret")                          # '***'
maskutil.mask_by_name("cmd_password", ["mysqldump", "-psecret"])    # ['mysqldump', '-p***']
maskutil.mask_by_name("env", {"PGPASSWORD": "pw"})                  # {'PGPASSWORD': '***'}
maskutil.mask_by_name("phone", "abc")                               # 'abc' —— 不走探测，形态不对由策略自己接
maskutil.mask_by_name("nope", "x")                                  # KeyError —— 策略名没注册
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `name` | str | 是 | - | 策略名：数据策略 `phone` / `idcard` / `bankcard` / `email` / `name` / `default`，工具策略 `cmd_password` / `env` |
| `value` | Any | 是 | - | 待脱敏的值，类型应与该策略声明的一致 |

返回脱敏后的值。值形态与策略不匹配时的表现（保首尾的策略原样返回、邮箱降级整体屏蔽）见
[data 篇的六个内置脱敏器](../data/README.md#六个内置脱敏器)。

## 命令行密码脱敏（CommandPasswordMasker）

把命令（参数列表）里携带密码的参数替换成占位符。两类写法认法不同：

- **长形式** `--password=SECRET`：跨工具通用，**始终**屏蔽，工具名是什么都无所谓；
- **紧凑短形式** `-pSECRET`：按命令首段识别的工具名查表，命中才屏蔽——`-p` 在不同工具里
  含义不同（mysqldump 是密码、psql 是端口），一刀切会误伤端口参数。

内置登记了确认用紧凑短形式传密码的 4 个工具：

| 工具名 | 认的短标志 |
|--------|-----------|
| `mysqldump` / `mysql` / `mariadb-dump` / `mariadb` | `-p` |

工具名识别前先规范化：取 basename、去 `.exe` 后缀、转小写，所以完整路径、带 `.exe`、
全大写的命令首段都认得出。

```python
from pykunlun.util import maskutil

maskutil.mask(["mysqldump", "-uroot", "-psecret", "db"])    # ['mysqldump', '-uroot', '-p***', 'db']
maskutil.mask(["mysqldump", "--password=secret", "db"])     # ['mysqldump', '--password=***', 'db']
maskutil.mask(["weirdtool", "--password=p"])                # ['weirdtool', '--password=***'] —— 长形式不看工具名
maskutil.mask(["pg_dump", "-p5432", "db"])                  # ['pg_dump', '-p5432', 'db'] —— pg 的 -p 是端口，不屏蔽
maskutil.mask(["mytool", "-psecret"])                       # ['mytool', '-psecret'] —— 没登记的工具，短形式不动
maskutil.mask(["mysqldump", "-p", "db"])                    # ['mysqldump', '-p', 'db'] —— 裸标志没带值，不动
maskutil.mask(["/usr/bin/mysqldump.exe", "-psecret"])       # ['/usr/bin/mysqldump.exe', '-p***'] —— 路径与 .exe 都规范化
```

构造参数：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `name` | str | 否 | `"cmd_password"` | 策略名 |
| `priority` | int | 否 | `300` | 优先级，高于所有数据脱敏器，命令列表在自动探测时优先被认领 |
| `mask_placeholder` | str \| None | 否 | `None` | 单字符占位符，默认 `'*'`；屏蔽值是它重复 3 次（`'***'`） |

没有密码参数的命令（空列表、普通参数列表）不会被认领，走 `mask()` 时原样返回。
同一工具登记了互为前缀的多个短标志时取最长命中。

### 扩展短标志与前缀

内置表没覆盖的工具（某 CLI 用 `-W<密码>` 传密码）用 `register_flag` 登记，
非 `--password=` 形态的长前缀用 `register_password_prefix` 追加：

```python
from pykunlun.util import CommandPasswordMasker

m = CommandPasswordMasker()                      # 自己的实例，不影响默认注册表里的那个
m.register_flag("mytool", {"-W"})                # 登记紧凑短标志；重复登记覆盖旧值
m.apply(["mytool", "-Wsecret"])                  # ['mytool', '-W***']
m.register_flag("mytool", set())                 # 传空集合等价于取消登记
m.apply(["mytool", "-Wsecret"])                  # ['mytool', '-Wsecret']
m.register_password_prefix("--passwd=")          # 追加长形式前缀，跨工具通用
m.apply(["anytool", "--passwd=secret"])          # ['anytool', '--passwd=***']

m.register_flag("custom-cli", {"-p", "-pw"})
m.apply(["custom-cli", "-pwsecret"])             # ['custom-cli', '-pw***'] —— 互为前缀的标志取最长命中
m.apply(["custom-cli", "-psecret"])              # ['custom-cli', '-p***']
```

默认注册表里的那个实例同样可改：`maskutil.get_masker("cmd_password")` 取出来再调这两个方法。
改的是共享实例，全局生效，见[已知坑与版本兼容](#已知坑与版本兼容)。

## 环境变量脱敏（EnvMasker）

敏感键的值替换为占位符，其余键原样保留，返回新字典；键名匹配大小写不敏感。
内置敏感键 3 个：`PGPASSWORD`、`MYSQL_PWD`、`PGPASSFILE`。

```python
from pykunlun.util import maskutil

maskutil.mask({"PGPASSWORD": "pw", "MYSQL_PWD": "x", "PGPASSFILE": "f", "LC_ALL": "C"})
# {'PGPASSWORD': '***', 'MYSQL_PWD': '***', 'PGPASSFILE': '***', 'LC_ALL': 'C'}
maskutil.mask({"pgpassword": "pw"})    # {'pgpassword': '***'} —— 键名大小写不敏感
maskutil.mask({"FOO": "bar"})          # {'FOO': 'bar'} —— 没有敏感键，原样返回
```

构造参数：

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `name` | str | 否 | `"env"` | 策略名 |
| `priority` | int | 否 | `300` | 优先级，与 `CommandPasswordMasker` 同级；二者按值类型（dict / list）互不冲突 |
| `sensitive_keys` | Iterable[str] \| None | 否 | `None` | 视为敏感的键名集合；`None` 用内置三个键。**构造时整体替换**，不叠加默认键 |
| `mask_placeholder` | str \| None | 否 | `None` | 单字符占位符，默认 `'*'` |

追加敏感键用 `register_sensitive_key`（大小写不敏感，重复登记自动去重）：

```python
from pykunlun.util import EnvMasker

m = EnvMasker(sensitive_keys=("token",))      # 构造时整体替换默认敏感键
m.apply({"TOKEN": "x", "PGPASSWORD": "pw"})   # {'TOKEN': '***', 'PGPASSWORD': 'pw'} —— 默认键不再生效

m = EnvMasker(mask_placeholder="?")
m.apply({"PGPASSWORD": "x"})                  # {'PGPASSWORD': '???'}

m = EnvMasker()
m.register_sensitive_key("TOKEN", "API_KEY")  # 追加，默认键保留
m.apply({"TOKEN": "t", "API_KEY": "k", "FOO": "f"})   # {'TOKEN': '***', 'API_KEY': '***', 'FOO': 'f'}
```

## 管理策略注册表

注册表函数全部转发到模块级默认管理器 `mask_manager`。模块加载时就注册了 8 个策略：
6 个数据策略加本模块的两个工具策略。注册表读写加锁，脱敏的探测与执行在锁外，
策略内部可以放心再调管理器；多线程可以同时调用全部函数。

| 函数 | 返回 | 说明 |
|------|------|------|
| `register_masker(masker)` | 被覆盖的旧策略或 `None` | 按策略的 `name` 存放，覆盖同名 |
| `unregister_masker(name)` | 被移除的策略或 `None` | 本来就不存在返回 `None` |
| `get_masker(name)` | 策略实例或 `None` | 取实例，不执行脱敏；改扩展配置用 |
| `has_masker(name)` | bool | 策略是否已注册 |
| `get_masker_names(name_pattern=None)` | list[str] | 通配符模式（`*` / `?`）；`None` 返回全部，按名称升序 |

```python
from pykunlun.data import EmailMasker
from pykunlun.util import maskutil

old = maskutil.register_masker(EmailMasker(mask_placeholder="#"))   # 覆盖同名 'email'，返回旧实例
old.apply("user@example.com")        # 'u****@example.com' —— 被换下来的旧实例
maskutil.mask("user@example.com")    # 'u####@example.com' —— 占位符已换成 #
maskutil.register_masker(old)        # 注册回默认实例，注册表恢复原样

phone = maskutil.unregister_masker("phone")    # 返回被移除的策略实例
maskutil.mask("13812345678")                   # '***' —— phone 不在了，落到 default 兜底
maskutil.register_masker(phone)                # 注册回去
maskutil.mask("13812345678")                   # '138****5678'
maskutil.has_masker("phone")                   # True
maskutil.get_masker_names()                    # ['bankcard', 'cmd_password', 'default', 'email', 'env', 'idcard', 'name', 'phone']
maskutil.get_masker_names("?????")             # ['email', 'phone'] —— ? 恰好匹配一个字符
```

### 换成自己的实例

顶层函数固定转发到模块级 `mask_manager`，调用时不支持指定别的实例。两种替代做法：

1. **注册进共享实例**：`maskutil.register_masker(你的策略)`，所有走 `maskutil.mask()` 的
   代码立即认得它；用完 `unregister_masker` 撤掉。
2. **完全隔离**：自己 `MaskManager()`，用管理器自己的方法。新建的管理器自带 6 个数据策略，
   **不含** `cmd_password`、`env` 两个工具策略（它们是本模块加载时注册到默认管理器的），
   需要就自己注册：

```python
from pykunlun.data import MaskManager
from pykunlun.util import CommandPasswordMasker, EnvMasker

manager = MaskManager()                      # 自带 6 个数据策略
manager.get_masker_names()                   # ['bankcard', 'default', 'email', 'idcard', 'name', 'phone']
manager.register_masker(CommandPasswordMasker())
manager.register_masker(EnvMasker())
manager.mask(["mysqldump", "-psecret"])      # ['mysqldump', '-p***'] —— 自己的实例也能处理命令
```

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| `mask("mysqldump -psecret")` 得 `'***'`，整条命令没了 | 命令要传**列表**；整串是普通字符串，被 default 兜底屏蔽 | 传 `["mysqldump", "-psecret"]` |
| `mask({"FOO": "bar"})` 原样返回，没脱敏 | env 策略只认领确含敏感键的字典，没有敏感键就让出 | 确知要脱敏就 `mask_by_name("env", {...})`，它跳过探测直接处理 |
| `get_masker("cmd_password").register_flag(...)` 之后，其他模块的命令也被屏蔽了 | 改的是模块级共享实例，注册表全局生效 | 用完取消登记（`register_flag(tool, set())`）；或自己建 `MaskManager` 隔离 |
| `register_password_prefix` 加过的长形式前缀撤不掉 | 该方法只追加，没有对应的注销方法 | 记录加过哪些前缀；需要可撤就换自己的 `CommandPasswordMasker` 实例 |
| `mask("123456789012345678")` 被脱成身份证样式 | 18 位纯数字同时匹配身份证（优先级 200）与银行卡（100），身份证先认领 | 确知是卡号用 `mask_by_name("bankcard", ...)`；详见 [data 篇坑表](../data/README.md#已知坑与版本兼容) |
| 注销 `default` 后所有认不出的字符串原样返回 | 兜底策略被移除后字符串无人认领 | 不想要兜底不要注销 `default`；详见 [data 篇坑表](../data/README.md#已知坑与版本兼容) |

| 组件 | 要求 | 说明 |
|------|------|------|
| Python | ≥ 3.10 | |
| 依赖 | 无第三方依赖 | 依赖本库 `data.mask` |
| 平台 | 无差异 | 纯字符串与内存操作 |
| 线程 | 可并发 | 注册表读写加锁，脱敏探测与执行在锁外 |

## 完整示例

应用把要执行的备份命令和环境变量打进日志前，先统一脱敏：

```python
from pykunlun.util import maskutil

# 一条 mysqldump 备份命令：短形式与长形式的密码参数都屏蔽
cmd = ["mysqldump", "-uroot", "-pS3cret", "--password=TopSecret", "mydb"]
maskutil.mask(cmd)    # ['mysqldump', '-uroot', '-p***', '--password=***', 'mydb']
cmd                   # ['mysqldump', '-uroot', '-pS3cret', '--password=TopSecret', 'mydb'] —— 原列表不动

# 子进程要用的环境变量：敏感键的值屏蔽，其余原样
env = {"PGPASSWORD": "S3cret", "MYSQL_PWD": "TopSecret", "LC_ALL": "C"}
maskutil.mask(env)    # {'PGPASSWORD': '***', 'MYSQL_PWD': '***', 'LC_ALL': 'C'}

# 报文里的零散字段：自动认类型逐个脱敏，认不出的整体屏蔽
record = {"phone": "13812345678", "email": "user@example.com", "note": "工单已受理"}
{key: maskutil.mask(value) for key, value in record.items()}
# {'phone': '138****5678', 'email': 'u****@example.com', 'note': '***'}
```
