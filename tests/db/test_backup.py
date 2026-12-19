"""
pykunlun.db.rdb 备份与恢复的单元测试。

不连任何真实数据库，也不依赖 mysqldump、pg_dump：转储命令和恢复命令都用一段 Python 代码冒充，
由当前解释器以子进程运行。7z 相关用例用本机的 7z 程序，找不到时跳过。

覆盖：
  - :class:`~pykunlun.db.rdb.RdbDumpOptions`：默认值、从配置构造、从严校验、逐项覆盖；
  - :mod:`pykunlun.db.rdb.compress`：后缀、识别格式、压缩解压往返、损坏文件的报错；
  - 基类执行流程：四种格式成功；转储报错、压缩进程报错、超时、缺完成标记时失败，
    且既不留临时文件，也不动已有的备份文件；工具缺失时的提示；
  - :meth:`~pykunlun.db.rdb.RdbManager.dump` 透传新参数；
  - :class:`~pykunlun.db.rdb.SqliteBackupService`：选表、排除表、只备份结构、四种格式的恢复。
"""

import sqlite3
import subprocess
import sys
from itertools import pairwise
from pathlib import Path
from typing import ClassVar

import pytest

from pykunlun.db.rdb import (
    RdbBackupResult,
    RdbBackupService,
    RdbCfg,
    RdbDumpOptions,
    RdbDumpProgress,
    RdbManager,
    SqliteBackupService,
    backup,
    compress,
)

_SEVEN_ZIP = compress.find_seven_zip()
STDLIB_FORMATS = [compress.COMPRESS_NONE, compress.COMPRESS_GZ, compress.COMPRESS_XZ]
ALL_FORMATS = [*STDLIB_FORMATS, compress.COMPRESS_7Z]

MARKER = b"-- Dump completed on 2026-12-20  3:00:00\n"
BODY = b"x" * 300000
RAW_OK = b"-- header\n" + BODY + MARKER
STDERR_TEXT = "Couldn't find table: no_such_table"

# 冒充转储命令的几段程序，由 ``python -c`` 运行。数据让子进程自己生成，不写进命令行（有长度上限）
_WRITE_OK = f"sys.stdout.buffer.write(b'-- header\\n' + b'x' * {len(BODY)} + {MARKER!r})"
_DUMP_OK = f"import sys\n{_WRITE_OK}\n"
_DUMP_FAIL = (
    "import sys\n"
    "sys.stdout.buffer.write(b'partial data')\n"
    f"sys.stderr.buffer.write({STDERR_TEXT.encode()!r})\n"
    "sys.exit(1)\n"
)
_DUMP_NO_MARKER = "import sys\nsys.stdout.buffer.write(b'-- header only, no marker')\n"
_DUMP_HANG = "import time\ntime.sleep(60)\n"
_DUMP_SLOW = (
    "import sys, time\n"
    "for _ in range(3):\n"
    "    sys.stdout.buffer.write(b'y' * 65536)\n"
    "    sys.stdout.buffer.flush()\n"
    "    time.sleep(0.4)\n"
    f"{_WRITE_OK}\n"
)
RAW_SLOW = b"y" * (3 * 65536) + RAW_OK
_DUMP_TOUCH_WORK_DIR = (
    "import sys\nwith open(sys.argv[1] + '/credential.ini', 'w') as f:\n    f.write('secret')\n" + _DUMP_OK
)

# 冒充恢复命令的程序：把标准输入的内容写进 argv[1] 指定的文件
_RESTORE_OK = "import sys\nwith open(sys.argv[1], 'wb') as f:\n    f.write(sys.stdin.buffer.read())\n"
_RESTORE_FAIL = "import sys\nsys.stderr.buffer.write(b'unknown database')\nsys.exit(1)\n"
_RESTORE_HANG = "import time\ntime.sleep(60)\n"


class _FakeService(RdbBackupService):
    """
    用 Python 子进程冒充转储和恢复命令的备份服务。

    Class Attributes:
        dump_script: 冒充转储命令的程序。
        restore_script: 冒充恢复命令的程序。
        marker_required: 是否要求转储输出的末尾带完成标记（MySQL 的做法）。
    """

    db_type = "fake"
    tool_name = "fake-dump"
    install_hints: ClassVar[dict[str, str]] = {
        "yum": "sudo yum install fake-dump",
        "apt-get": "sudo apt-get install fake-dump",
        "windows": "从 https://example.invalid/fake-dump 下载",
    }
    dump_script = _DUMP_OK
    restore_script = _RESTORE_OK
    marker_required = False

    def __init__(self, restore_target: str = "") -> None:
        self.restore_target = restore_target

    def _resolve_tool(self) -> str | None:
        return sys.executable

    def _build_dump_command(self, cfg: RdbCfg, options: RdbDumpOptions, work_dir: str) -> list[str]:
        return [sys.executable, "-c", self.dump_script, work_dir]

    def _is_dump_complete(self, tail: bytes, options: RdbDumpOptions) -> bool:
        return not self.marker_required or MARKER in tail

    def _build_restore_command(self, cfg: RdbCfg, work_dir: str) -> list[str]:
        return [sys.executable, "-c", self.restore_script, self.restore_target]


class _MarkerCheckedService(_FakeService):
    marker_required = True


class _FailingDumpService(_FakeService):
    dump_script = _DUMP_FAIL


class _NoMarkerService(_FakeService):
    """退出码是 0，但输出的末尾没有完成标记。"""

    dump_script = _DUMP_NO_MARKER


class _NoMarkerCheckedService(_MarkerCheckedService):
    dump_script = _DUMP_NO_MARKER


class _HangingDumpService(_FakeService):
    dump_script = _DUMP_HANG


class _SlowDumpService(_FakeService):
    dump_script = _DUMP_SLOW


class _TouchWorkDirService(_FakeService):
    dump_script = _DUMP_TOUCH_WORK_DIR


class _InvalidCommandService(_FakeService):
    def _build_dump_command(self, cfg: RdbCfg, options: RdbDumpOptions, work_dir: str) -> list[str]:
        raise ValueError("数据库配置缺少 host")


class _MissingToolService(_FakeService):
    db_type = "missing-tool"
    tool_name = "no-such-dump-tool-xyz"

    def _resolve_tool(self) -> str | None:
        return None


class _MissingRestoreToolService(_FakeService):
    def _build_restore_command(self, cfg: RdbCfg, work_dir: str) -> list[str]:
        return ["no-such-restore-tool-xyz"]


FAKE_CFG = RdbCfg(db_type="fake", database="fakedb")


def _failing_7z_command(seven_zip: str, archive: Path, entry_name: str) -> list[str]:
    """
    冒充 7z 压缩命令：读完标准输入后报错退出，退出码 2。
    """
    return [
        sys.executable,
        "-c",
        "import sys\nsys.stdin.buffer.read()\nsys.stderr.buffer.write(b'disk full')\nsys.exit(2)\n",
    ]


def _read_backup(path: Path) -> bytes:
    """
    读出备份文件的内容（已解压）；7z 格式调用 7z 程序解压。
    """
    if path.name.endswith(".7z"):
        assert _SEVEN_ZIP is not None
        done = subprocess.run([_SEVEN_ZIP, "x", "-so", "-y", str(path)], capture_output=True, check=True)
        return done.stdout
    with compress.open_input(path, compress.detect_compress(path)) as source:
        return source.read()


def _leftovers(directory: Path) -> list[str]:
    """
    列出目录里的 ``.part`` 临时文件，正常应该是空的。
    """
    return [p.name for p in directory.iterdir() if p.name.endswith(backup.TEMP_SUFFIX)]


# region ======== RdbDumpOptions ========
class TestRdbDumpOptions:
    """
    测试备份设置的默认值、构造和校验。
    """

    def test_defaults(self) -> None:
        options = RdbDumpOptions()
        assert options.tables is None
        assert options.exclude_tables is None
        assert options.schema_only is False
        assert options.compress == compress.COMPRESS_GZ
        assert options.timeout is None
        assert options.extra_args == []

    def test_from_mapping_none_and_empty(self) -> None:
        assert RdbDumpOptions.from_mapping(None) == RdbDumpOptions()
        assert RdbDumpOptions.from_mapping({}) == RdbDumpOptions()

    def test_from_mapping_full(self) -> None:
        options = RdbDumpOptions.from_mapping(
            {
                "tables": [" a ", "b", " "],
                "exclude_tables": [" log "],
                "schema_only": True,
                "compress": "7z",
                "timeout": 100,
                "extra_args": [" --triggers"],
            }
        )
        assert options.tables == ["a", "b"]
        assert options.exclude_tables == ["log"]
        assert options.schema_only is True
        assert options.compress == "7z"
        assert options.timeout == 100
        assert options.extra_args == ["--triggers"]

    @pytest.mark.parametrize(
        ("data", "keyword"),
        [
            ({"table": ["a"]}, "table"),
            ({"compress": "zip"}, "zip"),
            ({"compress": 7}, "compress"),
            ({"timeout": 0}, "0"),
            ({"timeout": -5}, "-5"),
            ({"timeout": "10"}, "10"),
            ({"timeout": True}, "True"),
            ({"schema_only": "yes"}, "yes"),
            ({"tables": "a"}, "tables"),
            ({"tables": ["a", 1]}, "tables"),
            ({"extra_args": "--compact"}, "extra_args"),
        ],
    )
    def test_from_mapping_rejects_bad_values(self, data: dict[str, object], keyword: str) -> None:
        """
        配置写错时直接报错，并指出是哪个键、错在哪里，不悄悄按默认值备份。
        """
        with pytest.raises(ValueError, match=keyword):
            RdbDumpOptions.from_mapping(data)

    def test_from_cfg(self) -> None:
        assert RdbDumpOptions.from_cfg(RdbCfg()) == RdbDumpOptions()
        cfg = RdbCfg(dump_options={"compress": "xz", "exclude_tables": ["base_op_log"]})
        options = RdbDumpOptions.from_cfg(cfg)
        assert options.compress == "xz"
        assert options.exclude_tables == ["base_op_log"]

    def test_overridden(self) -> None:
        base = RdbDumpOptions(compress="xz", timeout=100, exclude_tables=["a"])
        merged = base.overridden(compress="7z", timeout=None, tables=None)
        assert merged.compress == "7z"
        assert merged.timeout == 100
        assert merged.exclude_tables == ["a"]
        assert merged.tables is None
        # 原对象不变
        assert base.compress == "xz"

    def test_overridden_rejects_unknown_field(self) -> None:
        with pytest.raises(TypeError):
            RdbDumpOptions().overridden(no_such_field=1)


# endregion


# region ======== compress ========
class TestCompress:
    """
    测试压缩格式的登记、识别和标准库格式的读写。
    """

    def test_suffix_and_detect(self) -> None:
        for format_name in ALL_FORMATS:
            suffix = compress.compress_suffix(format_name)
            path = Path("db.sql" + suffix)
            assert compress.detect_compress(path) == format_name
        assert compress.compress_suffix(compress.COMPRESS_NONE) == ""
        # 认不出的后缀按不压缩处理
        assert compress.detect_compress(Path("db.sql")) == compress.COMPRESS_NONE
        assert compress.detect_compress(Path("db.zip")) == compress.COMPRESS_NONE

    def test_unknown_format(self) -> None:
        with pytest.raises(ValueError, match="zip"):
            compress.compress_suffix("zip")

    @pytest.mark.parametrize("format_name", STDLIB_FORMATS)
    def test_round_trip(self, tmp_path: Path, format_name: str) -> None:
        path = tmp_path / f"db.sql{compress.compress_suffix(format_name)}"
        with compress.open_output(path, format_name) as sink:
            sink.write(RAW_OK[:1000])
            sink.write(RAW_OK[1000:])
        with compress.open_input(path, format_name) as source:
            assert source.read() == RAW_OK
        if format_name == compress.COMPRESS_NONE:
            assert path.read_bytes() == RAW_OK
        else:
            assert path.stat().st_size < len(RAW_OK)

    def test_truncated_gz_reports_compress_error(self, tmp_path: Path) -> None:
        """
        没写完的 gzip 文件：错误在读取时才出现，统一报 CompressError。
        """
        path = tmp_path / "db.sql.gz"
        with compress.open_output(path, compress.COMPRESS_GZ) as sink:
            sink.write(BODY)
        data = path.read_bytes()
        path.write_bytes(data[: len(data) // 2])
        with (
            pytest.raises(compress.CompressError, match="解压失败"),
            compress.open_input(path, compress.COMPRESS_GZ) as source,
        ):
            source.read()

    def test_garbage_gz_reports_compress_error(self, tmp_path: Path) -> None:
        path = tmp_path / "db.sql.gz"
        path.write_bytes(b"this is not a gzip file")
        with pytest.raises(compress.CompressError), compress.open_input(path, compress.COMPRESS_GZ) as source:
            source.read()


# endregion


# region ======== 基类执行流程：成功 ========
class TestDumpSuccess:
    """
    测试备份成功时的产物：正式文件完整，没有临时文件，结果字段正确。
    """

    @pytest.mark.parametrize("format_name", ALL_FORMATS)
    def test_each_format(self, tmp_path: Path, format_name: str) -> None:
        if format_name == compress.COMPRESS_7Z and _SEVEN_ZIP is None:
            pytest.skip("本机没有 7z 程序")
        output = tmp_path / f"db.sql{compress.compress_suffix(format_name)}"
        result = _FakeService().dump(FAKE_CFG, str(output), RdbDumpOptions(compress=format_name))

        assert result.success, result.error_message
        assert result.output_path == str(output)
        assert output.is_file()
        assert result.file_size == output.stat().st_size
        assert result.raw_size == len(RAW_OK)
        assert result.duration >= 0
        assert _leftovers(tmp_path) == []
        assert _read_backup(output) == RAW_OK

    def test_creates_parent_dirs(self, tmp_path: Path) -> None:
        output = tmp_path / "a" / "b" / "db.sql"
        result = _FakeService().dump(FAKE_CFG, str(output), RdbDumpOptions(compress="none"))
        assert result.success, result.error_message
        assert output.is_file()

    def test_replaces_existing_file_only_after_success(self, tmp_path: Path) -> None:
        """
        输出位置已有旧备份：新备份成功才替换它，失败时旧备份原样保留。
        """
        output = tmp_path / "db.sql"
        output.write_bytes(b"old backup")

        failed = _FailingDumpService().dump(FAKE_CFG, str(output), RdbDumpOptions(compress="none"))
        assert not failed.success
        assert output.read_bytes() == b"old backup"
        assert _leftovers(tmp_path) == []

        done = _FakeService().dump(FAKE_CFG, str(output), RdbDumpOptions(compress="none"))
        assert done.success, done.error_message
        assert output.read_bytes() == RAW_OK

    def test_work_dir_removed_after_dump(self, tmp_path: Path) -> None:
        """
        转储命令往临时目录里写的文件（如凭据文件），备份结束后随目录一起删除。
        """
        output = tmp_path / "db.sql"
        result = _TouchWorkDirService().dump(FAKE_CFG, str(output), RdbDumpOptions(compress="none"))
        assert result.success, result.error_message
        assert list(tmp_path.parent.glob("rdb_dump_*")) == []
        assert sorted(p.name for p in tmp_path.iterdir()) == ["db.sql"]

    def test_without_options_uses_cfg_dump_options(self, tmp_path: Path) -> None:
        output = tmp_path / "db.sql.xz"
        cfg = RdbCfg(db_type="fake", database="fakedb", dump_options={"compress": "xz"})
        result = _FakeService().dump(cfg, str(output))
        assert result.success, result.error_message
        # xz 文件头
        assert output.read_bytes()[:6] == b"\xfd7zXZ\x00"

    def test_passed_options_win_over_cfg(self, tmp_path: Path) -> None:
        output = tmp_path / "db.sql"
        cfg = RdbCfg(db_type="fake", database="fakedb", dump_options={"compress": "xz"})
        result = _FakeService().dump(cfg, str(output), RdbDumpOptions(compress="none"))
        assert result.success, result.error_message
        assert output.read_bytes() == RAW_OK

    def test_progress_callback(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        不限间隔时每读到一块数据回调一次，能拿到已导出的字节数；最后一次回调时全部数据已读完。
        """
        monkeypatch.setattr(backup, "PROGRESS_INTERVAL_SECONDS", 0)
        seen: list[RdbDumpProgress] = []
        output = tmp_path / "db.sql.gz"
        result = _SlowDumpService().dump(FAKE_CFG, str(output), RdbDumpOptions(compress="gz"), on_progress=seen.append)

        assert result.success, result.error_message
        assert len(seen) >= 2
        assert seen[0].raw_size < len(RAW_SLOW)
        assert seen[-1].raw_size == len(RAW_SLOW)
        assert seen[-1].elapsed_seconds > 0
        assert all(p.file_size >= 0 for p in seen)
        sizes = [p.raw_size for p in seen]
        assert sizes == sorted(sizes)

    def test_progress_callback_throttled(self, tmp_path: Path) -> None:
        """
        用默认间隔时，回调至多每秒一次，不会每读到一块就回调。
        """
        seen: list[RdbDumpProgress] = []
        output = tmp_path / "db.sql.gz"
        result = _SlowDumpService().dump(FAKE_CFG, str(output), RdbDumpOptions(compress="gz"), on_progress=seen.append)

        assert result.success, result.error_message
        # 整个备份 1 秒多，读到 8 块数据，回调次数远少于块数
        assert 1 <= len(seen) <= 3
        for earlier, later in pairwise(seen):
            assert later.elapsed_seconds - earlier.elapsed_seconds >= 0.9

    def test_result_dict_and_text(self) -> None:
        result = RdbBackupResult(True, "db.sql", 10, raw_size=20, duration=0.5)
        assert result.to_dict() == {
            "success": True,
            "output_path": "db.sql",
            "file_size": 10,
            "error_message": "",
            "raw_size": 20,
            "duration": 0.5,
        }
        assert "db.sql" in str(result)
        assert "失败" not in str(result)
        assert "出错原因" in str(RdbBackupResult(False, error_message="出错原因"))

    def test_class_constants_protected(self) -> None:
        service = _FakeService()
        for name in ("db_type", "tool_name", "install_hints", "DEFAULT_TIMEOUT"):
            with pytest.raises(AttributeError):
                setattr(service, name, "x")


# endregion


# region ======== 基类执行流程：失败 ========
class TestDumpFailure:
    """
    测试各种失败：都返回失败结果、带上原因，且不留临时文件、不生成正式文件。
    """

    def test_dump_process_reports_error(self, tmp_path: Path) -> None:
        """
        转储命令中途报错：它的报错原文写进结果。
        """
        output = tmp_path / "db.sql.gz"
        result = _FailingDumpService().dump(FAKE_CFG, str(output), RdbDumpOptions(compress="gz"))

        assert not result.success
        assert "转储命令执行失败" in result.error_message
        assert STDERR_TEXT in result.error_message
        assert result.output_path == ""
        assert list(tmp_path.iterdir()) == []

    def test_missing_completion_marker(self, tmp_path: Path) -> None:
        """
        转储命令退出码是 0 但末尾没有完成标记：要求标记的实现按失败处理。
        """
        output = tmp_path / "db.sql"
        result = _NoMarkerCheckedService().dump(FAKE_CFG, str(output), RdbDumpOptions(compress="none"))

        assert not result.success
        assert "完成标记" in result.error_message
        assert list(tmp_path.iterdir()) == []

    def test_completion_marker_optional(self, tmp_path: Path) -> None:
        """
        同样一段输出，不要求完成标记的实现（基类默认）算成功。
        """
        output = tmp_path / "db.sql"
        result = _NoMarkerService().dump(FAKE_CFG, str(output), RdbDumpOptions(compress="none"))
        assert result.success, result.error_message
        assert output.read_bytes() == b"-- header only, no marker"

    @pytest.mark.parametrize("format_name", [compress.COMPRESS_GZ, compress.COMPRESS_7Z])
    def test_timeout(self, tmp_path: Path, format_name: str) -> None:
        """
        转储命令卡住：到点后被杀掉，按超时处理，两种压缩格式下都不留文件。
        """
        if format_name == compress.COMPRESS_7Z and _SEVEN_ZIP is None:
            pytest.skip("本机没有 7z 程序")
        output = tmp_path / f"db.sql{compress.compress_suffix(format_name)}"
        result = _HangingDumpService().dump(FAKE_CFG, str(output), RdbDumpOptions(compress=format_name, timeout=1))

        assert not result.success
        assert "备份超时" in result.error_message
        assert result.duration < 20
        assert list(tmp_path.iterdir()) == []

    def test_compress_process_reports_error(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        7z 进程报错退出：结果里带上它的退出码和报错。
        """
        monkeypatch.setattr(compress, "find_seven_zip", lambda: "fake-7z")
        monkeypatch.setattr(compress, "seven_zip_compress_command", _failing_7z_command)
        output = tmp_path / "db.sql.7z"
        result = _FakeService().dump(FAKE_CFG, str(output), RdbDumpOptions(compress="7z"))

        assert not result.success
        assert "压缩程序执行失败" in result.error_message
        assert "disk full" in result.error_message
        assert list(tmp_path.iterdir()) == []

    def test_missing_seven_zip(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(compress, "find_seven_zip", lambda: None)
        output = tmp_path / "db.sql.7z"
        result = _FakeService().dump(FAKE_CFG, str(output), RdbDumpOptions(compress="7z"))

        assert not result.success
        assert "未找到 7z 程序" in result.error_message
        assert "yum install p7zip" in result.error_message
        assert list(tmp_path.iterdir()) == []

    def test_missing_dump_tool(self, tmp_path: Path) -> None:
        output = tmp_path / "db.sql"
        service = _MissingToolService()
        result = service.dump(RdbCfg(db_type="missing-tool"), str(output), RdbDumpOptions(compress="none"))

        assert not result.success
        assert result.error_message.startswith("未找到 no-such-dump-tool-xyz。")
        # 带上当前系统适用的那条安装命令
        assert any(hint in result.error_message for hint in service.install_hints.values())
        assert service.is_available() is False
        assert list(tmp_path.iterdir()) == []

    def test_invalid_settings(self, tmp_path: Path) -> None:
        output = tmp_path / "db.sql"
        service = _FakeService()

        bad_format = service.dump(FAKE_CFG, str(output), RdbDumpOptions(compress="zip"))
        assert not bad_format.success
        assert "不支持的压缩格式" in bad_format.error_message

        bad_timeout = service.dump(FAKE_CFG, str(output), RdbDumpOptions(timeout=0))
        assert not bad_timeout.success
        assert "超时秒数必须大于 0" in bad_timeout.error_message

        bad_cfg = RdbCfg(db_type="fake", dump_options={"no_such_key": 1})
        bad_config = service.dump(bad_cfg, str(output))
        assert not bad_config.success
        assert "no_such_key" in bad_config.error_message

        assert list(tmp_path.iterdir()) == []

    def test_command_build_error(self, tmp_path: Path) -> None:
        output = tmp_path / "db.sql"
        result = _InvalidCommandService().dump(FAKE_CFG, str(output), RdbDumpOptions(compress="none"))

        assert not result.success
        assert "数据库配置缺少 host" in result.error_message
        assert list(tmp_path.iterdir()) == []

    def test_progress_callback_error_cleans_temp_file(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        """
        进度回调自己抛错：错误原样抛给调用方，同样不留临时文件。
        """
        monkeypatch.setattr(backup, "PROGRESS_INTERVAL_SECONDS", 0)

        def boom(progress: RdbDumpProgress) -> None:
            raise RuntimeError("callback failed")

        output = tmp_path / "db.sql"
        with pytest.raises(RuntimeError, match="callback failed"):
            _FakeService().dump(FAKE_CFG, str(output), RdbDumpOptions(compress="none"), on_progress=boom)
        assert list(tmp_path.iterdir()) == []


# endregion


# region ======== 恢复 ========
class TestRestore:
    """
    测试从备份文件恢复：四种格式，以及失败时的处理。
    """

    def _backup(self, tmp_path: Path, format_name: str) -> Path:
        path = tmp_path / f"db.sql{compress.compress_suffix(format_name)}"
        result = _FakeService().dump(FAKE_CFG, str(path), RdbDumpOptions(compress=format_name))
        assert result.success, result.error_message
        return path

    @pytest.mark.parametrize("format_name", ALL_FORMATS)
    def test_each_format(self, tmp_path: Path, format_name: str) -> None:
        if format_name == compress.COMPRESS_7Z and _SEVEN_ZIP is None:
            pytest.skip("本机没有 7z 程序")
        path = self._backup(tmp_path, format_name)
        target = tmp_path / "restored.sql"
        result = _FakeService(str(target)).restore(FAKE_CFG, str(path))

        assert result.success, result.error_message
        assert result.output_path == ""
        assert result.file_size == 0
        assert target.read_bytes() == RAW_OK

    def test_missing_backup_file(self, tmp_path: Path) -> None:
        result = _FakeService().restore(FAKE_CFG, str(tmp_path / "nope.sql"))
        assert not result.success
        assert "备份文件不存在" in result.error_message

    def test_restore_process_reports_error(self, tmp_path: Path) -> None:
        """
        恢复命令读到一半就报错退出：往它标准输入的写入随之失败，但结果里要的是它自己的报错。
        """
        path = self._backup(tmp_path, compress.COMPRESS_NONE)
        service = _FakeService()
        service.restore_script = _RESTORE_FAIL
        result = service.restore(FAKE_CFG, str(path))

        assert not result.success
        assert "恢复命令执行失败" in result.error_message
        assert "unknown database" in result.error_message

    def test_restore_timeout(self, tmp_path: Path) -> None:
        path = self._backup(tmp_path, compress.COMPRESS_NONE)
        service = _FakeService()
        service.restore_script = _RESTORE_HANG
        result = service.restore(FAKE_CFG, str(path), timeout=1)

        assert not result.success
        assert "恢复超时" in result.error_message

    def test_restore_rejects_nonpositive_timeout(self, tmp_path: Path) -> None:
        path = self._backup(tmp_path, compress.COMPRESS_NONE)
        result = _FakeService().restore(FAKE_CFG, str(path), timeout=0)
        assert not result.success
        assert "超时秒数必须大于 0" in result.error_message

    def test_restore_corrupt_file(self, tmp_path: Path) -> None:
        path = tmp_path / "db.sql.gz"
        path.write_bytes(b"this is not a gzip file")
        result = _FakeService(str(tmp_path / "restored.sql")).restore(FAKE_CFG, str(path))

        assert not result.success
        assert "解压失败" in result.error_message

    def test_restore_missing_tool(self, tmp_path: Path) -> None:
        path = self._backup(tmp_path, compress.COMPRESS_NONE)
        result = _MissingRestoreToolService().restore(FAKE_CFG, str(path))

        assert not result.success
        assert result.error_message.startswith("未找到 no-such-restore-tool-xyz。")

    def test_manager_restore_refuses_readonly_cfg(self, tmp_path: Path) -> None:
        path = self._backup(tmp_path, compress.COMPRESS_NONE)
        manager = RdbManager()
        manager.register_backup_service(_FakeService())
        with pytest.raises(ValueError, match="只读"):
            manager.restore(RdbCfg(db_type="fake", read_only=True), str(path))


# endregion


# region ======== RdbManager 透传 ========
class TestManagerDump:
    """
    测试管理器把新参数原样转给备份服务。
    """

    def test_pass_through(self, tmp_path: Path) -> None:
        manager = RdbManager()
        manager.register_backup_service(_SlowDumpService())
        seen: list[RdbDumpProgress] = []
        output = tmp_path / "db.sql.xz"
        result = manager.dump(
            FAKE_CFG,
            str(output),
            RdbDumpOptions(compress="xz", timeout=60),
            verbose=True,
            on_progress=seen.append,
        )
        assert result.success, result.error_message
        assert result.raw_size == len(RAW_SLOW)

    def test_requires_db_type(self, tmp_path: Path) -> None:
        manager = RdbManager()
        manager.register_backup_service(_FakeService())
        with pytest.raises(ValueError, match="db_type"):
            manager.dump(RdbCfg(database="nodb"), str(tmp_path / "db.sql"))


# endregion


# region ======== SQLite 内置实现 ========
def _make_sqlite_db(path: Path) -> None:
    """
    建一个有两张表、一个索引、一个触发器的 SQLite 库文件。
    """
    conn = sqlite3.connect(path)
    conn.executescript(
        """
        CREATE TABLE a (id INTEGER PRIMARY KEY, name TEXT);
        CREATE TABLE b (id INTEGER PRIMARY KEY, note TEXT);
        CREATE INDEX idx_a_name ON a (name);
        CREATE TRIGGER trg_a AFTER INSERT ON a BEGIN UPDATE b SET note = 'changed'; END;
        INSERT INTO a VALUES (1, 'one'), (2, 'two');
        INSERT INTO b VALUES (1, 'first');
        """
    )
    conn.commit()
    conn.close()


def _tables_of(path: Path) -> list[str]:
    conn = sqlite3.connect(path)
    try:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE name NOT LIKE 'sqlite_%' ORDER BY name").fetchall()
        return [row[0] for row in rows]
    finally:
        conn.close()


def _rows_of(path: Path, table: str) -> list[tuple[object, ...]]:
    conn = sqlite3.connect(path)
    try:
        return conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
    finally:
        conn.close()


class TestSqliteBackup:
    """
    测试 SQLite 的内置备份与恢复，只用临时目录里的库文件。
    """

    @pytest.fixture()
    def cfg(self, tmp_path: Path) -> RdbCfg:
        path = tmp_path / "source.db"
        _make_sqlite_db(path)
        return RdbCfg(db_type="sqlite", database=str(path))

    @staticmethod
    def _dump(cfg: RdbCfg, output: Path, options: RdbDumpOptions | None = None) -> RdbBackupResult:
        plain = RdbDumpOptions(compress=compress.COMPRESS_NONE)
        return SqliteBackupService().dump(cfg, str(output), options or plain)

    @staticmethod
    def _restore(tmp_path: Path, backup: Path) -> Path:
        target = tmp_path / "restored.db"
        result = SqliteBackupService().restore(RdbCfg(db_type="sqlite", database=str(target)), str(backup))
        assert result.success, result.error_message
        return target

    def test_is_always_available(self) -> None:
        assert SqliteBackupService().is_available() is True

    def test_full_backup_and_restore(self, cfg: RdbCfg, tmp_path: Path) -> None:
        backup = tmp_path / "all.sql"
        result = self._dump(cfg, backup)

        assert result.success, result.error_message
        assert result.raw_size == backup.stat().st_size
        restored = self._restore(tmp_path, backup)
        assert _tables_of(restored) == ["a", "b", "idx_a_name", "trg_a"]
        assert _rows_of(restored, "a") == [(1, "one"), (2, "two")]
        assert _rows_of(restored, "b") == [(1, "first")]

    def test_only_selected_tables(self, cfg: RdbCfg, tmp_path: Path) -> None:
        """
        只备份表 a：带上它的索引和触发器，表 b 不在备份里。表名不分大小写。
        """
        backup = tmp_path / "only_a.sql"
        result = self._dump(cfg, backup, RdbDumpOptions(compress="none", tables=["A"]))
        assert result.success, result.error_message

        restored = self._restore(tmp_path, backup)
        assert _tables_of(restored) == ["a", "idx_a_name", "trg_a"]
        assert _rows_of(restored, "a") == [(1, "one"), (2, "two")]

    def test_excluded_tables(self, cfg: RdbCfg, tmp_path: Path) -> None:
        backup = tmp_path / "no_b.sql"
        result = self._dump(cfg, backup, RdbDumpOptions(compress="none", exclude_tables=["b"]))
        assert result.success, result.error_message

        restored = self._restore(tmp_path, backup)
        assert _tables_of(restored) == ["a", "idx_a_name", "trg_a"]
        assert _rows_of(restored, "a") == [(1, "one"), (2, "two")]

    def test_schema_only(self, cfg: RdbCfg, tmp_path: Path) -> None:
        backup = tmp_path / "schema.sql"
        result = self._dump(cfg, backup, RdbDumpOptions(compress="none", schema_only=True))
        assert result.success, result.error_message

        restored = self._restore(tmp_path, backup)
        assert _tables_of(restored) == ["a", "b", "idx_a_name", "trg_a"]
        assert _rows_of(restored, "a") == []
        assert _rows_of(restored, "b") == []

    @pytest.mark.parametrize("format_name", ALL_FORMATS)
    def test_restore_each_format(self, cfg: RdbCfg, tmp_path: Path, format_name: str) -> None:
        if format_name == compress.COMPRESS_7Z and _SEVEN_ZIP is None:
            pytest.skip("本机没有 7z 程序")
        backup = tmp_path / f"db.sql{compress.compress_suffix(format_name)}"
        result = self._dump(cfg, backup, RdbDumpOptions(compress=format_name))
        assert result.success, result.error_message
        assert backup.is_file()

        restored = self._restore(tmp_path, backup)
        assert _rows_of(restored, "a") == [(1, "one"), (2, "two")]

    def test_missing_database_file(self, tmp_path: Path) -> None:
        cfg = RdbCfg(db_type="sqlite", database=str(tmp_path / "nope.db"))
        result = self._dump(cfg, tmp_path / "db.sql")
        assert not result.success
        assert "不存在" in result.error_message
        assert list(tmp_path.iterdir()) == []

    def test_missing_seven_zip(self, cfg: RdbCfg, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(compress, "find_seven_zip", lambda: None)
        result = self._dump(cfg, tmp_path / "db.sql.7z", RdbDumpOptions(compress="7z"))
        assert not result.success
        assert "未找到 7z 程序" in result.error_message

    def test_restore_corrupt_file(self, cfg: RdbCfg, tmp_path: Path) -> None:
        path = tmp_path / "bad.sql.gz"
        path.write_bytes(b"this is not a gzip file")
        result = SqliteBackupService().restore(cfg, str(path))
        assert not result.success
        assert "SQLite 恢复失败" in result.error_message


# endregion
