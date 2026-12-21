"""
pykunlun.util.modutil 模块导入工具的单元测试。

覆盖 :func:`import_module` 的去向判定（全程给 pip.install 打桩，不触网）：
  - 模块可导入：直接返回，不安装；
  - 模块自身（或其顶级包）缺失：按 install_name 安装后重新导入，安装失败抛 ImportError；
  - 模块已安装、只是它内部的依赖缺失：不安装，原样抛出指向该依赖的错误。

覆盖 :func:`create_lazy_loader` 的缓存落点：
  - 加载结果缓存进宿主模块自己的命名空间，再次访问不再触发导入；
  - 不写进 modutil 的命名空间，懒加载名与 modutil 既有属性重名时也不覆盖；
  - 未声明的属性抛 AttributeError；加载器没挂到模块上时照常返回值、不往任何地方写。

覆盖 :func:`is_installed` 的探测语义：
  - 已安装返回 True、未安装返回 False；探测不执行目标模块的顶层代码；
  - 相对模块名没有父包上下文时按未安装处理，返回 False 而不抛异常。
"""

import importlib
import json
import sys
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from pykunlun.system import pip
from pykunlun.util import modutil

# 测试用模块名统一加此前缀，用毕好从 sys.modules 里整批清掉
_PREFIX = "lztest_"


@pytest.fixture
def modules_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Iterator[Path]:
    """
    提供一块临时目录作为 import 根；用毕清掉测试期间导入的测试模块。
    """
    # pytest 存根未标注 syspath_prepend 的 path 参数，属上游缺陷
    monkeypatch.syspath_prepend(str(tmp_path))  # pyright: ignore[reportUnknownMemberType]
    yield tmp_path
    for name in [n for n in sys.modules if n.startswith(_PREFIX)]:
        sys.modules.pop(name, None)


def _stub_install(monkeypatch: pytest.MonkeyPatch, result: tuple[bool, str] = (True, "stub")) -> list[str]:
    """
    把 pip.install 打桩：只记录被要求安装的包名并返回指定结果，不触网。

    Returns:
        记录安装请求的列表，供用例断言。
    """
    calls: list[str] = []

    def fake_install(packages: str | list[str], *args: Any, **kwargs: Any) -> tuple[bool, str]:
        calls.append(packages if isinstance(packages, str) else ",".join(packages))
        return result

    monkeypatch.setattr(pip, "install", fake_install)
    return calls


def _make_lazy_host(root: Path, name: str, attrs: dict[str, object], via_helper: bool = False) -> None:
    """
    在临时 import 根下生成一个用懒加载器暴露 attrs 的宿主包：包的 __init__ 里挂 __getattr__，
    子模块 inner 里放真正的属性。

    via_helper 为 True 时，加载器由另一个辅助函数转手创建，而不是在宿主顶层直接创建。
    name 须带 _PREFIX 前缀，才能被 modules_dir 用例夹具一并清掉。
    """
    mapping = {attr: f"{name}.inner" for attr in attrs}
    if via_helper:
        helper = f"{name}_helper"
        (root / f"{helper}.py").write_text(
            "from pykunlun.util import modutil\n\n\n"
            f"def make() -> object:\n    return modutil.create_lazy_loader({mapping!r})\n",
            encoding="utf-8",
        )
        init = f"from {helper} import make\n\n__getattr__ = make()\n"
    else:
        init = f"from pykunlun.util import modutil\n\n__getattr__ = modutil.create_lazy_loader({mapping!r})\n"
    pkg = root / name
    pkg.mkdir()
    (pkg / "__init__.py").write_text(init, encoding="utf-8")
    # inner 用模块级 __getattr__ 暴露属性，并记录被读取的次数：加载器每走一遍，这里就加一
    (pkg / "inner.py").write_text(
        "hits = 0\n\n\n"
        f"_attrs = {attrs!r}\n\n\n"
        "def __getattr__(attr):\n"
        "    global hits\n"
        "    hits += 1\n"
        "    return _attrs[attr]\n",
        encoding="utf-8",
    )


# region ======== 模块可导入 ========
class TestImportWhenAvailable:
    """
    模块已安装时直接导入。
    """

    def test_imported_without_install(self, modules_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        直接返回模块对象，不触发安装。
        """
        (modules_dir / "lztest_ok_mod.py").write_text("VALUE = 1\n", encoding="utf-8")
        calls = _stub_install(monkeypatch)
        mod = modutil.import_module("lztest_ok_mod")
        assert mod.VALUE == 1
        assert calls == []


# endregion


# region ======== 模块自身缺失：安装 ========
class TestImportWhenModuleMissing:
    """
    缺的正是要导入的模块（或其顶级包）时才安装。
    """

    def test_missing_module_installed_then_imported(self, modules_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        模块缺失：按 install_name 安装，安装后重新导入成功。
        """
        calls: list[str] = []

        def fake_install(packages: str | list[str], *args: Any, **kwargs: Any) -> tuple[bool, str]:
            assert isinstance(packages, str)
            calls.append(packages)
            (modules_dir / "lztest_new_mod.py").write_text("VALUE = 2\n", encoding="utf-8")
            return (True, "ok")

        monkeypatch.setattr(pip, "install", fake_install)
        mod = modutil.import_module("lztest_new_mod", install_name="lztest-new-distro")
        assert mod.VALUE == 2
        assert calls == ["lztest-new-distro"]

    def test_missing_top_package_of_dotted_name(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        点分模块名缺的是顶级包：也算模块未安装，按 install_name 安装。
        """
        calls = _stub_install(monkeypatch, result=(False, "no matching distribution"))
        with pytest.raises(ImportError, match="安装"):
            modutil.import_module("lztest_absent_pkg.sub", install_name="lztest_absent_pkg")
        assert calls == ["lztest_absent_pkg"]

    def test_missing_submodule_of_installed_package(self, modules_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        包已安装但目标子模块缺失：子模块就是目标，照常按 install_name 安装。
        """
        pkg = modules_dir / "lztest_ns_pkg"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        calls = _stub_install(monkeypatch, result=(False, "no matching distribution"))
        with pytest.raises(ImportError, match="安装"):
            modutil.import_module("lztest_ns_pkg.plugin", install_name="lztest-ns-plugin")
        assert calls == ["lztest-ns-plugin"]

    def test_install_failure_raises_import_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        安装失败：抛 ImportError，原始的缺模块错误挂在 __cause__ 上。
        """
        _stub_install(monkeypatch, result=(False, "no matching distribution"))
        with pytest.raises(ImportError, match="安装 lztest_absent_mod 失败") as excinfo:
            modutil.import_module("lztest_absent_mod")
        assert isinstance(excinfo.value.__cause__, ModuleNotFoundError)


# endregion


# region ======== 模块已安装但内部依赖缺失：不安装 ========
class TestImportWhenDependencyMissing:
    """
    缺的是模块内部的依赖时，重装它无济于事，应原样抛出。
    """

    def test_dependency_missing_not_installed(self, modules_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        不调 pip；抛出的错误指向真正缺失的那个依赖。
        """
        (modules_dir / "lztest_needy_mod.py").write_text("import lztest_no_such_dependency\n", encoding="utf-8")
        calls = _stub_install(monkeypatch)
        with pytest.raises(ModuleNotFoundError, match="lztest_no_such_dependency"):
            modutil.import_module("lztest_needy_mod")
        assert calls == []

    def test_dotted_module_dependency_missing_not_installed(
        self, modules_dir: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """
        点分模块名同理。
        """
        pkg = modules_dir / "lztest_pkg"
        pkg.mkdir()
        (pkg / "__init__.py").write_text("", encoding="utf-8")
        (pkg / "needy.py").write_text("import lztest_no_such_dependency\n", encoding="utf-8")
        calls = _stub_install(monkeypatch)
        with pytest.raises(ModuleNotFoundError, match="lztest_no_such_dependency"):
            modutil.import_module("lztest_pkg.needy")
        assert calls == []


# endregion


# region ======== 懒加载器的缓存落点 ========
class TestLazyLoaderCachesIntoHost:
    """
    懒加载的结果要缓存进宿主模块，这样再次访问才不再触发加载器；不能写进定义加载器的 modutil。
    """

    def test_resolves_once_then_cached_in_host(self, modules_dir: Path) -> None:
        """
        首次访问触发导入并缓存进宿主；之后访问不再触发导入。
        """
        _make_lazy_host(modules_dir, "lztest_host", {"answer": 42})
        host = importlib.import_module("lztest_host")
        assert host.answer == 42
        assert vars(host)["answer"] == 42
        inner = importlib.import_module("lztest_host.inner")
        assert inner.hits == 1
        assert host.answer == 42
        assert inner.hits == 1

    def test_modutil_stays_clean(self, modules_dir: Path) -> None:
        """
        懒加载的属性不写进 modutil 的命名空间。
        """
        _make_lazy_host(modules_dir, "lztest_host", {"answer": 42})
        host = importlib.import_module("lztest_host")
        assert host.answer == 42
        assert "answer" not in vars(modutil)

    def test_name_clashing_with_modutil_attribute(self, modules_dir: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        懒加载名与 modutil 既有属性重名（如 log）：写进宿主，modutil 的原样保留。
        """
        _make_lazy_host(modules_dir, "lztest_host", {"log": "inner 的 log"})
        host = importlib.import_module("lztest_host")
        before = modutil.log
        # 万一回退，别让被覆盖的 modutil.log 连累后面的用例
        monkeypatch.setattr(modutil, "log", before)
        assert host.log == "inner 的 log"
        assert modutil.log is before
        assert modutil.import_module("json") is json

    def test_host_built_via_helper_function(self, modules_dir: Path) -> None:
        """
        加载器经辅助函数转手创建（不在宿主顶层直接创建）：仍能找对宿主。
        """
        _make_lazy_host(modules_dir, "lztest_host", {"answer": 7}, via_helper=True)
        host = importlib.import_module("lztest_host")
        assert host.answer == 7
        assert vars(host)["answer"] == 7
        assert "answer" not in vars(modutil)

    def test_unknown_attribute_raises(self, modules_dir: Path) -> None:
        """
        未声明的属性抛 AttributeError。
        """
        _make_lazy_host(modules_dir, "lztest_host", {"answer": 42})
        host = importlib.import_module("lztest_host")
        with pytest.raises(AttributeError, match="nope"):
            _ = host.nope

    def test_loader_not_attached_to_any_module(self) -> None:
        """
        加载器没挂到模块上时照常返回值，不往任何地方写。
        """
        loader = modutil.create_lazy_loader({"loads": "json"})
        assert loader("loads") is json.loads
        assert "loads" not in vars(modutil)
        assert "loads" not in vars(sys.modules[__name__])


# endregion


# region ======== 探测模块是否已安装 ========
class TestIsInstalled:
    """
    测试 is_installed 的探测语义（只查元数据，不导入目标模块）。
    """

    @pytest.mark.parametrize("module_name", ["json", "os.path"])
    def test_installed_module_returns_true(self, module_name: str) -> None:
        """
        标准库的顶层模块与子模块都查得到。
        """
        assert modutil.is_installed(module_name) is True

    @pytest.mark.parametrize("module_name", ["no_such_module_xyz", "no_such_pkg_xyz.sub"])
    def test_missing_module_returns_false(self, module_name: str) -> None:
        """
        不存在的模块、以及顶级包就不存在的点分名，都返回 False 而不抛异常。
        """
        assert modutil.is_installed(module_name) is False

    def test_relative_name_returns_false(self) -> None:
        """
        相对模块名没有父包上下文：按未安装处理，返回 False 而不是抛 ValueError。
        """
        assert modutil.is_installed(".sub") is False

    def test_probe_does_not_execute_target(self, modules_dir: Path) -> None:
        """
        探测不执行目标模块的顶层代码：模块一旦被执行就会写出的标记文件不存在。
        """
        pkg = modules_dir / f"{_PREFIX}probe"
        pkg.mkdir()
        (pkg / "__init__.py").write_text(
            "from pathlib import Path\nPath(__file__).with_name('imported.txt').write_text('x', encoding='utf-8')\n",
            encoding="utf-8",
        )
        assert modutil.is_installed(f"{_PREFIX}probe") is True
        assert not (pkg / "imported.txt").exists()
        assert f"{_PREFIX}probe" not in sys.modules


# endregion
