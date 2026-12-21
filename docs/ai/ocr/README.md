# ai.ocr — 图片文字识别的统一接口与轻量本地实现

> `pykunlun.ai.ocr` 解决"把图片里的文字读出来"这件事：`OcrEngine` 定一套引擎无关的识别接口，
> `RapidOcr` 自带一个装完就能用的本地实现（rapidocr + ONNX Runtime，CPU 推理，中英文），
> `OcrManager` 按名字管理多个引擎实例。EasyOCR、PaddleOCR、常驻服务这些更重的实现由上层包 baibao 提供。

## 模块概述

| 名称 | 干什么 |
|------|--------|
| `OcrCfg` | 识别配置：引擎类型、语言、GPU、CPU 线程数、方向分类开关 |
| `OcrEngine` | 引擎抽象基类：图片加载、结果清洗、三种识别方法的公共流程写在基类，引擎差异只剩"认字"本身 |
| `RapidOcr` | 内置实现：基于 rapidocr v3.x（ONNX Runtime + PP-OCRv6 small 模型），本库的默认 OCR |
| `OcrManager` | 引擎管理器：按引擎类型注册实现类，按实例名管理引擎实例，识别可按名转发 |
| `OcrResult` | 一条识别结果：文字、四个角点的位置框、置信度 |

五个名字都从包顶层导入：`from pykunlun.ai.ocr import OcrCfg, OcrEngine, OcrManager, OcrResult, RapidOcr`，
写成 `from pykunlun.ai import ...` 也一样。

分工：拿到识别结果之后，文字归格、合并成段是 [text](../../text/README.md) 的事，矩形、外接框这些计算在
[math](../../math/README.md)，本包只负责"图变文字"。EasyOCR、PaddleOCR、走常驻服务的代理实现由 baibao
提供，本篇不展开。

## 安装与依赖

本包核心零依赖：`import pykunlun.ai.ocr` 不需要任何第三方包，numpy、opencv、rapidocr 都推迟到真正用到时才加载。

要用内置的 `RapidOcr`，装 rapidocr extra：

```bash
pip install pykunlun[rapidocr]
```

| 组件 | 要求 | 说明 |
|------|------|------|
| extra 内容 | `rapidocr` + `onnxruntime` | 约 30 MB（含模型）：PP-OCRv6 small 检测、识别，加方向分类模型 |
| 推理后端 | ONNX Runtime，CPU | 无需 GPU、Torch、Paddle；`gpu` / `cpu_threads` 配置在 RapidOcr 上不生效 |
| 语言 | 中英文 | 默认模型就是中英文；别的语言要用 rapidocr 自己的参数换自定义模型 |
| Python | ≥ 3.10 | |

没装 extra 也不会卡住：实例化 `RapidOcr` 时先探测，缺哪个就自动 `pip install`（镜像顺序：清华、阿里云、
中科大、官方）；自动安装失败（断网、镜像都不可达）才抛 `ImportError`，报错里给出手动安装命令。
不实例化 `RapidOcr`，就什么都不会装。

模型文件随 rapidocr 包内置，首次实例化只从本地加载（实测约 0.6 秒），不联网下载。

## 快速上手

```python
import cv2
import numpy as np

from pykunlun.ai.ocr import RapidOcr

img = np.full((64, 192, 3), 255, np.uint8)          # 白底图片，写上 HELLO（cv2.putText 画不了中文）
cv2.putText(img, "HELLO", (16, 44), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 0), 2, cv2.LINE_AA)

ocr = RapidOcr()                                     # 默认：中英文模型 + 方向分类
ocr.recognize(img)                                   # 'HELLO'

r = ocr.recognize_with_details(img)[0]
r.bbox                                               # [(7, 13), (115, 14), (114, 55), (7, 54)]
r.confidence                                         # 0.9995
```

三步：建引擎、传图片（路径或数组）、取文字。只要文字用 `recognize`，要位置和置信度用
`recognize_with_details`，要画框存图用 `recognize_and_draw`。

## 类型与实例名

引擎有两层名字，各管一件事：

- **类型**（`engine_type`）决定用哪个实现类创建实例。每个实现类用类级常量自报类型，比如 `RapidOcr`
  是 `"rapid"`；`OcrCfg.engine_type` 写哪个类型，管理器就找哪个类来创建。
- **实例名**（`name`）是取实例用的名字。同一个类型可以注册多份不同配置的实例——比如一个要方向分类的
  "accurate"、一个不要的 "fast"——靠实例名区分。

下面的示例用返回固定结果的桩引擎代替真实识别，示例因此不必加载模型就能跑；真实使用把桩换成
内置的 `RapidOcr`（类型 `"rapid"`）或你自己的实现，其余调用不变。

```python
import numpy as np

from pykunlun.ai.ocr import OcrCfg, OcrEngine, OcrManager, OcrResult


class EchoOcr(OcrEngine):
    """演示用引擎：不管传什么图，都返回固定一行字。"""

    engine_type = "echo"                             # 引擎类型：实现类自报的类级常量

    def _recognize_array(self, image):
        return [OcrResult(text="演示", bbox=[(1, 1), (9, 1), (9, 3), (1, 3)], confidence=0.9)]


manager = OcrManager()
manager.register_engine_class(EchoOcr)                        # 把实现类挂到 "echo" 类型下（一次性）
manager.register_engine("accurate", OcrCfg(engine_type="echo", use_angle_cls=True))
manager.register_engine("fast", OcrCfg(engine_type="echo", use_angle_cls=False))

manager.get_registered_engine_types()                # ['echo'] —— 已注册的类型
manager.get_registered_engine_names()                # ['accurate', 'fast'] —— 已注册的实例名
manager.get_engine("accurate").cfg.use_angle_cls     # True
manager.get_engine("fast").cfg.use_angle_cls         # False —— 同一类型、不同配置，靠实例名区分
```

直接构造、不经管理器也可以：`EchoOcr(OcrCfg())` 拿到实例就能识别。管理器解决的是"多处共用一组配好的
实例、按名字取用"的问题。

## 识别：三种取结果的方式

三个方法都定义在 `OcrEngine` 上，输入、清洗、异常行为一致，只有返回的东西不同：

| 方法 | 返回 | 用途 |
|------|------|------|
| `recognize(image)` | str | 只要文字；多行以 `\n` 连接 |
| `recognize_with_details(image)` | list[OcrResult] | 要位置框和置信度 |
| `recognize_and_draw(image, color=(0, 255, 0), thickness=None, output_path=None)` | ndarray | 识别后在图上画框和标签，可保存 |

| 参数 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `image` | str \| ndarray | 是 | - | 图片路径，或 BGR 格式的图像数组 |
| `color` | tuple[int, int, int] | 否 | `(0, 255, 0)` | 框和标签的颜色，BGR 顺序 |
| `thickness` | int \| None | 否 | `None` | 框线粗细；`None` 按 cv2 默认（1） |
| `output_path` | str \| None | 否 | `None` | 画完的图保存到这个路径；`None` 只返回不保存 |

### 输入与边界

`image` 接受两种输入，边界行为如下：

```python
import os
import tempfile

import cv2
import numpy as np

from pykunlun.ai.ocr import OcrCfg, OcrEngine, OcrResult


class EchoOcr(OcrEngine):
    engine_type = "echo"

    def _recognize_array(self, image):
        return [OcrResult(text="演示", bbox=[(1, 1), (9, 1), (9, 3), (1, 3)], confidence=0.9)]


engine = EchoOcr(OcrCfg())
work = tempfile.mkdtemp()
png = os.path.join(work, "图片.png")                 # 中文路径也能读
cv2.imencode(".png", np.zeros((8, 8, 3), np.uint8))[1].tofile(png)
bad = os.path.join(work, "坏文件.png")
open(bad, "wb").write(b"not an image")               # 有内容，但不是图片

engine.recognize(png)                                # '演示' —— 路径
engine.recognize(np.zeros((8, 8, 3), np.uint8))      # '演示' —— 数组
engine.recognize(os.path.join(work, "没有.png"))     # FileNotFoundError —— 路径不存在
engine.recognize(bad)                                # ValueError —— 文件损坏或格式不支持
engine.recognize(123)                                # TypeError —— 既不是路径也不是数组
```

- 路径不存在抛 `FileNotFoundError`；文件损坏、格式不支持抛 `ValueError`；类型不对抛 `TypeError`。
  零字节的空文件是个例外，抛的是 OpenCV 的 `cv2.error`，见坑表。
- 传 numpy 数组时内部先复制再识别，**传进来的原图不会被改**，`recognize_and_draw` 画的也是副本。
- Windows 上含中文的路径读写都走 Unicode 文件接口，不依赖系统代码页。

### 纯文本与明细

`recognize` 返回拼好的整段文字，`recognize_with_details` 返回 `OcrResult` 列表。两条共同的清洗规则：
引擎给的文字先剥掉首尾空白，剥完是空白的整条滤掉——明细里不会出现空文字项。

```python
import numpy as np

from pykunlun.ai.ocr import OcrCfg, OcrEngine, OcrResult


class RowsOcr(OcrEngine):
    """演示用引擎：返回三行，其中两行清洗后是空白。"""

    engine_type = "rows"

    def _recognize_array(self, image):
        return [
            OcrResult(text="  毛圈布  ", bbox=[(10, 10), (90, 12), (88, 30), (8, 28)], confidence=0.97),
            OcrResult(text="", bbox=[(0, 40), (1, 40), (1, 41), (0, 41)], confidence=0.6),
            OcrResult(text="  ", bbox=[(0, 42), (1, 42), (1, 43), (0, 43)], confidence=0.6),
        ]


engine = RowsOcr(OcrCfg())
img = np.zeros((50, 100, 3), np.uint8)

engine.recognize(img)                                # '毛圈布' —— 空白行滤掉，不再多拼换行
len(engine.recognize_with_details(img))              # 1 —— 明细里同样只剩非空的一条
engine.recognize_with_details(img)[0].text           # '毛圈布' —— 首尾空白剥掉
```

多行的顺序就是引擎检出的顺序（RapidOcr 一般自上而下、自左而右），`recognize` 按这个顺序用 `\n` 连接。
识别不到任何文字时，`recognize` 返回空串 `''`，`recognize_with_details` 返回空列表。

### 画框存图

`recognize_and_draw` 把每条结果的四点框连成封闭折线，并在框的左上角写出文字标签，返回画好的 BGR 数组；
给 `output_path` 就顺手存成图片文件（扩展名取路径后缀，没有按 `.png`）：

```python
import os
import tempfile

import cv2
import numpy as np

from pykunlun.ai.ocr import OcrCfg, OcrEngine, OcrResult


class BoxOcr(OcrEngine):
    engine_type = "box"

    def _recognize_array(self, image):
        h, w = image.shape[:2]
        return [OcrResult(text="demo", bbox=[(2, 2), (w - 2, 2), (w - 2, h - 2), (2, h - 2)], confidence=1.0)]


engine = BoxOcr(OcrCfg())
img = np.zeros((40, 100, 3), np.uint8)
before = img.copy()

drawn = engine.recognize_and_draw(img, color=(0, 255, 0), thickness=2)
(drawn == img).all()                                 # False —— 返回的是画过的副本
(img == before).all()                                # True —— 传入的原图一个字节没动

out = os.path.join(tempfile.mkdtemp(), "标注.png")
engine.recognize_and_draw(img, output_path=out)      # 中文路径也能存
os.path.exists(out)                                  # True
```

识别结果已经拿到（比如已经调过 `recognize_with_details`）时，不必再调 `recognize_and_draw`：
`draw_results(image, results, color=(0, 255, 0), thickness=None, output_path=None)` 只画框不识别，
`results` 传 `recognize_with_details` 的返回值，其余参数同 `recognize_and_draw`。

文字标签用 cv2 的 Hershey 字体，画不了中文（见坑表）。调用方不需要 close 或释放任何东西：
图片数组是普通 ndarray，识别完即用即弃。

## 识别配置与结果

### OcrCfg 字段

配置是纯数据容器，所有字段都可省；引擎在构造时校验并补默认值。

| 字段 | 类型 | 必填 | 默认值 | 说明 |
|------|------|------|--------|------|
| `engine_type` | str \| None | 否 | `None` | 引擎类型。省略时由实现类的类级常量推导并回填；显式传入则校验一致，不一致抛 `ValueError`。经管理器传配置注册时必须写全，见坑表 |
| `lang` | str | 否 | `"ch"` | 语言代码。PaddleOCR、RapidOCR 生态里简体中文（含英文）的标准码是 `"ch"`，不是 `"zh"`。构造时校验非空，空串抛 `ValueError`。注意 RapidOcr 默认就是中英文模型，这个字段不改变它用的模型 |
| `gpu` | bool | 否 | `False` | 是否启用 GPU。RapidOcr 忽略（永远 CPU）；其他引擎按各自方式映射 |
| `cpu_threads` | int \| None | 否 | `None` | CPU 推理线程数。仅 PaddleOCR 生效，RapidOcr 忽略 |
| `use_angle_cls` | bool | 否 | `True` | 方向分类：先判断每行文字是否 180° 颠倒，颠倒了转正再识别。要快可关掉，省一次模型推理，颠倒文本的准确率会降 |

配置字段是"所有引擎通用"的那部分；引擎特有的配置（比如服务端代理的地址、超时）不放进 `OcrCfg`，
由各实现类用自己的构造参数表达。构造之后 `engine.cfg` 不可整体替换（抛 `AttributeError`），要换配置
就重新构造一个实例。

### 一条结果 OcrResult

| 属性 | 类型 | 说明 |
|------|------|------|
| `text` | str | 识别出的文字 |
| `bbox` | list[tuple[int, int]] | 位置框，四个角点 `[(x1, y1), (x2, y2), (x3, y3), (x4, y4)]`，沿框边走一圈 |
| `confidence` | float | 识别置信度，0 到 1 |

### 位置框：四个角点

坐标约定与 [text](../../text/README.md)、[math](../../math/README.md) 一致：左上角原点、y 向下；
但形状不是那两边的 `[x0, y0, x1, y1]` 矩形，而是四个角点——检测框是四边形，装得下轻微的倾斜和透视。
要喂给 text、math 的函数，先取四个点的最小外接矩形转成 `[x0, y0, x1, y1]`：

```python
from pykunlun.ai.ocr import OcrResult

r = OcrResult(text="HELLO", bbox=[(7, 13), (115, 14), (114, 55), (7, 54)], confidence=0.9995)

xs = [p[0] for p in r.bbox]
ys = [p[1] for p in r.bbox]
rect = [min(xs), min(ys), max(xs), max(ys)]          # [7, 13, 115, 55] —— [x0, y0, x1, y1]
item = {"bbox": rect, "text": r.text}                # text 包函数要的文字项字典
```

## 用 OcrManager 管理引擎实例

管理器维护两张表：**类注册表**（引擎类型 → 实现类）和**实例注册表**（实例名 → 引擎实例）。
注册实现类是一次性的，之后传配置注册实例，管理器按 `cfg.engine_type` 找类自动创建；也可以直接传
现成的实例。

| 方法 | 返回 | 说明 |
|------|------|------|
| `register_engine_class(engine_cls)` | None | 注册实现类，键取类常量 `engine_type`（入库转小写），重复注册覆盖；不是 `OcrEngine` 子类抛 `TypeError`，`engine_type` 为空抛 `ValueError` |
| `unregister_engine_class(engine_type)` | bool | 类型大小写不敏感；删了返回 `True`，本来就没有返回 `False` |
| `get_engine_class(engine_type)` | type[OcrEngine] | 未注册抛 `ValueError` |
| `get_registered_engine_types()` | list[str] | 已注册的引擎类型 |
| `register_engine(name, engine)` | None | `engine` 传 `OcrCfg`（按类型工厂化创建，要求类已注册）或现成 `OcrEngine` 实例；同名覆盖 |
| `unregister_engine(name=None)` | bool | 省略用默认名 `"default"`；幂等 |
| `get_engine(name=None)` | OcrEngine | 没找到先调配置加载器，还没有则抛 `ValueError` |
| `get_registered_engine_names()` | list[str] | 已注册的实例名 |
| `recognize(image, name=None)` 等三个识别方法 | 同 `OcrEngine` | 透传给 `name` 选中的实例，参数语义一致 |

`register_engine` 的 `name` 是必填位置参数；传空串或 `None` 落到默认名 `"default"`。之后各方法的
`name` 都可省略，省略时操作默认名实例——注册时起了别的名字，调用就得每次带 `name`。

```python
import numpy as np

from pykunlun.ai.ocr import OcrCfg, OcrEngine, OcrManager, OcrResult


class EchoOcr(OcrEngine):
    engine_type = "echo"

    def _recognize_array(self, image):
        return [OcrResult(text="演示", bbox=[(1, 1), (9, 1), (9, 3), (1, 3)], confidence=0.9)]


manager = OcrManager()
manager.register_engine_class(EchoOcr)
manager.get_engine_class("ECHO") is EchoOcr          # True —— 类型键大小写不敏感

manager.register_engine("demo", OcrCfg(engine_type="echo"))
manager.register_engine("spare", EchoOcr(OcrCfg()))  # 传现成实例也行
manager.get_registered_engine_names()                # ['demo', 'spare']

manager.register_engine("demo", OcrCfg(engine_type="echo", use_angle_cls=False))   # 同名覆盖
manager.get_engine("demo").cfg.use_angle_cls         # False

manager.unregister_engine("spare")                   # True
manager.unregister_engine("spare")                   # False —— 已不存在，幂等

manager.recognize(np.zeros((8, 8, 3), np.uint8), name="demo")   # '演示'
manager.get_engine("missing")                        # ValueError —— 实例没找到
```

### 配置加载器

构造管理器时传 `config_loader`（签名 `(manager, name) -> None`）：`get_engine` 按名字没找到时调它一次，
加载器自己把实例注册进去，然后管理器重新查找一遍。加载器也解决不了的没找到，照样抛 `ValueError`；
已经注册过的名字不会触发加载器，同一个名字反复没找到就会反复触发，幂等要加载器自己保证。

```python
from pykunlun.ai.ocr import OcrCfg, OcrEngine, OcrManager, OcrResult


class EchoOcr(OcrEngine):
    engine_type = "echo"

    def _recognize_array(self, image):
        return [OcrResult(text="演示", bbox=[(1, 1), (9, 1), (9, 3), (1, 3)], confidence=0.9)]


def load_instance(manager: OcrManager, name: str) -> None:
    """按名字没找到时补注册。"""
    manager.register_engine(name, EchoOcr(OcrCfg()))


manager = OcrManager(config_loader=load_instance)
type(manager.get_engine("lazy"))                     # EchoOcr —— 首次没找到，加载器补上
manager.get_engine("lazy") is manager.get_engine("lazy")   # True —— 第二次直接命中
```

线程安全：两张表共用一把可重入锁，多线程可以同时用一个管理器。配置加载器在锁内被调用（锁可重入，
加载器里可以放心调 `register_engine`），加载期间其他线程的查找会等待。

## 扩展机制

接入一种自己的引擎 = 继承 `OcrEngine`，只做两件事：

1. 用类级常量自报类型：`engine_type = "xxx"`（非空字符串；构造后不可改，给实例的 `engine_type` 赋值抛
   `AttributeError`）。
2. 实现 `_recognize_array(image)`：入参保证是基类加载好的 BGR 数组，不用再管文件和校验；返回
   `list[OcrResult]`，文字带空白没关系，基类统一清洗。识别失败按约定抛 `RuntimeError`。

之后 `recognize` / `recognize_with_details` / `recognize_and_draw` 三个方法和管理器注册的能力全部继承，
引擎只写差异的那一处：

```python
import numpy as np

from pykunlun.ai.ocr import OcrCfg, OcrEngine, OcrManager, OcrResult


class UpperOcr(OcrEngine):
    """演示引擎：把"识别结果"简化成一行固定的大写文字。"""

    engine_type = "upper"

    def _recognize_array(self, image):
        h, w = image.shape[:2]
        return [OcrResult(text="fixed", bbox=[(0, 0), (w, 0), (w, h), (0, h)], confidence=1.0)]


engine = UpperOcr(OcrCfg())
engine.recognize(np.zeros((8, 8, 3), np.uint8))      # 'fixed'
engine.cfg.engine_type                               # 'upper' —— 省略时自动推导并回填

manager = OcrManager()
manager.register_engine_class(UpperOcr)
manager.register_engine("u", OcrCfg(engine_type="upper"))
manager.recognize_with_details(np.zeros((8, 8, 3), np.uint8), name="u")[0].confidence   # 1.0
```

三个可选覆写的钩子，改哪段覆哪段：

| 钩子 | 默认行为 | 什么时候覆 |
|------|----------|-----------|
| `_load_image(image)` | 路径读文件、数组复制，统一成 BGR 数组 | 要扩展输入形式（URL、字节流、PIL Image）；仍须返回 ndarray |
| `_filter_results(results)` | 剥首尾空白、滤空白条 | 要换清洗策略（按置信度过滤、合并近邻框）；无需调 `super()` |
| `_validate_and_prepare_cfg()` | 校验 `lang` 非空 | 引擎有额外必填配置时；要补默认值先填再调 `super()` |

构造期基类会做两件事：`cfg.engine_type` 与类常量的一致性校验（不符抛 `ValueError`），以及调用
`_validate_and_prepare_cfg` 完成校验和默认值补全。`cfg` 构造后不可替换；配置要在运行期变的引擎，
把可变部分做成自己的构造参数，别动绑定的 cfg。

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| 调用报 `未找到实例 'default'` | `name` 省略时用默认名 `"default"`，注册时却起了别的名字 | 注册成 `"default"`，或调用时带 `name=` |
| `register_engine("x", OcrCfg())` 报 `未找到 engine_type=None` | 经管理器传配置注册时，工厂按 `cfg.engine_type` 查表发生在引擎构造之前，`None` 不会被推导 | 写全 `OcrCfg(engine_type="rapid", ...)`，或直接传现成实例 |
| 配置传给了"另一个引擎类"，报 `引擎类型不匹配` | 显式写的 `engine_type` 与实现类自报的常量不一致 | 配置的 `engine_type` 省略，或改成和实现类一致 |
| `engine.cfg = OcrCfg(...)` 报 `AttributeError` | 构造后禁止替换绑定的配置——替换会绕过校验 | 要换配置就重新构造实例；逐个改 cfg 字段同样绕过校验，别这么做 |
| RapidOcr 识别不出 `lang="japan"` 的日文 | RapidOCR 默认即中英文模型，`lang` 只是配置标识，不改变模型 | 换语言要用 rapidocr 自己的参数配自定义模型；或改用 baibao 的多语言引擎 |
| `RapidOcr` 上配 `gpu=True`、`cpu_threads=8` 没反应 | RapidOcr 固定 ONNX Runtime CPU 后端，这两个字段被忽略 | 用 baibao 的 PaddleOcr 等 GPU 实现 |
| 读图片报 OpenCV 断言错误（`cv2.error`，`!buf.empty()`） | 传进的是零字节空文件，cv2 解码前直接断言，不走"读不开报 ValueError"那条路 | 识别前排除空文件（如 `os.path.getsize` 大于 0）；内容非空的损坏文件才报 `ValueError` |
| 画出来的图里中文标签是乱笔画 | `recognize_and_draw` 的标签用 cv2 的 Hershey 字体，没有汉字 | 框不受影响照画；要在图上标中文，用 PIL 等能画汉字的方式自己标 |
| 实例化 `RapidOcr` 报 `ImportError` | rapidocr / onnxruntime 缺失，且自动安装失败（断网、镜像不可达） | 手动 `pip install rapidocr onnxruntime`，或 `pip install pykunlun[rapidocr]` |

可忽略的告警：

| 告警 | 含义 | 是否需处理 |
|------|------|-----------|
| `The text detection result is empty`（WARN） | 这张图没检出文字，返回空结果 | 否 |
| rapidocr 启动时的 `File exists and is valid`（INFO） | 校验内置模型文件，正常输出 | 否 |

| 组件 | 要求 | 说明 |
|------|------|------|
| 语言 | Python ≥ 3.10 | |
| rapidocr | v3.x（≥ 3.9.0 内置 PP-OCRv6 small 模型） | 模型随包内置，实例化不联网 |
| 平台 | 三平台可用 | 本篇示例只在 Windows 上实测 |
| 重型引擎 | 上层包 baibao | EasyOCR、PaddleOCR、常驻服务代理 |

## 完整示例

识别一张"扫描件"截图，把结果转成 text 包要的文字项并成段，最后画框存档。
真实场景里图片来自文件，这里用 `cv2.putText` 现画一张（所以文字是英文）：

```python
import os
import tempfile

import cv2
import numpy as np

from pykunlun.ai.ocr import OcrCfg, RapidOcr
from pykunlun.text import merge_boxes

img = np.full((120, 320, 3), 255, np.uint8)
cv2.putText(img, "French terry", (16, 44), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 2, cv2.LINE_AA)
cv2.putText(img, "Weight 240gsm", (16, 96), cv2.FONT_HERSHEY_SIMPLEX, 0.9, (0, 0, 0), 2, cv2.LINE_AA)

ocr = RapidOcr(OcrCfg(use_angle_cls=False))          # 版式正的截图，方向分类可省
ocr.recognize(img)                                   # 'French terry\nWeight 240gsm'

details = ocr.recognize_with_details(img)
[(r.text, round(r.confidence, 2)) for r in details]  # [('French terry', 1.0), ('Weight 240gsm', 1.0)]

# 四点框转 [x0, y0, x1, y1]，凑成 text 包要的文字项
items = []
for r in details:
    xs = [p[0] for p in r.bbox]
    ys = [p[1] for p in r.bbox]
    items.append({"bbox": [min(xs), min(ys), max(xs), max(ys)], "text": r.text})

[round(p, 1) for p in items[0]["bbox"]]              # [10, 16, 178, 55]

for block in merge_boxes(items):
    print(block["text"])                             # French terry / Weight 240gsm 各一段

out = os.path.join(tempfile.mkdtemp(), "标注.png")
ocr.recognize_and_draw(img, output_path=out)         # 画在副本上，img 没动
os.path.exists(out)                                  # True
```

## 待确认事项

- [待确认：rapidocr、onnxruntime 缺失时的自动安装——走 `pykunlun.system.pip` 的镜像顺序装包；本机已装齐，"从缺失到自动装好"的完整过程没有实测]
- [待确认：识别质量与实例化耗时只在 Windows + CPU（onnxruntime）上抽查，macOS、Linux 未实测]
- [待确认：多语言识别——RapidOcr 的默认模型只认中英文，换自定义模型的用法以 rapidocr 自己的文档为准]
