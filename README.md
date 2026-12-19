# Kunlun (昆仑)

与具体业务无关的 Python 底层能力库。承载跨平台、跨业务的通用抽象与基础设施，不依赖上层应用包。<br />

<br />

## 定位

- **底层抽象** — 沉淀跨平台、跨业务的通用能力，保持稳定、零业务耦合
- **基础设施** — 为上层应用包提供可复用的底层支撑，上层按需在此之上扩展具体实现
- **最小依赖** — 不依赖任何上层应用包，可被任意项目自由引用

<br />

## 开始使用

### 安装

```bash
# 安装 pykunlun（使用清华镜像源加速）
pip install pykunlun -i https://pypi.tuna.tsinghua.edu.cn/simple/
```

<br />

### 快速开始

```python
from pykunlun.util.objutil import get_attr

user = {"name": "张三", "age": 18}
get_attr(user, "name")            # "张三"
get_attr(user, "hobby", "无")     # "无"（不存在的键返回默认值）
get_attr(None, "name", "未知")    # "未知"（obj 为 None 也返回默认值）
```

<br />

## 文档

各包的使用指南按包组织在 [docs/](./docs/README.md)，从总索引进入；要改这个库本身，看[开发指南](./docs/dev.md)。

<br />

## 可选能力

轻量本地 OCR（基于 rapidocr，约 30MB 包体，CPU 推理，中英文）：

```bash
pip install pykunlun[rapidocr]
```

不装这个 extra 时，`import pykunlun.ai.ocr` 不受影响；实例化 `RapidOcr` 时如果缺 rapidocr 或 onnxruntime，会先自动安装，装不上才报 `ImportError`。

<br />

## 许可证

GPL-3.0-or-later

<br />
