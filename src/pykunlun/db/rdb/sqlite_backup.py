"""
SQLite 备份/恢复服务（基于 Python 标准库 ``sqlite3``，无第三方依赖）。

使用内置 sqlite3 的 ``iterdump()`` 导出 SQL，无需安装额外的命令行工具，
随 :class:`RdbManager` 注册后可用。
"""

import re
import sqlite3
import time
from pathlib import Path
from typing import ClassVar

from pykunlun.util import logutil

from . import compress
from .backup import RdbBackupResult, RdbBackupService, RdbDumpContext
from .cfg import RdbCfg, RdbDumpOptions

log = logutil.getLogger(__name__)

#: 标识符的四种写法：双引号、反引号、方括号、不带引号。括号捕获标识符本身。
_NAME = r'(?:"([^"]+)"|`([^`]+)`|\[([^\]]+)\]|([A-Za-z_]\w*))'
#: 同样四种写法，但不捕获：用在不需要取值的位置。
_ANY_NAME = r'(?:"[^"]+"|`[^`]+`|\[[^\]]+\]|[A-Za-z_]\w*)'
#: ``CREATE TABLE`` / ``CREATE VIEW`` 语句：对象名就是它所属的表。
_CREATE_OBJECT = re.compile(rf"^\s*CREATE\s+(?:UNIQUE\s+)?(?:TABLE|VIEW)\s+{_NAME}", re.IGNORECASE)
#: ``CREATE INDEX`` / ``CREATE TRIGGER`` 语句：表名跟在第一个 ``ON`` 后面。
_CREATE_ON = re.compile(rf"^\s*CREATE\s+(?:UNIQUE\s+)?(?:INDEX|TRIGGER)\s+{_ANY_NAME}.*?\sON\s+{_NAME}", re.IGNORECASE)
#: ``INSERT`` / ``REPLACE`` 语句。
_INSERT = re.compile(rf"^\s*(?:INSERT|REPLACE)\s+INTO\s+{_NAME}", re.IGNORECASE)
_INSERT_PREFIX = ("INSERT", "REPLACE")


def _statement_table(statement: str) -> str | None:
    """
    返回一条语句所属的表名（内部工具）。

    Args:
        statement: :meth:`sqlite3.Connection.iterdump` 导出的一条语句。

    Returns:
        表名；事务、``PRAGMA`` 等不属于任何表的语句返回 ``None``。
    """
    for pattern in (_CREATE_OBJECT, _CREATE_ON, _INSERT):
        match = pattern.match(statement)
        if match:
            return next(group for group in match.groups() if group is not None)
    return None


class SqliteBackupService(RdbBackupService):
    """
    SQLite 备份/恢复服务（基于 Python 内置 sqlite3 模块）。

    使用内置 sqlite3 的 ``iterdump()`` 在当前进程内导出 SQL，无需安装额外的命令行工具。
    备份只覆盖 :meth:`_check_tools` 和 :meth:`_run_dump`，设置检查、临时文件、压缩和改名的逻辑沿用基类。
    恢复在当前进程内执行，整体覆盖 :meth:`RdbBackupService.restore`。
    """

    db_type: ClassVar[str] = "sqlite"
    tool_name: ClassVar[str] = "sqlite3"
    install_hints: ClassVar[dict[str, str]] = {}

    def is_available(self) -> bool:
        """
        Python 内置 sqlite3 模块，始终可用。
        """
        return True

    def _build_dump_command(self, cfg: RdbCfg, options: RdbDumpOptions, work_dir: str) -> list[str]:
        # 在当前进程内导出，不用命令行；此方法仅供接口兼容
        return []

    def _build_restore_command(self, cfg: RdbCfg, work_dir: str) -> list[str]:
        # 在当前进程内执行，不用命令行；此方法仅供接口兼容
        return []

    def _check_tools(self, compress_format: str) -> str | None:
        """
        检查本次备份要用的工具：导出不需要命令行工具，只有 7z 格式要有 7z 程序。
        """
        if compress_format == compress.COMPRESS_7Z and compress.find_seven_zip() is None:
            return compress.SEVENZIP_MISSING_MESSAGE
        return None

    def _run_dump(self, ctx: RdbDumpContext) -> RdbBackupResult:
        """
        在当前进程内导出 SQL，压缩写进临时文件。

        超时按语句检查：导出每条语句后看一眼时间，超时了就停止并按失败处理。
        """
        db_path = ctx.cfg.database
        if not db_path:
            return self._dump_failed(ctx.temp_path, "SQLite 数据库文件路径未配置", 0, ctx.started)
        if not Path(db_path).is_file():
            return self._dump_failed(ctx.temp_path, f"SQLite 数据库文件不存在: {db_path}", 0, ctx.started)
        if ctx.verbose:
            log.info("正在备份 SQLite 数据库: %s", db_path)

        include = {table.lower() for table in ctx.options.tables} if ctx.options.tables is not None else None
        exclude = {table.lower() for table in ctx.options.exclude_tables or []}
        raw_size = 0
        timed_out = False
        last_report = ctx.started
        try:
            conn = sqlite3.connect(db_path)
        except sqlite3.Error as e:
            return self._dump_failed(ctx.temp_path, f"打开 SQLite 数据库失败: {e}", 0, ctx.started)

        try:
            with self._open_output(ctx.temp_path, ctx.options.compress, None) as sink:
                for statement in conn.iterdump():
                    if not self._should_dump(statement, ctx.options, include, exclude):
                        continue
                    data = (statement + "\n").encode("utf-8")
                    raw_size += len(data)
                    sink.write(data)
                    if time.monotonic() - ctx.started > ctx.timeout:
                        timed_out = True
                        break
                    last_report = self._report_progress(ctx, raw_size, last_report)
        except (compress.CompressError, sqlite3.Error, OSError) as e:
            return self._dump_failed(ctx.temp_path, f"SQLite 备份失败: {e}", raw_size, ctx.started)
        finally:
            conn.close()

        if timed_out:
            return self._dump_failed(ctx.temp_path, f"备份超时（超过 {ctx.timeout} 秒）", raw_size, ctx.started)
        return self._finish_dump(ctx, raw_size)

    @staticmethod
    def _should_dump(statement: str, options: RdbDumpOptions, include: set[str] | None, exclude: set[str]) -> bool:
        """
        判断一条语句要不要写进备份。

        只备份结构时跳过 ``INSERT`` / ``REPLACE``。只备份指定表时，只留这些表的语句，
        以及建在它们上面的索引和触发器；排除表时去掉这些表的语句。事务、``PRAGMA`` 这类
        不属于任何表的语句一律保留。

        Args:
            statement: 导出的一条语句。
            options: 本次备份的设置。
            include: 要备份的表名（已转小写），``None`` 表示不限。
            exclude: 不备份的表名（已转小写）。

        Returns:
            写进备份返回 ``True``。
        """
        stripped = statement.lstrip().upper()
        if options.schema_only and stripped.startswith(_INSERT_PREFIX):
            return False
        table = _statement_table(statement)
        if table is None:
            return True
        if include is not None:
            return table.lower() in include
        return table.lower() not in exclude

    def restore(
        self, cfg: RdbCfg, input_path: str, verbose: bool = False, timeout: int | None = None
    ) -> RdbBackupResult:
        """
        从备份文件恢复 SQLite 数据库。

        按文件后缀识别压缩格式（不压缩、gzip、xz、7z），解压出的 SQL 按脚本文本整体执行。
        恢复在当前进程内执行，中途没法终止，所以 ``timeout`` 不生效。

        Args:
            cfg: 数据库配置。
            input_path: 备份文件路径。
            verbose: 是否打印详细日志。
            timeout: 不生效，只为与 :meth:`RdbBackupService.restore` 保持签名一致。

        Returns:
            :class:`RdbBackupResult` 恢复结果（成功时 ``output_path`` 为空）。
        """
        started = time.monotonic()
        path = Path(input_path)
        if not path.is_file():
            return RdbBackupResult(False, error_message=f"备份文件不存在: {input_path}")
        db_path = cfg.database
        if not db_path:
            return RdbBackupResult(False, error_message="SQLite 数据库文件路径未配置")

        if verbose:
            log.info("正在恢复 SQLite 数据库: %s <- %s", db_path, input_path)

        try:
            with self._open_input(path, compress.detect_compress(path), None) as source:
                sql = source.read().decode("utf-8")
            conn = sqlite3.connect(db_path)
            try:
                conn.executescript(sql)
                conn.commit()
            finally:
                conn.close()
        except (compress.CompressError, sqlite3.Error, OSError, ValueError) as e:
            log.warning("SQLite 恢复失败: %s", e)
            return RdbBackupResult(False, error_message=f"SQLite 恢复失败: {e}", duration=self._elapsed(started))

        log.info("恢复成功: %s", path)
        return RdbBackupResult(True, duration=self._elapsed(started))
