"""
命令行执行辅助：安全打印（脱敏）命令与环境变量，按系统挑选安装提示。

本模块收口"与外部命令交互"的通用辅助，避免各业务模块重复实现"脱敏后打印命令"的样板。
脱敏逻辑委托 :mod:`pykunlun.util.maskutil`，日志走 :mod:`pykunlun.util.logutil`。

:func:`log_command` 的 ``logger`` 参数由调用方按需传入，便于日志归属到业务模块
（缺省用本模块 logger）。
"""

import logging
import shutil
from collections.abc import Mapping

from pykunlun.envinfo import osenv
from pykunlun.util import logutil, maskutil

log = logutil.getLogger(__name__)

#: 挑选安装提示时依次检查的包管理器，前两个是 Windows 上的。
_PACKAGE_MANAGERS: tuple[str, ...] = ("winget", "choco", "brew", "apt-get", "dnf", "yum")
#: Windows 上 winget 和 choco 都找不到时使用的提示键。
_WINDOWS_FALLBACK_KEY = "windows"


def log_command(cmd: list[str], env: dict[str, str] | None = None, logger: logging.Logger | None = None) -> None:
    """
    打印脱敏后的命令与环境变量（用于 verbose 模式）。

    实际脱敏逻辑委托 :mod:`pykunlun.util.maskutil`：命令（``List[str]``）由命令脱敏
    策略屏蔽 ``--password=`` / ``-pXXX`` 等密码参数，环境变量（``Dict[str, str]``）
    由环境变量脱敏策略屏蔽敏感键的值。

    Args:
        cmd: 命令参数列表。
        env: 环境变量字典，``None`` 或空字典表示无环境变量。
        logger: 日志对象，``None`` 时用本模块 logger。调用方可传入业务模块自身的
            logger 使日志归属到该模块。
    """
    lg = logger or log
    lg.info(f"执行命令: {' '.join(maskutil.mask(cmd))}")
    masked_env = maskutil.mask(env)
    if masked_env:
        lg.info("环境变量: " + ", ".join(f"{k}={v}" for k, v in masked_env.items()))


def pick_install_hint(hints: Mapping[str, str]) -> str:
    """
    从按包管理器分组的安装提示里，挑出当前系统适用的那一条。

    备份依赖的命令行工具（如 mysqldump、7z）找不到时要提示怎么安装。
    不同系统用不同的包管理器，与其全部列出来让人自己挑，不如直接给对的那条：
    本机能找到哪个包管理器，就用它对应的那条；
    Windows 上 winget 和 choco 都没有时给 ``"windows"`` 那条；
    都找不到时把全部提示列出来（``"windows"`` 那条只对 Windows 有用，不列）。

    Args:
        hints: 包管理器名到安装提示的映射，例如 ``{"yum": "sudo yum install mysql"}``。
            键 ``"windows"`` 是 Windows 上找不到 winget 和 choco 时用的提示。

    Returns:
        当前系统适用的安装提示；没有适用的键时，是换行拼接的全部提示。
    """
    for manager in _PACKAGE_MANAGERS:
        if manager in hints and shutil.which(manager):
            return hints[manager]
    if osenv.is_windows() and _WINDOWS_FALLBACK_KEY in hints:
        return hints[_WINDOWS_FALLBACK_KEY]
    others = [hint for name, hint in hints.items() if name != _WINDOWS_FALLBACK_KEY]
    return "\n".join(dict.fromkeys(others or list(hints.values())))
