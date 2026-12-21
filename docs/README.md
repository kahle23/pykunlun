# pykunlun 使用指南

pykunlun 是与具体业务无关的 Python 底层能力库：零必需依赖，装好即用。安装见[根 README](../README.md#安装)。

## 从哪开始

- 第一次用：看[根 README](../README.md)的快速开始，复制就能跑通最小示例。
- 要用某个包：直接开下表对应篇，多数篇开头就有"快速上手"。
- 遇到报错：先查对应篇的"已知坑与版本兼容"。

## 文档清单

| 文档 | 类型 | 一句话定位 |
|------|------|-----------|
| [util](./util/README.md) | 模块 | 通用小工具集：对象属性读写、数据校验、配置加载、日志、数值格式化等，并给全包做导览 |
| [util.timeutil](./util/timeutil.md) | 模块 | 时间字符串与 datetime 互转：内置 67 个格式自动识别，不用指定格式 |
| [util.pathutil](./util/pathutil.md) | 模块 | 路径字符串转换与相对路径解析；外加建父目录、删目录、读文件等带文件系统副作用的操作 |
| [util.maskutil](./util/maskutil.md) | 模块 | 脱敏统一入口：字符串值、命令行参数、环境变量字典统一自动脱敏 |
| [util.cacheutil](./util/cacheutil.md) | 模块 | 给函数结果加缓存的 @cached 装饰器，附开箱即用的默认缓存实例 |
| [util.modutil](./util/modutil.md) | 模块 | 动态导入模块、探测装没装、包属性懒加载，缺包时自动 pip 安装 |
| [db.rdb](./db/rdb/README.md) | 模块 | 换数据库不改调用代码的统一驱动与备份，内置零依赖的 SQLite 实现 |
| [oss](./oss/README.md) | 模块 | 对象存储统一 API：本地目录实现开箱即用，换云上实现不改调用代码 |
| [cli](./cli/README.md) | 模块 | 定义、注册、分发命令的命令行框架，给基于本库的应用搭命令行 |
| [task.plan](./task/plan/README.md) | 模块 | 断点可续的多步骤计划任务：失败按预算自动重试，中断后凭状态接着跑 |
| [task.plan 状态参考](./task/plan/state.md) | 参考 | 查表用：状态取值、流转表、失败裁决、依赖判定与数据模型字段 |
| [data](./data/README.md) | 模块 | 内存缓存（TTL 过期加 LRU 淘汰）、按内容自动识别的脱敏策略、字节单位换算 |
| [registry](./registry/README.md) | 模块 | 按名存取的注册表和管理器基类：怎么注册，怎么派生自己的管理器 |
| [action](./action/README.md) | 模块 | 按名字注册、查找、执行动作（任意可调用对象） |
| [context](./context/README.md) | 模块 | 跨切面状态挂载和线程/协程隔离的"当前值"容器 |
| [text](./text/README.md) | 模块 | 文字归格、零碎文字合并成段、按宽度断行和翻译对照校验 |
| [math](./math/README.md) | 模块 | 矩形、表格线、格子等纯几何数值计算 |
| [envinfo](./envinfo/README.md) | 模块 | 环境信息只读查询：操作系统、家目录、解释器、包名与版本 |
| [system](./system/README.md) | 模块 | 环境变量永久写入的抽象与 pip 多镜像装包，两个子模块都会永久改动机器 |
| [ai.ocr](./ai/ocr/README.md) | 模块 | 图片文字识别的统一接口，自带装完就能用的轻量本地实现 |
| [ai_agent](./ai_agent/README.md) | 模块 | 自治 agent 的跨会话记忆：记、忆、改、忘，内置 SQLite 存储 |
| [开发指南](./dev.md) | 指南 | 本地安装、开发依赖、代码质量检查、打包上传 |

## 可选能力与依赖

核心功能只用标准库，装好即用；下面的能力按需另装：

| 能力 | 依赖与开启方式 | 文档 |
|------|----------------|------|
| 轻量本地 OCR | extra `rapidocr`：`pip install pykunlun[rapidocr]`。约 30MB 包体，CPU 推理，中英文；不装不影响 `import pykunlun.ai.ocr`，实例化 `RapidOcr` 时缺依赖会先自动安装，装不上才报 `ImportError` | [ai.ocr](./ai/ocr/README.md) |
| 开发依赖 | extra `dev`：`python -m pip install ".[dev]"`。pytest、ruff、mypy 等，要改这个库本身才需要 | [开发指南](./dev.md) |

## 通用约定

用这个库之前要知道的几件事：

- 导入按子包路径来：本包不在顶级命名空间转发任何符号，用 `from pykunlun.action import ActionManager`、`from pykunlun.util import timeutil` 这样的写法，[根 README 的快速开始](../README.md#快速开始)里有能直接跑的例子。
- 零必需依赖：需要 Python 3.10+，核心功能只用标准库；可选能力按 extras 另装，见上面的[可选能力与依赖](#可选能力与依赖)。
- 管理器都是普通类：没有单例，自己 `XxxManager()` 实例化，各实例互不影响。"按名字注册、取用"这类管理器的通用写法见 [registry](./registry/README.md)；各管理器自己的方法细节以各自的篇为准。库里只有 `OssManager` 派生自这个基类，`RdbManager`、`OcrManager` 是写法相似的独立实现。只有 `pykunlun.util.cacheutil` 和 `pykunlun.util.maskutil` 例外，这两个便捷模块自带模块级默认实例（`cache_manager`、`mask_manager`），不实例化也能直接用它们顶层的函数，见 [cacheutil](./util/cacheutil.md)、[maskutil](./util/maskutil.md)。
- 抽象和内置实现在本库，带第三方依赖的实现在上层包 baibao：比如数据库抽象 `RdbClient` 和内置的 SQLite 实现在 [db.rdb](./db/rdb/README.md)，MySQL、PostgreSQL 的实现由 baibao 提供；阿里云 OSS、PaddleOCR 等重型实现同理，见 [oss](./oss/README.md)、[ai.ocr](./ai/ocr/README.md)。两个例外：轻量本地 OCR `RapidOcr` 在本库，依赖的是可选的 rapidocr extra；写环境变量的平台实现不带第三方依赖，实现在 baibao，见 [system](./system/README.md)。
