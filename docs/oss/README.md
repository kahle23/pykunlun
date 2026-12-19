# oss — 对象存储：本地目录与云上存储共用一套 API

> `pykunlun.oss` 提供对象存储的门面抽象：`OssClient` 定一套统一的读写删列举 API，
> `OssCfg` 装访问配置，`OssManager` 按名字管理多个客户端实例，`ObjectStat` 是统一的元信息载体。
> "Oss"取自 Object Storage Service 的缩写，这里是对象存储的中性叫法，不特指阿里云 OSS：
> 阿里云 OSS、AWS S3、腾讯云 COS 都是这个抽象之下的一种实现。本库自带本地目录实现
> `LocalOssClient`，零第三方依赖；阿里云等云上实现由上层包 baibao 提供。

## 模块概述

| 名称 | 干什么 |
|------|--------|
| `OssCfg` | 访问配置，纯数据容器。字段分两层：通用连接字段加 `storage_options` 实现特异化参数 |
| `OssClient` | 客户端抽象基类。键规范化、桶解析、只读拦截、编解码等公共逻辑在基类，与存储相关的读写删列举拷贝是子类钩子 |
| `LocalOssClient` | 内置实现：把一个本地目录当对象存储用，桶映射为根目录下的子目录。本地开发和单测用它替代云端存储 |
| `OssManager` | 客户端管理器：按存储类型注册实现类，按名字管理客户端实例，操作可按名转发 |
| `ObjectStat` | 对象元信息：大小、修改时间、content_type、用户自定义元数据等 |

五个名字都从包顶层导入：`from pykunlun.oss import LocalOssClient, ObjectStat, OssCfg, OssClient, OssManager`。

分工：管理器的注册、按名取用、配置加载器等通用用法在 [registry](../registry/README.md)；键的规范化用的是
[util](../util/README.md) 的 pathutil 路径工具（详见 [pathutil](../util/pathutil.md)）。不带"对象"概念的
本地文件操作（复制目录、删目录等）也归 pathutil 一篇的 fileutil 管，本包只管按键存取。

## 快速上手

```python
import tempfile

from pykunlun.oss import LocalOssClient, OssCfg

client = LocalOssClient(OssCfg(bucket="demo", storage_options={"base_dir": tempfile.mkdtemp()}))
client.put_object("reports/2026/a.txt", "hello")            # 写入对象，父目录自动创建
client.get_object_text("reports/2026/a.txt")                # 'hello'
client.list_keys("reports/")                                # ['reports/2026/a.txt']
client.stat("reports/2026/a.txt").size                      # 5
client.download_file("reports/2026/a.txt", "a-copy.txt")    # 下载到本地文件
client.delete_object("reports/2026/a.txt")                  # 删除，键不存在也静默成功
client.exists("reports/2026/a.txt")                         # False
```

三步：`OssCfg` 给一个根目录，`LocalOssClient` 建客户端，然后按键读写。下面的示例都基于 `LocalOssClient`；
换成云上实现时只改 `OssCfg` 的连接字段和实现类，方法调用不变。

## 键、桶与前缀

键、桶、前缀是三个互不干扰的维度：键定位桶内的对象，桶是键的命名空间，前缀给这个客户端的所有键统一加一段。
调用方只见逻辑键，三者怎么映射到底层由各实现自己处理。

### 键

键是 `/` 分隔的 POSIX 风格相对路径（如 `a/b/c.txt`），不以 `/` 开头，不含前缀。所有方法在用键定位前都会
先规范化：反斜杠统一成 `/`、剔除 `.` 段、`..` 弹出上一段、剥尾部 `/`；空键和空白键抛 `ValueError`。
本地实现把键映射为真实文件路径，消解后仍指向存储根之外的键（如 `../x` 开头）和经符号链接外指的键
都在落盘前被拒绝（抛 `ValueError`），对象不会写到存储根目录之外。

```python
import tempfile

from pykunlun.oss import LocalOssClient, OssCfg

client = LocalOssClient(OssCfg(bucket="demo", storage_options={"base_dir": tempfile.mkdtemp()}))

client.put_object("a\\b/./c/../d.txt", "v")          # 反斜杠转 /、剔除 . 段、.. 弹出上一段
client.get_object_text("a/b/d.txt")                  # 'v' —— 与规范化后的键指向同一对象
client.put_object("dir/../b.txt", "x")
client.exists("b.txt")                               # True —— dir/../b.txt 与 b.txt 是同一个键
client.put_object("/sub/k.txt", "abs")               # 以 / 开头的键也会落在存储根之内
client.get_object_text("sub/k.txt")                  # 'abs'
client.put_object("", "v")                           # ValueError —— 空键拒绝
client.put_object("../outside.txt", "b")             # ValueError —— 消解后仍指向存储根之外的键拒绝
```

### 桶

一切操作都发生在某个桶上。桶名按固定顺序解析：调用显式传 `bucket` 优先，缺省回退 `OssCfg.bucket`
默认桶，两者都缺时该次调用抛 `ValueError`；空白串视同未传。桶不进入键——同一个键在不同桶里互不可见。
本地实现把桶映射为 `base_dir` 下的同名子目录，一个根目录可以装多个桶。

```python
import tempfile

from pykunlun.oss import LocalOssClient, OssCfg

client = LocalOssClient(OssCfg(bucket="main", storage_options={"base_dir": tempfile.mkdtemp()}))
client.put_object("k.txt", "main 桶")
client.put_object("k.txt", "tmp 桶", bucket="tmp")   # 显式桶优先于配置默认桶
client.get_object_text("k.txt")                      # 'main 桶'
client.get_object_text("k.txt", bucket="tmp")        # 'tmp 桶'
client.list_keys(bucket="tmp")                       # ['k.txt'] —— 桶之间互相隔离

loose = LocalOssClient(OssCfg(storage_options={"base_dir": tempfile.mkdtemp()}))
loose.put_object("k.txt", "v")                       # ValueError —— 入参与配置默认桶都缺
```

### 全局前缀 prefix

`OssCfg.prefix` 给这个客户端的所有键统一加一段前缀，用来做"子目录"式隔离（如按租户分目录）。
规范化后自动以 `/` 结尾，写 `"tenant-a"` 和 `"tenant-a/"` 等价。前缀对调用方透明：写入的键底层自动拼上
前缀，列举结果自动剥掉前缀，调用方写什么键、读什么键，前后一致。

```python
import tempfile

from pykunlun.oss import LocalOssClient, OssCfg

base = tempfile.mkdtemp()
plain = LocalOssClient(OssCfg(bucket="demo", storage_options={"base_dir": base}))
tenant = LocalOssClient(OssCfg(bucket="demo", storage_options={"base_dir": base}, prefix="tenant-a"))

tenant.put_object("a.txt", "pfx")                    # 底层写到 demo 桶的 tenant-a/ 下，调用方不见前缀
plain.list_keys()                                    # ['tenant-a/a.txt'] —— 无前缀的客户端看到物理键
tenant.list_keys()                                   # ['a.txt'] —— 有前缀的客户端看到剥掉前缀的键
tenant.get_object_text("a.txt")                      # 'pfx'
```

## 写对象

签名先列在一起，默认值照抄代码。所有方法都有 `bucket` 入参，解析规则见上面的"桶"一节，不再逐个重复；
`cfg.read_only=True` 时本节所有方法都抛 `PermissionError`。

| 方法 | 签名 | 干什么 |
|------|------|--------|
| `put_object` | `(key, data, content_type=None, metadata=None, bucket=None)` | 写入或覆盖一个对象 |
| `upload_file` | `(key, local_path, content_type=None, metadata=None, bucket=None)` | 上传本地文件为对象 |
| `copy_object` | `(src_key, dst_key, bucket=None, dst_bucket=None)` | 复制对象，支持跨桶 |
| `move_object` | `(src_key, dst_key, bucket=None, dst_bucket=None)` | 移动对象，支持跨桶 |
| `delete_object` | `(key, bucket=None)` | 删除对象，幂等 |

### 写入与覆盖 put_object

写入是覆盖式：同键再写一次，旧内容被替换。`data` 传 `str` 按 UTF-8 编码，传 `bytes` 原样写入。
`metadata` 是用户自定义元数据，键为裸键名（不带云厂商前缀，云端实现内部翻译），值约定为字符串；
覆盖写时未指定元数据，旧元数据一并清除——元数据跟着内容走覆盖式语义。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `key` | str | 是 | - | 逻辑键 |
| `data` | bytes \| str | 是 | - | 对象内容；`str` 按 UTF-8 编码 |
| `content_type` | str \| None | 否 | `None` | MIME 类型（如 `image/png`）；`None` 表示不指定 |
| `metadata` | dict[str, str] \| None | 否 | `None` | 用户自定义元数据，裸键名；`None` 表示不指定 |
| `bucket` | str \| None | 否 | `None` | 桶名，省略用配置默认桶 |

```python
import tempfile

from pykunlun.oss import LocalOssClient, OssCfg

client = LocalOssClient(OssCfg(bucket="demo", storage_options={"base_dir": tempfile.mkdtemp()}))
client.put_object("t/hello.txt", "你好")                    # str 按 UTF-8 编码写入
client.get_object("t/hello.txt")                            # b'\xe4\xbd\xa0\xe5\xa5\xbd'
client.put_object("t/m.bin", b"\x00\x01\xff")               # bytes 原样写入
client.put_object("t/m.bin", b"new")                        # 同键覆盖写
client.get_object("t/m.bin")                                # b'new'

client.put_object("m/a.txt", "v", content_type="text/plain", metadata={"author": "张三"})
client.stat("m/a.txt").content_type                         # 'text/plain'
client.stat("m/a.txt").metadata                             # {'author': '张三'}
client.put_object("m/a.txt", "v2")                          # 覆盖写未指定元数据，旧元数据一并清除
client.stat("m/a.txt").metadata                             # None
```

异常：键非法或未指定桶抛 `ValueError`；只读配置抛 `PermissionError`。本地实现写对象时自动创建父目录；
`*.meta.json` 是本地实现承载元数据的保留键，自己的对象别用这个后缀命名，见坑表。

### 上传本地文件 upload_file

把一个本地文件传成对象，内容和 `put_object` 一样是覆盖式。`content_type` 省略时按源文件扩展名经标准库
`mimetypes` 推导（`.txt` 得 `text/plain`），未知扩展名推导不出、保持 `None`。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `key` | str | 是 | - | 逻辑键 |
| `local_path` | str | 是 | - | 本地源文件路径 |
| `content_type` | str \| None | 否 | `None` | MIME 类型；省略按扩展名推导 |
| `metadata` | dict[str, str] \| None | 否 | `None` | 同 `put_object` |
| `bucket` | str \| None | 否 | `None` | 桶名，省略用配置默认桶 |

```python
import tempfile
from pathlib import Path

from pykunlun.oss import LocalOssClient, OssCfg

client = LocalOssClient(OssCfg(bucket="demo", storage_options={"base_dir": tempfile.mkdtemp()}))
Path("note.txt").write_text("hello", encoding="utf-8")

client.upload_file("docs/note.txt", "note.txt")             # content_type 省略，按扩展名推导
client.stat("docs/note.txt").content_type                   # 'text/plain'
Path("raw.noext").write_text("hello", encoding="utf-8")
client.upload_file("docs/raw.noext", "raw.noext")
client.stat("docs/raw.noext").content_type                  # None —— 未知扩展名推导不出
client.upload_file("docs/raw.txt", "note.txt", content_type="application/custom")
client.stat("docs/raw.txt").content_type                    # 'application/custom' —— 显式指定优先
client.upload_file("docs/none.txt", "missing.txt")          # FileNotFoundError —— 本地源文件不存在
```

### 复制与移动 copy_object / move_object

复制在存储端完成，内容不经过调用方内存，目标覆盖式：目标原有的内容与元数据都按源对象整组替换。
`dst_bucket` 省略时回退源桶（同桶复制），显式传则源、目标各自寻址，可以跨桶。复制和移动都会把
源对象的元数据带过去。移动默认是复制加删除源，同一次移动没有原子性保证。源对象不存在抛
`FileNotFoundError`。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `src_key` | str | 是 | - | 源逻辑键 |
| `dst_key` | str | 是 | - | 目标逻辑键（覆盖式） |
| `bucket` | str \| None | 否 | `None` | 源桶名，省略用配置默认桶 |
| `dst_bucket` | str \| None | 否 | `None` | 目标桶名；省略回退 `bucket`（同桶） |

```python
import tempfile

from pykunlun.oss import LocalOssClient, OssCfg

client = LocalOssClient(OssCfg(bucket="demo", storage_options={"base_dir": tempfile.mkdtemp()}))
client.put_object("m/src.txt", "v", content_type="text/plain", metadata={"author": "张三"})

client.copy_object("m/src.txt", "m/copy.txt")
client.stat("m/copy.txt").metadata                          # {'author': '张三'} —— 复制保留元数据
client.move_object("m/src.txt", "m/moved.txt")
client.exists("m/src.txt")                                  # False —— 移动后源对象没了
client.stat("m/moved.txt").metadata                         # {'author': '张三'}

client.put_object("x/src.txt", "data", bucket="from")
client.copy_object("x/src.txt", "y/dst.txt", bucket="from", dst_bucket="to")
client.get_object_text("y/dst.txt", bucket="to")            # 'data' —— 跨桶复制，源桶不受影响

client.copy_object("no/such", "y/any.txt")                  # FileNotFoundError —— 源对象不存在
```

### 删除 delete_object

删除是幂等的：键不存在时静默成功，不抛异常，重复删同一个键是安全的。删除也是写操作，
只读配置下同样被拒绝。

```python
import tempfile

from pykunlun.oss import LocalOssClient, OssCfg

client = LocalOssClient(OssCfg(bucket="demo", storage_options={"base_dir": tempfile.mkdtemp()}))
client.put_object("gone.txt", "x")
client.delete_object("gone.txt")                            # None
client.delete_object("gone.txt")                            # None —— 键已不存在，静默成功
client.exists("gone.txt")                                   # False
```

## 读对象与探测

| 方法 | 签名 | 返回 |
|------|------|------|
| `get_object` | `(key, bucket=None)` | `bytes`，对象内容 |
| `get_object_text` | `(key, encoding="utf-8", bucket=None)` | `str`，解码后的文本 |
| `exists` | `(key, bucket=None)` | `bool` |
| `stat` | `(key, bucket=None)` | `ObjectStat` 或 `None` |
| `list_objects` | `(prefix="", delimiter=None, bucket=None)` | `list[ObjectStat]` |
| `list_keys` | `(prefix="", delimiter=None, bucket=None)` | `list[str]` |
| `download_file` | `(key, local_path, bucket=None)` | `None` |
| `presigned_url` | `(key, expires=3600, bucket=None)` | `str`，可直接访问对象的地址 |

### 取内容 get_object / get_object_text

`get_object` 返回内容字节；`get_object_text` 在它之上按 `encoding` 解码，默认 UTF-8。
键不存在时两者都抛 `FileNotFoundError`；内容与指定编码不符抛 `UnicodeDecodeError`。

```python
import tempfile

from pykunlun.oss import LocalOssClient, OssCfg

client = LocalOssClient(OssCfg(bucket="demo", storage_options={"base_dir": tempfile.mkdtemp()}))
client.put_object("gbk.txt", "中文".encode("gbk"))          # 先以 GBK 字节写入一段内容

client.get_object_text("gbk.txt", encoding="gbk")           # '中文'
client.get_object_text("gbk.txt")                           # UnicodeDecodeError —— 内容不是 UTF-8
client.get_object("no/such/key")                            # FileNotFoundError —— 键不存在
```

### 判断存在与元信息 exists / stat

`exists` 返回真假；`stat` 返回元信息，键不存在返回 `None` 而不是抛异常——这是它和 `get_object`
的分工：读内容用 `FileNotFoundError` 语义，探测用 `None` 语义。

| 字段 | 类型 | 说明 |
|------|------|------|
| `key` | str | 对象键（逻辑键，不含 `cfg.prefix`） |
| `size` | int | 字节数；获取不到为 -1 |
| `last_modified` | datetime \| None | 最后修改时间（本地时区的 naive datetime）；获取不到为 `None` |
| `etag` | str \| None | 内容标识（云端 ETag）；本地实现没有这个概念，恒为 `None` |
| `content_type` | str \| None | MIME 类型；写入时未指定且无法推导为 `None`；列举结果恒为 `None` |
| `metadata` | dict[str, str] \| None | 写入时传的用户自定义元数据原样读回；列举结果恒为 `None` |
| `extra` | dict[str, Any] | 实现特有信息（如 S3 家族的 `version_id`）；本地实现为空 dict。调用方核心逻辑不要依赖它的键做分支 |

```python
import tempfile

from pykunlun.oss import LocalOssClient, OssCfg

client = LocalOssClient(OssCfg(bucket="demo", storage_options={"base_dir": tempfile.mkdtemp()}))
client.put_object("docs/a.txt", "a")

client.exists("docs/a.txt")                                 # True
client.exists("docs/missing.txt")                           # False
st = client.stat("docs/a.txt")
st.key                                                      # 'docs/a.txt'
st.size                                                     # 1
st.etag                                                     # None —— 本地实现没有 etag
st.extra                                                    # {}
st.last_modified                                            # 最后修改时间（naive datetime，具体值随写入时间）
client.stat("docs/missing.txt")                             # None —— 不存在返回 None，不抛异常
```

### 列举 list_objects / list_keys

按前缀列出对象，`prefix=""` 列全部；顺序由实现决定，要稳定顺序就自己排序。`list_keys` 是
`list_objects` 的轻量版，只返回键。列举结果里的 `content_type` 和 `metadata` 恒为 `None`——
云端列举接口不返回元数据，本地实现保持同一约定；要元数据就对单个对象调 `stat`。

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `prefix` | str | 否 | `""` | 逻辑键前缀，空串表示全部 |
| `delimiter` | str \| None | 否 | `None` | 分隔符，用于只列举"目录"一层；本地实现不支持，直接忽略（见坑表） |
| `bucket` | str \| None | 否 | `None` | 桶名，省略用配置默认桶 |

```python
import tempfile

from pykunlun.oss import LocalOssClient, OssCfg

client = LocalOssClient(OssCfg(bucket="demo", storage_options={"base_dir": tempfile.mkdtemp()}))
client.put_object("docs/a.txt", "a")
client.put_object("docs/sub/b.txt", "b")
client.put_object("imgs/c.png", b"c")

sorted(client.list_keys())                                  # ['docs/a.txt', 'docs/sub/b.txt', 'imgs/c.png']
client.list_keys("docs/")                                   # ['docs/a.txt', 'docs/sub/b.txt']
client.list_keys("docs/sub/")                               # ['docs/sub/b.txt']

client.put_object("m/a.txt", "v", content_type="text/plain", metadata={"author": "张三"})
client.list_objects("m/")[0].content_type                   # None —— 列举不返回元数据
client.list_objects("m/")[0].metadata                       # None
client.stat("m/a.txt").metadata                             # {'author': '张三'} —— 单个对象用 stat 读
```

### 下载与临时地址 download_file / presigned_url

`download_file` 把对象落到本地文件，目标父目录自动创建；它先取流再建目录，键不存在时抛
`FileNotFoundError`，目标目录和文件都不会产生。`presigned_url` 生成临时访问地址：云上实现返回
带签名的 URL（`expires` 是有效期秒数）；本地实现没有签名语义，返回可直接打开的 `file://` URI，
`expires` 不生效；实现不支持时抛 `NotImplementedError`。

```python
import tempfile

from pykunlun.oss import LocalOssClient, OssCfg

client = LocalOssClient(OssCfg(bucket="demo", storage_options={"base_dir": tempfile.mkdtemp()}))
client.put_object("big.bin", b"\x00" * 10)

client.download_file("big.bin", "out/big.bin")              # None —— 目标父目录 out/ 自动创建
client.download_file("missing", "out/x.bin")                # FileNotFoundError —— 目标目录不会创建
client.presigned_url("big.bin").startswith("file://")       # True —— 本地实现返回 file:// URI
```

## 配置与注册

### OssCfg 字段

`OssCfg` 是纯数据容器，自己不做校验；哪些字段必填由各实现在构造客户端时校验并补默认值。
下表"必填"列是对内置的本地实现说的——本地实现只要求 `storage_options` 里的 `base_dir`，
其余字段它都不读。云端实现通常要求 `region`/`endpoint` 至少一个，另需访问密钥，具体由 baibao 的实现类校验。

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `oss_type` | str \| None | 否 | `None` | 存储类型标识（`local`、`aliyun`…）。直接构造客户端时缺省由实现类推导并写回；经管理器传配置注册实例时必须显式写，见坑表 |
| `bucket` | str \| None | 否 | `None` | 默认存储桶。各方法 `bucket` 入参缺省时回退它 |
| `region` | str \| None | 否 | `None` | 云端地域（如 `cn-hangzhou`）；缺 `endpoint` 时由它推导服务地址 |
| `endpoint` | str \| None | 否 | `None` | 云端服务地址；与 `region` 至少给一个，同给时 `endpoint` 优先 |
| `access_key_id` | str \| None | 否 | `None` | 云端访问密钥 ID |
| `access_key_secret` | str \| None | 否 | `None` | 云端访问密钥 Secret |
| `security_token` | str \| None | 否 | `None` | STS 临时凭证；提供时按临时鉴权访问 |
| `prefix` | str \| None | 否 | `None` | 全局键前缀，用法见上面的"全局前缀"一节 |
| `read_only` | bool | 否 | `False` | `True` 时所有写操作（含删除、复制、移动）抛 `PermissionError` |
| `storage_options` | dict[str, Any] | 否 | `{}` | 实现特异化参数，见下节 |

通用字段和 `storage_options` 为什么要分两层：region、endpoint、密钥这一组是 S3 协议的连接身份，
AWS S3、阿里云 OSS、腾讯云 COS、MinIO 都认同一套语义；`storage_options` 装只被某一个实现消费的参数，
键名由各实现类以 `EXT_*` 类常量声明。本地实现的键是 `base_dir`（常量 `LocalOssClient.EXT_BASE_DIR`），
也是它唯一的必填项。

构造客户端时配置会被就地补全：`oss_type` 缺省写回实现类的类型，`base_dir` 的相对路径按构造时的
当前工作目录转成绝对路径写回。之后改工作目录不影响行为；要换根目录就重新构造一个客户端。
`client.cfg` 构造后不可替换，运行时改配置请重新构造（赋值抛 `AttributeError`）。

```python
import os
import tempfile

from pykunlun.oss import LocalOssClient, OssCfg

cfg = OssCfg(bucket="demo", storage_options={"base_dir": "oss-data"})
client = LocalOssClient(cfg)
cfg.oss_type                                                # 'local' —— 构造时由实现类写回
os.path.isabs(cfg.storage_options["base_dir"])              # True —— 相对路径构造时已转绝对
```

### 用管理器按名管理实例

`OssManager` 派生自 [registry](../registry/README.md) 的 `RegistryManager`，双层注册表的通用契约——
注册参数、`replace` 覆盖开关、实例名规则（保留原样大小写、空串落默认名 `"default"`）、报错文案、
配置加载器——都在 registry 篇的[通过管理器注册、获取、移除](../registry/README.md#通过管理器注册获取移除)一节，
这里只写 oss 自己的部分。

oss 特有的三点：

- 类型键是 `oss_type`，取自实现类的类常量，注册实现类时不用传；
- 方法名用 oss 的叫法，与基座通用方法一一对应：

| OssManager 方法 | 基座通用方法 |
|-----------------|--------------|
| `register_client_class` | `register_class` |
| `unregister_client_class` | `unregister_class` |
| `get_client_class` | `get_class` |
| `get_registered_client_types` | `get_registered_types` |
| `register_client` | `register_instance` |
| `unregister_client` | `unregister_instance` |
| `get_client` | `get_instance` |

- `register_client` 传 `OssCfg` 时按 `cfg.oss_type` 从类注册表取实现类并创建实例，此时配置还没经过
  实现类构造，`oss_type` 不会被推导，所以必须显式写；也可以直接传现成的 `OssClient` 实例。

注册之后，管理器把客户端的操作按名转发一遍，方法签名与 `OssClient` 同名方法一致，末尾多一个
`name` 参数指定实例，省略时用默认名 `"default"`：

| 分组 | 方法 |
|------|------|
| 写 | `put_object`、`upload_file`、`copy_object`、`move_object`、`delete_object` |
| 读 | `get_object`、`get_object_text`、`exists`、`stat`、`list_objects`、`list_keys`、`download_file`、`presigned_url` |
| 生命周期 | `close`——转发实例的 `close`，释放底层资源 |

```python
import tempfile

from pykunlun.oss import LocalOssClient, OssCfg, OssManager

manager = OssManager()
manager.register_client_class(LocalOssClient)               # 注册实现类，键取类自身的 oss_type
manager.get_registered_client_types()                       # ['local']

manager.register_client(
    "default",
    OssCfg(oss_type="local", bucket="demo", storage_options={"base_dir": tempfile.mkdtemp()}),
)
manager.register_client(
    "prod",
    OssCfg(oss_type="local", bucket="demo", storage_options={"base_dir": tempfile.mkdtemp()}, read_only=True),
)
manager.get_registered_names()                              # ['default', 'prod']

manager.put_object("a.txt", "hello")                        # name 省略，走默认实例
manager.put_object("a.txt", "x", name="prod")               # PermissionError —— prod 实例只读
```

## 扩展机制

接入一种新存储 = 继承 `OssClient`，写一个 `oss_type` 类常量，实现六个底层钩子。键规范化、前缀拼接
与剥除、桶三级解析、只读拦截、`str` 转 UTF-8、列举结果剥前缀、`upload_file` 的 content_type 推导
这些公共逻辑基类已经做好，子类不用管。

必须实现的六个钩子（首参都是桶名，键是已拼前缀的物理键；语义与 S3 的
PUT/GET/DELETE/HEAD/LIST/COPY 一一对应）：

| 钩子 | 签名 | 约定 |
|------|------|------|
| `_put` | `(bucket, key, data, content_type=None, metadata=None)` | 写入，覆盖式。`data` 是可 seek 的二进制流，只读取、不关闭，生命周期归调用方 |
| `_get` | `(bucket, key)` | 返回已打开、定位在起始位置的二进制流，由调用方关闭。键不存在时在钩子调用时同步抛 `FileNotFoundError`（不是首次读取流时），调用方靠这个时序保证失败时不产生目标文件 |
| `_delete` | `(bucket, key)` | 幂等，键不存在时静默成功 |
| `_head` | `(bucket, key)` | 返回 `ObjectStat` 或 `None`。这是唯一的存在性原语，`exists` 由它推导；返回的 `key` 用物理键，基类统一剥前缀 |
| `_list` | `(bucket, prefix, delimiter)` | 返回 `list[ObjectStat]`，`key` 用物理键；不支持 `delimiter` 语义的实现可忽略，按前缀扁平列举 |
| `_copy` | `(src_bucket, src_key, dst_bucket, dst_key)` | 服务端复制，内容不经过调用方内存；源对象不存在抛 `FileNotFoundError` |

按需覆盖的钩子：`_upload_file` / `_download_file`（默认把文件流式转发给 `_put` / `_get`，
不整读进内存；云实现可覆盖为分片断点续传）、`_presigned_url`（默认抛 `NotImplementedError`，
有等价"可打开地址"的实现可返回该地址）、`close`（默认空操作，持有连接池的实现应覆盖）、
`_prepare_key`（键预处理，默认按上一节规则规范化；覆写必须保持键恒等——同一个键在所有操作中
得到同一处理结果，否则读写错位）。

下面是一个能跑的最小内存实现，六个钩子全部到场：

```python
from io import BytesIO
from typing import BinaryIO

from pykunlun.oss import ObjectStat, OssCfg, OssClient


class MemoryOssClient(OssClient):
    """内存实现：演示子类必须实现的六个钩子。"""

    oss_type = "memory"

    def __init__(self, cfg: OssCfg) -> None:
        super().__init__(cfg)
        self.store: dict[str, bytes] = {}

    def _put(self, bucket: str, key: str, data: BinaryIO, content_type: str | None = None,
             metadata: dict[str, str] | None = None) -> None:
        self.store[f"{bucket}/{key}"] = data.read()

    def _get(self, bucket: str, key: str) -> BinaryIO:
        blob = self.store.get(f"{bucket}/{key}")
        if blob is None:
            raise FileNotFoundError(f"对象不存在: {key}")
        return BytesIO(blob)

    def _delete(self, bucket: str, key: str) -> None:
        self.store.pop(f"{bucket}/{key}", None)

    def _head(self, bucket: str, key: str) -> ObjectStat | None:
        blob = self.store.get(f"{bucket}/{key}")
        return None if blob is None else ObjectStat(key=key, size=len(blob))

    def _list(self, bucket: str, prefix: str, delimiter: str | None) -> list[ObjectStat]:
        head = f"{bucket}/{prefix}"
        return [ObjectStat(key=k[len(bucket) + 1:], size=len(v))
                for k, v in self.store.items() if k.startswith(head)]

    def _copy(self, src_bucket: str, src_key: str, dst_bucket: str, dst_key: str) -> None:
        blob = self.store.get(f"{src_bucket}/{src_key}")
        if blob is None:
            raise FileNotFoundError(f"源对象不存在: {src_key}")
        self.store[f"{dst_bucket}/{dst_key}"] = blob


client = MemoryOssClient(OssCfg(bucket="demo"))
client.put_object("a.txt", "hello")                  # 基类公共方法直接可用
client.get_object_text("a.txt")                      # 'hello'
client.exists("a.txt")                               # True
sorted(client.list_keys())                           # ['a.txt']
```

写好的实现类注册进 `OssManager`（`register_client_class`）就能按名使用。要派生自己的管理器
（改默认实例名、加领域便捷方法），照 registry 篇的
[派生自己的领域管理器](../registry/README.md#派生自己的领域管理器)做，`OssManager` 本身就是一个完整例子。

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| 经管理器传 `OssCfg` 注册实例，报"必须显式提供 cfg.oss_type" | 注册时配置还没经过实现类构造，`oss_type` 不会被推导 | 写全 `OssCfg(oss_type="local", ...)`；或直接传现成实例 |
| 列举结果的 `content_type`、`metadata` 全是 `None` | 列举接口不返回元数据，云端与本地实现同一约定 | 对单个对象调 `stat` |
| 覆盖写之后再 `stat`，之前的元数据没了 | 覆盖式语义：未指定元数据的覆盖写把旧元数据一并清除 | 覆盖写时把要保留的 `content_type`、`metadata` 重新传一遍 |
| `list_objects(delimiter="/")` 还是返回了所有子孙对象 | 本地实现没有"目录层列举"概念，`delimiter` 只记一条日志就忽略 | 按 `/` 前缀自行汇总，或改用支持 `delimiter` 的云端实现 |
| 自己存的对象叫 `xxx.meta.json`，列举里看不到 | `*.meta.json` 是本地实现承载元数据的旁车保留键，列举按保留键过滤 | 对象键避开这个后缀 |
| 键带 `../` 或指向外部的符号链接，读写报"对象键解析后逃逸出存储根目录" | 本地实现把键映射为真实文件路径，落盘前复核解析结果仍在存储根之内 | 键写成存储根内的相对路径 |
| 构造后改了工作目录，相对 `base_dir` 没有跟着变 | `base_dir` 构造时已转绝对路径写回 `storage_options` | 这是有意为之；要换根目录重新构造客户端 |
| `read_only=True` 的客户端 `delete_object` 抛 `PermissionError` | 删除也是写操作，只读配置拦截所有写 | 读操作用只读实例，写操作换可写实例 |
| 每次调用报"未指定 bucket" | 桶解析：入参优先，缺省回退 `cfg.bucket`，都缺报错 | 在 `OssCfg` 配 `bucket`，或调用时传 `bucket` |
| `get_object_text` 抛 `UnicodeDecodeError` | 默认按 UTF-8 解码，内容不是 UTF-8 | `encoding` 参数传实际编码 |

| 组件 | 要求 | 说明 |
|------|------|------|
| 语言 | Python ≥ 3.10 | 内置实现只用标准库（`os`、`pathlib`、`shutil`、`mimetypes`），零第三方依赖 |
| 平台 | 三平台可用 | 键统一按 `/` 处理，Windows 反斜杠键自动转成正斜杠；符号链接逃逸复核依赖 `os.path.realpath` |
| 云端实现 | 上层包 baibao | 阿里云 OSS 等云实现在 baibao，本库只带本地目录实现 |

## 完整示例

一个多租户文件服务：本地目录当存储，按租户前缀组织对象，上传带元数据，跨桶留备份，
最后巡检清理。把注册、写、读、列举、下载、删除全部走一遍：

```python
import tempfile
from pathlib import Path

from pykunlun.oss import LocalOssClient, OssCfg, OssManager

manager = OssManager()
manager.register_client_class(LocalOssClient)
manager.register_client(
    "default",
    OssCfg(oss_type="local", bucket="app", storage_options={"base_dir": tempfile.mkdtemp()}),
)
oss = manager.get_client()                                  # 取出实例直接用，方法与管理器同名

# 用户上传：按租户前缀组织，记录元数据；本地文件直接上传
Path("manual.txt").write_text("操作手册", encoding="utf-8")
oss.put_object("tenant-a/report.csv", "id,name", content_type="text/csv", metadata={"uploader": "张三"})
oss.upload_file("tenant-a/manual.txt", "manual.txt")

# 分享与备份：生成可打开的地址；跨桶复制一份
oss.presigned_url("tenant-a/report.csv").startswith("file://")   # True
oss.copy_object("tenant-a/report.csv", "report.csv", dst_bucket="backup")

# 巡检：列举、读元数据、下载留档、清理过期文件
oss.list_keys("tenant-a/")                                  # ['tenant-a/manual.txt', 'tenant-a/report.csv']
oss.stat("tenant-a/report.csv").metadata                    # {'uploader': '张三'}
oss.download_file("tenant-a/report.csv", "out/report.csv")  # 下载留档，父目录自动创建
oss.delete_object("tenant-a/manual.txt")
sorted(oss.list_keys())                                     # ['tenant-a/report.csv']
oss.list_keys(bucket="backup")                              # ['report.csv'] —— 备份桶不受清理影响
```

## 待确认事项

- [待确认：符号链接逃逸的复核逻辑，本机（Windows 无符号链接特权）没实测——tests/oss/test_local_oss.py
  里对应用例在无特权环境自动跳过，73 个其余用例全部通过；`..` 逃逸的拒绝已实测]
- [待确认：云端实现的 `region`/`endpoint` 必填规则、`delimiter` 目录层列举与签名 URL 行为在 baibao 的
  实现类里，本库范围内（本地实现）未验证]
