"""
备份文件的压缩与解压。

数据库备份支持的压缩格式在这里登记：不压缩、gzip、xz 三种用标准库实现，7z 调用 7-Zip 命令行程序。
标准库的三种格式在这里打开文件（:func:`open_output` / :func:`open_input`），
备份与恢复的执行部分只拿到"一个二进制流"，不关心格式之间的差异；
7z 格式只在这里拼出命令行（:func:`seven_zip_compress_command` / :func:`seven_zip_extract_command`），
进程的启动、写入、等待与终止由执行部分统一管理。
"""

import gzip
import lzma
import os
import shutil
import zlib
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from typing import Protocol

COMPRESS_NONE = "none"
COMPRESS_GZ = "gz"
COMPRESS_XZ = "xz"
COMPRESS_7Z = "7z"
#: 备份支持的压缩格式：``none`` 不压缩，``gz`` 与 ``xz`` 用标准库，``7z`` 调用 7-Zip 命令行程序。
COMPRESS_FORMATS: tuple[str, ...] = (COMPRESS_NONE, COMPRESS_GZ, COMPRESS_XZ, COMPRESS_7Z)

_SUFFIXES: dict[str, str] = {
    COMPRESS_NONE: "",
    COMPRESS_GZ: ".gz",
    COMPRESS_XZ: ".xz",
    COMPRESS_7Z: ".7z",
}

#: 7-Zip 命令行程序的常见名字，按这个顺序在 PATH 上查找。
SEVENZIP_TOOL_NAMES: tuple[str, ...] = ("7z", "7za", "7zz")

SEVENZIP_INSTALL_HINT: str = (
    "安装 7-Zip（按系统选一条）：\n"
    "  RHEL / CentOS：sudo yum install p7zip p7zip-plugins\n"
    "  Debian / Ubuntu：sudo apt-get install p7zip-full\n"
    "  macOS：brew install p7zip\n"
    "  Windows：从 https://www.7-zip.org/download.html 下载安装"
)

SEVENZIP_MISSING_MESSAGE: str = (
    "未找到 7z 程序（依次在 PATH 上找 7z、7za、7zz，Windows 下另查 7-Zip 的安装目录）。\n" + SEVENZIP_INSTALL_HINT
)

#: 用标准库解压一个损坏或没写完的文件时会抛的异常：``gzip`` 抛 :class:`gzip.BadGzipFile`、
#: :class:`zlib.error` 或 :class:`EOFError`，``lzma`` 抛 :class:`lzma.LZMAError` 或 :class:`EOFError`。
_DECOMPRESS_ERRORS: tuple[type[Exception], ...] = (
    gzip.BadGzipFile,
    EOFError,
    zlib.error,
    lzma.LZMAError,
)


class ByteReader(Protocol):
    """只要求 ``read`` 的二进制读流，标准库的文件对象和 7z 解压进程的输出都满足。"""

    def read(self, size: int = -1, /) -> bytes:
        """
        读取最多 ``size`` 字节，读到末尾返回空字节串。

        Args:
            size: 最多读取的字节数，``-1`` 表示一直读到末尾。

        Returns:
            读到的字节。
        """
        ...


class ByteWriter(Protocol):
    """只要求 ``write`` 的二进制写流，标准库的文件对象和 7z 压缩进程的输入都满足。"""

    def write(self, data: bytes, /) -> int:
        """
        写入字节。

        Args:
            data: 要写入的字节。

        Returns:
            写入的字节数。
        """
        ...


class CompressError(Exception):
    """压缩或解压没有完成：7z 程序找不到、7z 程序运行后返回了错误，或备份文件损坏、没写完。"""


def compress_suffix(compress: str) -> str:
    """
    返回压缩格式对应的文件后缀，不压缩时为空串。

    Args:
        compress: 压缩格式，取值见 :data:`COMPRESS_FORMATS`。

    Returns:
        形如 ``".gz"`` 的后缀。

    Raises:
        ValueError: 压缩格式不支持时抛出。
    """
    suffix = _SUFFIXES.get(compress)
    if suffix is None:
        raise ValueError(f"不支持的压缩格式: {compress!r}（可选: {'、'.join(COMPRESS_FORMATS)}）")
    return suffix


def detect_compress(path: Path) -> str:
    """
    按文件后缀判断备份文件的压缩格式，认不出的后缀按不压缩处理。

    Args:
        path: 备份文件路径。

    Returns:
        压缩格式，取值见 :data:`COMPRESS_FORMATS`。
    """
    for compress, suffix in _SUFFIXES.items():
        if suffix and path.name.endswith(suffix):
            return compress
    return COMPRESS_NONE


def find_seven_zip() -> str | None:
    """
    查找 7-Zip 命令行程序。

    先按 :data:`SEVENZIP_TOOL_NAMES` 的顺序在 PATH 上找；Windows 上 7-Zip 安装后默认不加入 PATH，
    所以再补查 ``%ProgramFiles%\\7-Zip\\7z.exe``。

    Returns:
        程序路径，找不到时为 ``None``。
    """
    for name in SEVENZIP_TOOL_NAMES:
        found = shutil.which(name)
        if found is not None:
            return found

    for env_name in ("ProgramFiles", "ProgramW6432"):
        base = os.environ.get(env_name)
        if base:
            candidate = Path(base) / "7-Zip" / "7z.exe"
            if candidate.is_file():
                return str(candidate)
    return None


def seven_zip_compress_command(seven_zip: str, archive: Path, entry_name: str) -> list[str]:
    """
    拼出"从标准输入读数据、压成 7z 文件"的命令行。

    调用方把数据写进这个进程的标准输入，写完关闭；进程正常退出后 ``archive`` 才完整。
    命令行里关掉了普通输出和进度输出，只有报错走标准错误。

    Args:
        seven_zip: 7z 程序的路径。
        archive: 要生成的 7z 文件。
        entry_name: 压缩包里这份数据的名字，解压后就是文件名。

    Returns:
        命令行参数列表。
    """
    return [seven_zip, "a", "-t7z", "-y", "-bso0", "-bsp0", "-bse2", f"-si{entry_name}", str(archive)]


def seven_zip_extract_command(seven_zip: str, archive: Path) -> list[str]:
    """
    拼出"把 7z 文件的内容解压到标准输出"的命令行。

    命令行里关掉了普通输出和进度输出，只有报错走标准错误。

    Args:
        seven_zip: 7z 程序的路径。
        archive: 要解压的 7z 文件。

    Returns:
        命令行参数列表。
    """
    return [seven_zip, "x", "-so", "-y", "-bso0", "-bsp0", "-bse2", str(archive)]


@contextmanager
def open_output(path: Path, compress: str) -> Generator[ByteWriter]:
    """
    打开备份文件的写入端，往里写的字节按 ``compress`` 压缩后落到文件（7z 格式除外）。

    7z 格式要启动 7z 进程，不在这里，见 :class:`pykunlun.db.rdb.backup.RdbBackupService`。

    Args:
        path: 要写入的文件。
        compress: 压缩格式：``none``、``gz`` 或 ``xz``。

    Yields:
        可写的二进制流。
    """
    if compress == COMPRESS_GZ:
        with gzip.open(path, "wb") as file:
            yield file
    elif compress == COMPRESS_XZ:
        with lzma.open(path, "wb") as file:
            yield file
    else:
        with open(path, "wb") as file:
            yield file


@contextmanager
def open_input(path: Path, compress: str) -> Generator[ByteReader]:
    """
    打开备份文件，读出的字节已按 ``compress`` 解压（7z 格式除外）。

    7z 格式要启动 7z 进程，不在这里，见 :class:`pykunlun.db.rdb.backup.RdbBackupService`。

    Args:
        path: 备份文件。
        compress: 压缩格式：``none``、``gz`` 或 ``xz``。

    Yields:
        已解压的二进制读流。

    Raises:
        CompressError: 读取时发现备份文件损坏或没写完。
    """
    try:
        if compress == COMPRESS_GZ:
            with gzip.open(path, "rb") as file:
                yield file
        elif compress == COMPRESS_XZ:
            with lzma.open(path, "rb") as file:
                yield file
        else:
            with open(path, "rb") as file:
                yield file
    except _DECOMPRESS_ERRORS as e:
        # 读到一半才发现文件有问题时，错误是从使用方的代码里抛进来的，在这里统一转成 CompressError
        raise CompressError(f"备份文件解压失败，文件可能损坏或没写完: {e}") from e
