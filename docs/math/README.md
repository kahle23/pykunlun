# math — 矩形与表格线的纯几何数值计算

> 本文档记录 `pykunlun.math` 包的使用方法。

`pykunlun.math` 是纯数学计算：不认识任何业务对象，输入输出只有数字（矩形、线段、坐标），不依赖任何绘图库，
按分支分子模块组织。只算、不画——把形状画到图上、PDF 上是绘图库的事。

和 `pykunlun.text` 的分工：文字的归格、合并、断行在 [text](../text/README.md)，它们要用到的矩形计算从这里取。

## 快速上手

```python
from pykunlun.math import geometry

geometry.union_rects([[0, 0, 10, 10], [5, 8, 20, 4]])   # [0, 0, 20, 10] —— 几块碎框并成一个大框
geometry.round_rect([1.23456, 2, 3.98765, 4.5], 2)      # [1.23, 2.0, 3.99, 4.5] —— 保留两位小数

hlines = [[0, 0, 60], [0, 10, 60]]
vlines = [[0, 0, 10], [30, 0, 10], [60, 0, 10]]
geometry.enclosing_rect(17, 5, hlines, vlines)          # [0, 0, 30, 10] —— 点 (17, 5) 在左起第一格里
```

## geometry - 几何

矩形一律写作 `[x0, y0, x1, y1]`；模块只做数值计算，不关心原点和单位。

### API 一览

| 函数 | 说明 |
|------|------|
| `union_rects(rects)` | 一组矩形的外接矩形；入参为空返回 `None` |
| `round_rect(rect, round_to)` | 矩形转成四个浮点数的列表并保留小数位，多出来的分量丢掉 |
| `linked_lines(hlines, vlines, *, tol=2.5)` | 筛出互相搭得上的表格线：两头都挨着垂直方向的线才留下 |
| `enclosing_rect(x, y, hlines, vlines, *, tol=0.5)` | 找被表格线围住、包含某个点的那一个格子；四条边缺一条或点压在线上返回 `None` |

### 外接矩形

把几块碎框并成一个大框，比如同一行里的几段文字、一张图上的几个色块：

```python
from pykunlun.math import geometry

geometry.union_rects([[0, 0, 10, 10], [5, 8, 20, 4]])   # [0, 0, 20, 10]
geometry.union_rects([])                                 # None
```

### 取整

```python
from pykunlun.math import geometry

geometry.round_rect([1.23456, 2, 3.98765, 4.5], 2)      # [1.23, 2.0, 3.99, 4.5]
geometry.round_rect([1, 2, 3, 4, 99], 0)                # [1.0, 2.0, 3.0, 4.0]
```

### 表格线筛选

找表格线时，标题下的装饰线、孤立的分隔线也会被找出来，和旁边的表格线一起把正文圈成"格子"。归格之前先筛一遍：
一条线的两头都挨着垂直方向的线（`tol` 以内碰到任意位置，端点相接、T 形相接都算），才算表格的一部分。

```python
from pykunlun.math import geometry

geometry.linked_lines(
    [[50, 100, 400], [50, 160, 400], [50, 66, 545]],   # y=66 是标题下的装饰线
    [[50, 100, 160], [400, 100, 160]],
)   # ([[50, 100, 400], [50, 160, 400]], [[50, 100, 160], [400, 100, 160]])  —— y=66 的装饰线出局
```

横线写作 `[x0, y, x1]`，竖线写作 `[x, y0, y1]`。只筛一遍、不连锁：两头正顶在横线上的竖线，不会因为横线出局而跟着出局
（孤零零一条线成不了网格，不影响归格）。

扫描件上略歪的线，两个头的高度（横线）或横坐标（竖线）不一样，可以把四个数都给：横线 `[x0, y0, x1, y1]`、竖线 `[x0, y0, x1, y1]`。
这时每个头按自己的真实位置去找对面的线。同样的线若按平均位置写成三个数，多半对不上：

```python
from pykunlun.math import geometry

hlines = [[4, 100, 104, 112], [5, 125, 105, 137], [6, 150, 106, 162]]   # 每条横线从左到右往下歪 12
vlines = [[4, 100, 6, 150], [54, 106, 56, 156], [104, 112, 106, 162]]

geometry.linked_lines(hlines, vlines)                 # (hlines, vlines) —— 全留下
geometry.linked_lines([[4, 106, 104], [5, 131, 105], [6, 156, 106]], vlines)
# ([[5, 131, 105]], [[54, 106, 56, 156]])  —— 按平均位置写，上下两条横线和两侧的竖线都出局
```

`enclosing_rect` 目前只认三个数的写法；歪的线先切成位置不变的小段再归格（`baibao` 的 `raster_grid` 就是这么做的）。

### 找点所在的格子

要把文字归进表格格子，得先知道围着它的那四条线是哪几条。同一页上有几张列宽不同的表格、或者有合并单元格时，
把所有线合并成一套行列边界会切出比真实格子窄的条；逐个点去找"离它最近、并且覆盖得到它的四条线"才准：

```python
from pykunlun.math import geometry

hlines = [[0, 0, 60], [0, 10, 60], [0, 20, 60], [0, 30, 60], [0, 40, 60], [0, 50, 60]]
vlines = [[0, 0, 20], [20, 0, 20], [40, 0, 20], [60, 0, 20], [0, 30, 50], [60, 30, 50]]

geometry.enclosing_rect(30, 5, hlines, vlines)      # [20, 0, 40, 10] —— 上面那张三列表的中间一格
geometry.enclosing_rect(17.5, 35, hlines, vlines)   # [0, 30, 60, 40] —— 下面那张表的整行宽格
geometry.enclosing_rect(10, 25, hlines, vlines)     # None —— 两张表之间，两侧没有竖线
geometry.enclosing_rect(10, 10, hlines, vlines)     # None —— 点压在横线上
```

点离一条线不到 `tol` 就算压在线上。文字归格的整套做法见 [text](../text/README.md) 的 `group_cells_by_lines`。

## 已知坑与版本兼容

| 现象 | 根因 | 解法 |
|------|------|------|
| `enclosing_rect` 传了四个数的歪线，报 `ValueError: too many values to unpack (expected 3)` | 目前只认三个数的写法（横线 `[x0, y, x1]`、竖线 `[x, y0, y1]`），四个数的写法只有 `linked_lines` 认 | 歪线先切成位置不变的小段再归格（baibao 的 `raster_grid` 就是这么做的） |
| `round_rect([1, 2, 3, 4, 99], 0)` 末尾的 `99` 没了 | 只取前 4 个分量，多出来的丢掉 | 矩形只按 4 个分量算；多余的值先自己存，别指望这个函数保留 |
| 传元组或整数进去，返回的还是元组、整数 | `linked_lines` 只挑不改，线段按传入的原样返回，不统一成浮点列表 | 要统一形态就筛完自己转：`[[float(v) for v in line] for line in lines]` |

| 组件 | 要求 | 说明 |
|------|------|------|
| Python | ≥ 3.10 | 纯标准库 |
| 依赖 | 无第三方依赖 | |
| 平台 | 无差异 | 纯数值计算，不碰文件系统与网络 |
