"""
模块导入工具函数。

提供动态导入模块（支持自动安装）以及模块懒加载功能，
简化依赖管理和服务懒初始化流程。
"""

import importlib
import importlib.util
import sys
from collections.abc import Callable
from types import ModuleType
from typing import Any

from ..system import pip
from . import logutil

log = logutil.getLogger(__name__)


def import_module(module_name: str, install_name: str | None = None) -> ModuleType:
    """
    动态导入模块，未安装时自动安装。

    先尝试导入指定模块；仅当报错指向该模块自身（或其顶级包）缺失时，才通过 pip 安装后重新导入。
    模块已安装、只是它内部的依赖缺失时，原样抛出导入错误，不触发安装——那种情况重装它也无济于事。

    Args:
        module_name: 要导入的模块名（如 "requests"）。
        install_name: pip 安装时使用的包名。默认与 module_name 相同。

    Returns:
        导入成功后的模块对象。

    Raises:
        ImportError: 自动安装失败时抛出；模块自身依赖缺失时，原样抛出导入过程中报的错。
    """
    # 未指定安装包名时，使用模块名
    if not install_name:
        install_name = module_name

    # 尝试导入模块
    try:
        log.debug("正在导入模块 %s", module_name)
        return importlib.import_module(module_name)
    except ModuleNotFoundError as e:
        # e.name 是缺失的模块名。缺的若不是要导入的模块本身（或其顶级包），
        # 说明是它内部的依赖没装——重装它无济于事，原样抛出
        if e.name not in (module_name, module_name.partition(".")[0]):
            raise
        log.warning("模块 %s 未安装，开始安装 %s", module_name, install_name)

        # 安装后重新导入
        success, msg = pip.install(install_name)
        if not success:
            raise ImportError(f"安装 {install_name} 失败: {msg}") from e
        log.info("%s 安装成功，重新导入 %s", install_name, module_name)
        return importlib.import_module(module_name)


def is_installed(module_name: str) -> bool:
    """
    探测模块是否已安装（不实际导入）。

    基于 :func:`importlib.util.find_spec` 只查元数据、零 import 副作用，
    适合"缺依赖时自动安装"的前置探测（探测后再 :func:`import_module` 或直接 import）。
    与哨兵导入（``try: import x`` / ``except ImportError``）不同，
    本函数不会执行模块顶层代码，也不会触发依赖包的连锁导入。

    Args:
        module_name: 模块名（如 "numpy"、"onnxruntime"、"cv2"）。

    Returns:
        已安装返回 True；未安装返回 False。模块名非法、或传入没有父包上下文的
        相对模块名（如 ``.sub``）时同样返回 False，不抛异常。
    """
    try:
        return importlib.util.find_spec(module_name) is not None
    except (ImportError, ValueError):
        # ImportError: 父包不存在或模块名非法；ValueError: 相对模块名无上下文
        return False


def _find_host_globals(loader: Callable[[str], Any]) -> dict[str, Any] | None:
    """
    找出把 *loader* 挂成本模块 ``__getattr__`` 的那个模块（宿主），返回其全局命名空间。

    以“谁的 ``__getattr__`` 就是这个加载器”为准，而不是取调用栈上一帧：
    这样无论加载器是在宿主模块顶层直接创建，还是经某个辅助函数转手创建，都能找对宿主。
    找不到（加载器没挂到任何模块上，或挂之前被包装过）时返回 ``None``。

    Args:
        loader: :func:`create_lazy_loader` 返回的加载器函数。

    Returns:
        宿主模块的全局命名空间；找不到宿主时为 ``None``。
    """
    for module in list(sys.modules.values()):
        if getattr(module, "__getattr__", None) is loader:
            return vars(module)
    return None


def create_lazy_loader(lazy_imports: dict[str, str]) -> Callable[[str], Any]:
    """
    创建模块懒加载器。

    生成一个 __getattr__ 函数，用于实现模块属性的延迟导入。
    首次访问属性时才导入对应模块，导入后缓存进宿主模块自己的全局命名空间，
    之后访问该属性不再触发本加载器。

    Args:
        lazy_imports: 懒加载映射字典。
            - key: 属性名称
            - value: 对应的模块路径（如 "mypkg.test.t1"）

    Returns:
        Callable[[str], Any]: 可用作模块 __getattr__ 的函数。

    Example:
        在包的 __init__.py 中使用（key 是对外暴露的属性名，value 是目标模块路径）::

            from pykunlun.util.modutil import create_lazy_loader

            _LAZY_IMPORTS = {
                "test": "mypkg.test.t1",
                "test1": "mypkg.test.t2",
            }

            __getattr__ = create_lazy_loader(_LAZY_IMPORTS)

        访问 ``mypkg.test`` 时才会实际导入 ``mypkg.test.t1`` 模块，并取该模块里同名的 ``test``。
    """
    # 宿主模块的全局命名空间：首次成功加载某个属性时定位一次，之后复用
    host_globals: dict[str, Any] | None = None

    def __getattr__(name: str) -> Any:
        nonlocal host_globals
        if name not in lazy_imports:
            raise AttributeError(f"module has no attribute {name!r}")
        module = importlib.import_module(lazy_imports[name])
        value = getattr(module, name)

        # 缓存回宿主模块（而不是定义本函数的 modutil）；找不到宿主就只返回值，不往任何地方写
        if host_globals is None:
            host_globals = _find_host_globals(__getattr__)
        if host_globals is not None:
            host_globals[name] = value
        return value

    return __getattr__
