# pykunlun 开发指南

> 面向要改这个库本身的人：本地安装、开发依赖、代码质量检查、打包上传。使用指南见 [README](./README.md)。

## 本地安装

```bash
# 开发模式（修改源码立刻生效，无需重新安装）
python -m pip install -e . -i https://pypi.tuna.tsinghua.edu.cn/simple/

# 基础安装
python -m pip install . -i https://pypi.tuna.tsinghua.edu.cn/simple/
```

<br />

## 开发依赖

```bash
# 安装开发依赖（代码检查、测试等）
python -m pip install ".[dev]"
```

<br />

## 代码质量

```bash
# 代码风格检查
python -m ruff check src/

# 类型检查（mypy strict，配置在 pyproject.toml [tool.mypy]）
python -m mypy src/

# 类型检查（Pyright strict，配置在 pyrightconfig.json；
# 全局安装：npm install -g pyright，国内镜像加 --registry=https://registry.npmmirror.com）
pyright src/

# 运行测试
python -m pytest tests/
```

<br />

## 打包上传

```bash
# 清理 __pycache__ 缓存
python -m baibao py_clean .

# 构建与上传工具不在 dev extra 里，缺了先装
python -m pip install build twine

# 构建源码包和 wheel 包
python -m build

# 构建结果
ls dist/

# 检查元数据
python -m twine check dist/*

# 上传到正式 PyPI
python -m twine upload dist/*
```
