"""
pykunlun.util.cmdutil 的单元测试：按系统挑安装提示。

:meth:`~pykunlun.util.cmdutil.pick_install_hint` 用来在工具没装时给出当前系统的安装命令。
本机有哪些包管理器不确定，用例里都把"查找程序"和"判断系统"换成假的。
"""

import shutil
from collections.abc import Callable

import pytest

from pykunlun.envinfo import osenv
from pykunlun.util import cmdutil

HINTS = {
    "winget": "winget install fake",
    "choco": "choco install fake",
    "brew": "brew install fake",
    "apt-get": "sudo apt-get install fake",
    "yum": "sudo yum install fake",
    "windows": "从 https://example.invalid 下载安装",
}


def _fake_which(*names: str) -> Callable[[str], str | None]:
    """
    返回"在 PATH 上找程序"的假实现，只认 ``names`` 里列的这几个。
    """
    found = frozenset(names)

    def which(name: str) -> str | None:
        return f"/usr/bin/{name}" if name in found else None

    return which


def _install_fake_which(monkeypatch: pytest.MonkeyPatch, *names: str) -> None:
    monkeypatch.setattr(shutil, "which", _fake_which(*names))


def test_picks_first_manager_found(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_which(monkeypatch, "yum", "choco")
    assert cmdutil.pick_install_hint(HINTS) == "choco install fake"


def test_skips_manager_without_hint(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    先找到的包管理器没有对应的提示，就往后找有提示的那个。
    """
    _install_fake_which(monkeypatch, "dnf", "apt-get")
    assert cmdutil.pick_install_hint(HINTS) == "sudo apt-get install fake"


def test_windows_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    Windows 上 winget 和 choco 都没有：给 ``windows`` 那条。
    """
    _install_fake_which(monkeypatch)
    monkeypatch.setattr(osenv, "is_windows", lambda: True)
    assert cmdutil.pick_install_hint(HINTS) == HINTS["windows"]


def test_lists_all_when_nothing_matches(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    没有包管理器可用、也不是 Windows：把全部提示按顺序列出来，Windows 专用那条不列。
    """
    _install_fake_which(monkeypatch)
    monkeypatch.setattr(osenv, "is_windows", lambda: False)
    listed = cmdutil.pick_install_hint(HINTS).splitlines()
    assert listed == [HINTS[name] for name in ("winget", "choco", "brew", "apt-get", "yum")]


def test_only_windows_hint_is_still_listed(monkeypatch: pytest.MonkeyPatch) -> None:
    """
    只有一条 Windows 提示、而当前不是 Windows：宁可列出来，也不返回空串。
    """
    _install_fake_which(monkeypatch)
    monkeypatch.setattr(osenv, "is_windows", lambda: False)
    assert cmdutil.pick_install_hint({"windows": HINTS["windows"]}) == HINTS["windows"]


def test_same_hint_listed_once(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_fake_which(monkeypatch)
    monkeypatch.setattr(osenv, "is_windows", lambda: False)
    assert cmdutil.pick_install_hint({"yum": "install fake", "apt-get": "install fake"}) == "install fake"
