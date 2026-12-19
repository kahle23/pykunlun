# modutil — 模块动态导入与懒加载

> `pykunlun.util.modutil` 提供三件事：动态导入模块、缺包时自动 pip 安装（`import_module`）；
> 不导入就探测模块装没装（`is_installed`）；给包做属性级懒加载（`create_lazy_loader`）。

## 模块概述

| 函数 | 干什么 |
|------|--------|
| `import_module(module_name, install_name=None)` | 动态导入模块；目标模块没装时自动安装后重新导入 |
| `is_installed(module_name)` | 探测模块是否已安装，顶层模块名零导入副作用 |
| `create_lazy_loader(lazy_imports)` | 生成模块级 `__getattr__`，属性首次访问时才导入对应模块 |

导入：`from pykunlun.util import modutil`。

依赖：自动安装经由本库 `pykunlun.system.pip`（`python -m pip install`，多镜像自动切换），
需要 pip 与网络；`is_installed` 和懒加载只用标准库。

## 快速上手

```python
from pykunlun.util import modutil

modutil.is_installed("json")               # True —— 标准库模块算已安装
modutil.is_installed("no_such_module")     # False —— 没装返回 False，不报错
json_mod = modutil.import_module("json")   # 已安装：直接导入，不触发安装
json_mod.dumps({"a": 1})                   # '{"a": 1}'
```

## 按需导入模块（import_module）

写"依赖可选、用到才装"的代码时用：先尝试导入；只有当报错指向**目标模块本身（或它的
顶级包）缺失**时，才安装后重新导入。

**副作用先知道：模块没装时会真的往当前环境装包**（`python -m pip install 安装包名`）。
安装只发生在首次调用且缺模块的情形；装好的环境里重复调用就是普通导入。

```python
from pykunlun.util import modutil

json_mod = modutil.import_module("json")       # 已安装：直接返回模块对象，什么都不装
requests = modutil.import_module("requests")   # 未安装：自动安装同名包后导入
```

导入名和 pip 包名不是一回事：模块 `cv2` 的包叫 `opencv-python`。不一致时用
`install_name` 指定安装哪个包：

```python
from pykunlun.util import modutil

cv2 = modutil.import_module("cv2", install_name="opencv-python")
yaml = modutil.import_module("yaml", install_name="PyYAML")
PIL = modutil.import_module("PIL", install_name="pillow")
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `module_name` | str | 是 | - | 要导入的模块名，如 `"requests"`、`"pkg.sub"` |
| `install_name` | str \| None | 否 | `None` | pip 安装用的包名；`None` 用 `module_name`。导入名与包名不一致时必给 |

返回导入成功的模块对象。安装开始与结束各打一条日志（warning 记"未安装，开始安装"，
info 记"安装成功"）。

### 什么情况装、什么情况不装

判定依据是导入报错指向谁：

| 情形 | 行为 |
|------|------|
| 模块已安装 | 直接导入返回，不安装 |
| 模块（或点分名的顶级包）缺失 | `pip install install_name` 后重新导入 |
| 包已安装、但目标子模块缺失（如 `pkg.sub` 的 `sub`） | 子模块就是目标，照常安装 `install_name` |
| 模块已安装、但它内部 import 的依赖缺失 | **不安装**，原样抛出指向缺失依赖的 `ModuleNotFoundError`——重装它无济于事 |
| 安装失败（网络不通、包名不存在） | 抛 `ImportError`，报错原文是 `安装 {install_name} 失败: {原因}`，原始缺模块错误挂在 `__cause__` 上 |

```python
from pykunlun.util import modutil

# 模块自己缺依赖：不触发安装，报错指向真正缺的那个
modutil.import_module("some_pkg_with_broken_dep")    # ModuleNotFoundError —— 指向缺失的依赖

# 包名不存在、安装失败：ImportError，原始错误在 __cause__ 上
modutil.import_module("no_such_pkg_xyz")             # ImportError —— 安装 no_such_pkg_xyz 失败
```

与 `is_installed` 配合的典型模式：先探测，装了就直接 import（零副作用），
没装再交给 `import_module` 自动装：

```python
from pykunlun.util import modutil

if modutil.is_installed("cv2"):
    import cv2
else:
    cv2 = modutil.import_module("cv2", install_name="opencv-python")
```

## 探测模块是否已安装（is_installed）

给"缺了就装"做前置探测，或只想知道装没装。基于 `importlib.util.find_spec` 只查元数据：
不执行目标模块的顶层代码，也不触发它的依赖包连锁导入——和 `try: import x` 这种哨兵导入
不同。探测之后再用 `import_module` 或普通 import 都行。

```python
from pykunlun.util import modutil

modutil.is_installed("json")            # True
modutil.is_installed("no_such_module")  # False
modutil.is_installed("os.path")         # True —— 子模块也能查
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `module_name` | str | 是 | - | 模块名，绝对名（`"numpy"`、`"cv2"`、`"pkg.sub"`） |

返回 `bool`。边界行为：

- 顶层模块名完全不导入，零副作用。
- 点分名的顶级包会被导入（`find_spec` 的语义），子模块本身不执行；顶级包不存在返回 `False`。
- 相对模块名（如 `".sub"`）没有父包上下文，按未安装处理，返回 `False`，不报错。

## 包的懒加载（create_lazy_loader）

包很大、子模块导入很重（拖第三方依赖、读配置）时，在包的 `__init__.py` 里挂一个懒加载器：
属性首次访问时才导入对应模块，导入后缓存进包自己的命名空间，之后访问不再触发导入。
`lazy_imports` 的 key 是对外暴露的属性名，value 是目标模块路径；加载器取的是
`getattr(目标模块, 属性名)`——目标模块里要有一个和属性同名的对象：

```python
from pykunlun.util import modutil

# demopkg/__init__.py 里写这一行（模块路径按自己的包改）：
__getattr__ = modutil.create_lazy_loader({"heavy": "demopkg.inner"})
```

从搭包到访问的完整过程，在一个可运行的例子里：

```python
import sys
import tempfile
from pathlib import Path

from pykunlun.util import modutil

# 在临时目录里搭一个演示包：__init__ 挂懒加载器，inner 里放真正的属性
root = Path(tempfile.mkdtemp())
pkg = root / "demopkg"
pkg.mkdir()
(pkg / "__init__.py").write_text(
    "from pykunlun.util import modutil\n"
    "__getattr__ = modutil.create_lazy_loader({'heavy': 'demopkg.inner'})\n",
    encoding="utf-8",
)
(pkg / "inner.py").write_text("heavy = '真正的实现'\n", encoding="utf-8")
sys.path.insert(0, str(root))

import demopkg

"heavy" in vars(demopkg)    # False —— 还没访问，inner 没导入
demopkg.heavy               # '真正的实现' —— 首次访问触发导入
"heavy" in vars(demopkg)    # True —— 已缓存进包自己的命名空间
demopkg.nope                # AttributeError —— 未声明的属性
```

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `lazy_imports` | dict[str, str] | 是 | - | 懒加载映射：key 是属性名，value 是目标模块路径（如 `"mypkg.test.t1"`） |

返回可直接挂为模块 `__getattr__` 的加载器函数。边界行为：

- 缓存写进**宿主模块**自己的命名空间，不写进 modutil；懒加载名与 modutil 既有属性重名
  （如 `log`）也不冲突，各留各的。
- 加载器在宿主顶层直接创建、或经辅助函数转手创建，都能找对宿主；但创建后又被包装过
  （再套一层函数）就找不到宿主，只返回值、不往任何地方缓存。
- 多个属性可以指向同一个子模块，各自独立加载。

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| `import_module("pkg.sub")` 触发了 pip 安装 | 点分名的顶级包缺失、或包已装但子模块缺失，都算"目标缺失"，会安装 `install_name` | 想区分"包没装"和"子模块缺"，先 `is_installed` 探测顶级包 |
| 模块装好了还是抛 `ModuleNotFoundError`，报错指向另一个包 | 它内部依赖的包缺失，重装它无济于事，`import_module` 不代劳 | 先把缺的依赖装上，再导入 |
| `is_installed(".sub")` 返回 `False` 而不是报错 | 相对模块名没有父包上下文，按未安装处理 | 传绝对模块名 |
| 自动安装装到了别的 Python 环境 | 安装走**当前进程**的解释器（`python -m pip`）；虚拟环境里要在那个环境跑 | 确认进程用的解释器就是目标环境；必要时用 `pykunlun.system.pip.set_python_command` 换 |

| 组件 | 要求 | 说明 |
|------|------|------|
| Python | ≥ 3.10 | |
| 依赖 | 自动安装功能需要 pip 与网络 | 经由本库 `pykunlun.system.pip`（多镜像自动切换）；其余只用标准库 |
| 平台 | 无差异 | |

## 完整示例

插件式加载：运行时导入可选依赖，装不上的进降级名单，不中断程序：

```python
from pykunlun.util import modutil

# 常规路径：可选依赖的导入名与安装名
cv2 = modutil.import_module("cv2", install_name="opencv-python")

# 容错路径：包不存在、安装失败就降级
try:
    heavy = modutil.import_module("no_such_pkg_xyz")
except ImportError:
    heavy = None    # 降级：走不依赖该包的实现

heavy    # None —— 包不存在，自动安装失败
```

## 待确认事项

- [待确认：import_module 触发的真实 pip 安装（网络下载、镜像切换）没有实跑验证；上文安装行为对照 tests/util/test_modutil.py 的打桩测试核对，安装命令本身见 pykunlun.system.pip 的实现]
