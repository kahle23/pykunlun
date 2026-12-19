"""
关系型数据库备份/恢复：结果对象与策略抽象基类。

本模块把"因数据库而异"的备份/恢复差异收敛为可覆盖的钩子方法，把"放之四海皆准"
的执行/压缩逻辑统一写在 :class:`RdbBackupService` 基类。新增一种数据库的备份 = 继承本类并覆盖
少数钩子，基类的执行逻辑无需改动。

:class:`RdbBackupService` 为无状态策略服务，``cfg`` 作为 :meth:`dump` / :meth:`restore` 的
入参传入（与 :class:`RdbClient` 的 cfg-bound 风格区分），一个实例可服务任意多份
同 db_type 的配置。通常注册到 :class:`RdbManager` 按 db_type 管理。

备份的执行过程对各类数据库相同：转储的输出边读边压缩写进一个临时文件，转储和压缩都
正常结束、输出的末尾带有完成标记，才把临时文件改成正式的备份文件。
所以正式文件一旦存在，就是完整的；任何一步出错都不会留下它。
"""

import locale
import os
import shutil
import subprocess
import tempfile
import threading
import time
from abc import ABC, abstractmethod
from collections.abc import Callable, Generator
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import IO, Any, ClassVar

from pykunlun.util import cmdutil, fileutil, fmtutil, logutil

from . import compress
from .cfg import RdbCfg, RdbDumpOptions, RdbDumpProgress

log = logutil.getLogger(__name__)

#: 备份过程中临时文件的后缀，全部检查通过后才改成正式文件名。
TEMP_SUFFIX = ".part"
#: 每次从转储命令读取的字节数。读不满一块不返回，所以取小一点：转储命令出得慢时，
#: 数据也能及时写进备份文件、进度也能及时报。
CHUNK_SIZE = 64 * 1024
#: 检查完成标记时保留的输出末尾字节数。
TAIL_BYTES = 4096
#: 报错信息最多保留的字节数，取进程输出的末尾。
ERROR_TAIL_BYTES = 2000
#: 两次进度回调之间的最小间隔，单位秒。
PROGRESS_INTERVAL_SECONDS = 1.0


@dataclass
class RdbBackupResult:
    """
    备份/恢复结果。

    由 :meth:`RdbBackupService.dump` / :meth:`RdbBackupService.restore` 返回，封装操作是否成功、
    输出文件路径、文件大小及失败时的错误信息。恢复操作没有产出文件，
    ``output_path``、``file_size``、``raw_size`` 均为零值。

    Attributes:
        success: 是否成功。
        output_path: 备份文件路径（成功时；恢复时为空）。
        file_size: 备份文件大小，单位字节；恢复时为 0。
        error_message: 错误信息（失败时）。
        raw_size: 转储输出的原始大小（未压缩），单位字节。
        duration: 耗时，单位秒。
    """

    success: bool
    output_path: str = ""
    file_size: int = 0  # 备份文件大小，单位字节；恢复时为 0
    error_message: str = ""
    raw_size: int = 0  # 转储输出的原始大小（未压缩），单位字节
    duration: float = 0.0  # 耗时，单位秒

    def __str__(self) -> str:
        """
        返回给人看的结果描述。
        """
        if self.success:
            if self.output_path:
                size_str = fmtutil.format_bytes(self.file_size)
                return f"备份成功: {self.output_path} ({size_str})"
            return "恢复成功"
        return f"操作失败: {self.error_message}"

    def to_dict(self) -> dict[str, Any]:
        """
        返回可直接序列化成 JSON 的字典，字段名与属性名一致。

        Returns:
            结果的全部字段。
        """
        return asdict(self)


@dataclass
class RdbDumpContext:
    """
    一次备份进入执行阶段后，各步骤共用的参数。

    由 :meth:`RdbBackupService.dump` 在设置和工具都检查通过后创建，传给
    :meth:`RdbBackupService._run_dump`；子类覆盖 ``_run_dump`` 时按需读取，不自己创建。

    Attributes:
        cfg: 数据库配置。
        options: 本次备份的设置。
        work_dir: 本次备份的临时目录，只在这次备份期间存在，结束时整个目录自动删除。
        output: 正式的备份文件。
        temp_path: 临时文件，全部检查通过后才改成 ``output``；失败时由
            :meth:`RdbBackupService._dump_failed` 删除。
        timeout: 超时秒数。
        on_progress: 进度回调，``None`` 表示不回调。
        started: 起始时刻，由 :func:`time.monotonic` 取得。
        verbose: 是否打印详细日志。
    """

    cfg: RdbCfg
    options: RdbDumpOptions
    work_dir: str
    output: Path
    temp_path: Path
    timeout: int
    on_progress: Callable[[RdbDumpProgress], None] | None
    started: float
    verbose: bool


class _ProcessWatchdog:
    """
    到点后强杀登记的子进程（内部工具）。

    备份和恢复要边读子进程的输出边写文件，线程阻塞在读上时没法自己计时，
    所以另起一个线程到点强杀：进程被杀后管道关闭，读取结束，执行部分据此按超时处理。
    计时线程是守护线程，:meth:`cancel` 之后不再有副作用。
    """

    def __init__(self, timeout: int) -> None:
        self._timed_out = threading.Event()
        self._timer = threading.Timer(timeout, self._kill_all)
        self._timer.daemon = True
        self._processes: list[subprocess.Popen[bytes]] = []

    @property
    def timed_out(self) -> bool:
        """
        是否已经到点强杀过。
        """
        return self._timed_out.is_set()

    def start(self) -> None:
        """
        开始计时。
        """
        self._timer.start()

    def cancel(self) -> None:
        """
        取消计时，之后不再强杀任何进程。
        """
        self._timer.cancel()

    def register(self, process: subprocess.Popen[bytes]) -> None:
        """
        登记一个子进程；登记时已经到点的，立即强杀。

        Args:
            process: 由备份服务的执行部分启动的子进程。
        """
        if self._timed_out.is_set():
            with suppress(OSError):
                process.kill()
        self._processes.append(process)

    def _kill_all(self) -> None:
        self._timed_out.set()
        for process in self._processes:
            with suppress(OSError):
                process.kill()


class _ProcessOutput:
    """
    把解压进程的标准输出包装成读流（内部工具）。

    读到末尾时等待进程结束：退出码不是 0 就抛 :class:`compress.CompressError`，
    避免"数据只解压了一半却当成正常结束"。
    """

    def __init__(self, process: subprocess.Popen[bytes], stderr_file: IO[bytes], action: str) -> None:
        self._process = process
        self._stderr_file = stderr_file
        self._action = action
        self._stdout = process.stdout

    def read(self, size: int = -1, /) -> bytes:
        """
        读取最多 ``size`` 字节。

        Args:
            size: 最多读取的字节数，``-1`` 表示一直读到末尾。

        Returns:
            读到的字节；读到末尾时是空字节串。只要读到了末尾，进程一定已正常退出。

        Raises:
            compress.CompressError: 读到末尾时解压进程的退出码不是 0。
        """
        stdout = self._stdout
        if stdout is None:
            return b""
        if size < 0:
            # 不限长度时分段读：一次读完的写法没法区分"正好读完了"和"解压进程中途死了"
            chunks: list[bytes] = []
            while chunk := stdout.read(CHUNK_SIZE):
                chunks.append(chunk)
            data = b"".join(chunks)
        else:
            data = stdout.read(size)
        # 没读满就是到了末尾（文件和管道的读取都如此），这时进程必须已正常退出
        if data and len(data) == size:
            return data
        returncode = self._process.wait()
        if returncode != 0:
            raise compress.CompressError(
                f"{self._action}程序执行失败（退出码 {returncode}）: {_read_tail(self._stderr_file)}"
            )
        return data

    def close(self) -> None:
        """
        结束读取：进程还没退出的先强杀，再等它结束。
        """
        if self._process.poll() is None:
            with suppress(OSError):
                self._process.kill()
        self._process.wait()


@contextmanager
def _stderr_capture() -> Generator[IO[bytes]]:
    """
    子进程报错输出的临时文件（内部工具）。

    报错先写进文件、进程结束后再读末尾。换成管道的话，子进程报错写得多而没人读，会把它卡住。

    Yields:
        接收子进程标准错误的二进制文件，可读可定位。
    """
    with tempfile.TemporaryFile() as stderr_file:
        yield stderr_file


def _read_tail(stream: IO[bytes]) -> str:
    """
    读取流末尾的 :data:`ERROR_TAIL_BYTES` 字节并解码成文字（内部工具）。

    Args:
        stream: 可定位的二进制流，通常是子进程的报错输出文件。

    Returns:
        末尾内容的文字形式，去掉首尾空白。
    """
    size = stream.seek(0, os.SEEK_END)
    stream.seek(max(0, size - ERROR_TAIL_BYTES))
    return _decode(stream.read()).strip()


def _decode(data: bytes) -> str:
    """
    把子进程的输出解码成文字（内部工具）。

    先按 UTF-8 解，解不开再按系统编码解。中文 Windows 上系统命令的报错是 GBK 编码。

    Args:
        data: 子进程输出的原始字节。

    Returns:
        解码后的文字，解不了的字用替代符代替。
    """
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        return data.decode(locale.getpreferredencoding(False), errors="replace")


def _discard(path: Path) -> None:
    """
    删除临时文件，文件不存在时静默（内部工具）。

    Args:
        path: 要删除的文件。
    """
    with suppress(OSError):
        path.unlink(missing_ok=True)


def _file_size(path: Path) -> int:
    """
    返回文件当前的大小，文件还不存在时为 0（内部工具）。

    Args:
        path: 文件路径。

    Returns:
        大小，单位字节。
    """
    with suppress(OSError):
        return path.stat().st_size
    return 0


def _entry_name(path: Path) -> str:
    """
    返回 7z 压缩包里这份数据的名字：临时文件名去掉 ``.part`` 和压缩后缀，没有 ``.sql`` 后缀的补上（内部工具）。

    Args:
        path: 临时文件，如 ``db_20261220_030000.sql.7z.part``。

    Returns:
        解压后得到的文件名，如 ``db_20261220_030000.sql``。
    """
    stem = Path(path.name.removesuffix(TEMP_SUFFIX)).stem
    return stem if stem.endswith(".sql") else f"{stem}.sql"


class RdbBackupService(ABC):
    """
    关系型数据库备份/恢复策略抽象基类。

    每个实例代表一种数据库的备份/恢复能力，把"因数据库而异"的差异收敛为可覆盖的
    钩子方法，把"放之四海皆准"的执行/压缩逻辑统一写在本类。新增一种数据库的
    备份 = 继承本类并覆盖少数钩子，基类的执行逻辑无需改动。

    本类为无状态策略服务：``cfg`` 作为 :meth:`dump` / :meth:`restore` 的**入参**传入，
    一个实例可服务任意多份同 db_type 的配置（区别于 :class:`RdbClient` 构造时绑定一份 cfg）。

    方法分两层：

    【数据库差异钩子】—— 子类必须实现/按需覆盖
      - ``db_type``                : 数据库类型标识（如 mysql、postgresql、sqlite）。
      - ``tool_name``              : 转储工具名称（如 mysqldump、pg_dump），按它在 PATH 上找转储工具。
      - ``install_hints``          : 转储工具的安装提示，按包管理器分组；工具未安装时挑当前系统的一条给出。
      - ``_get_env``               : 执行命令所需的环境变量，默认继承当前进程的环境。
      - ``_build_dump_command``    : 构建转储命令。首个元素写 ``tool_name``，基类会换成找到的工具路径。
                                     需要落临时文件（如选项文件）就放进 ``work_dir``，命令结束后整个目录自动删除。
      - ``_is_dump_complete``      : 按转储输出的末尾判断备份是否完整，默认只看退出码。
      - ``_build_restore_command``: 构建恢复命令，SQL 经标准输入喂给它。首个元素是恢复工具名。
      - ``_check_tools``           : 检查本次备份要用的工具是否都在，默认查转储工具和（7z 格式时）7z 程序。
      - ``_run_dump``              : 备份的执行部分，默认是"启动转储命令，把输出压缩写进临时文件"。

    上述 ``db_type`` / ``tool_name`` / ``install_hints`` 在本类只作声明、没有默认值（强制子类提供），
    子类应以**类级常量**形式覆盖（如 ``db_type = 'mysql'``），与 :class:`RdbClient` 风格保持一致，
    避免逐个写 ``@property`` 的样板代码。其运行时不可修改性由 :meth:`__setattr__` 显式拦截保证
    （与 :class:`RdbClient` 同一思路）。

    【通用执行接口】—— 基类实现，调用方直接使用
      - ``dump``           : 备份模板方法。
      - ``restore``        : 恢复模板方法。

    对于不依赖命令行工具的实现（如基于 Python 内置 sqlite3 的备份），子类覆盖
    ``_check_tools`` 和 ``_run_dump``，基类的设置检查、临时文件和改名逻辑照常复用。

    通常由上层包构造后注册到 :class:`RdbManager` 按 db_type 管理，也可直接使用。
    以内置的 :class:`~pykunlun.db.rdb.sqlite_backup.SqliteBackupService` 为例::

        from pykunlun.db import RdbCfg, SqliteBackupService, SqliteClient

        cfg = RdbCfg(db_type='sqlite', database='app.db')   # SQLite 文件路径，所在目录要已存在
        client = SqliteClient(cfg)
        client.execute("CREATE TABLE IF NOT EXISTS t (id INTEGER)")
        client.execute("INSERT INTO t VALUES (1)")

        backup = SqliteBackupService()
        result = backup.dump(cfg, 'app.sql.gz')             # 输出文件的所在目录同样要已存在
        print(result)                                       # 备份成功: app.sql.gz (xxx B)
    """

    #: 命令执行默认超时秒数（dump/restore 共用）。备份时 :class:`RdbDumpOptions` 没给 ``timeout``
    #: 就用它，子类可在类级覆盖。
    DEFAULT_TIMEOUT: ClassVar[int] = 3600

    def __setattr__(self, name: str, value: Any) -> None:
        """
        拦截实例属性赋值，保护类级常量不被运行时篡改。

        - ``db_type`` / ``tool_name`` / ``install_hints``：基类以 ClassVar 声明（无默认值），
          子类用类级常量 ``db_type = 'mysql'`` 覆盖——该常量是普通字符串（非 data
          descriptor），``instance.xxx = y`` 将悄悄创建实例级遮蔽。本方法显式抛
          :class:`AttributeError` 堵住这个缺口（与 :class:`RdbClient` 同一思路）。
        - ``DEFAULT_TIMEOUT``：虽非抽象 property（有通用默认值，子类按需在**类级**覆盖），
          但同样不应在**实例级**被遮蔽——``instance.DEFAULT_TIMEOUT = 0`` 会让所有命令立即超时。
        - 其余属性（无状态策略服务通常无额外实例属性）照常赋值。

        Raises:
            AttributeError: 尝试给实例的 ``db_type`` / ``tool_name`` / ``install_hints`` /
                ``DEFAULT_TIMEOUT`` 赋值时抛出。
        """
        if name in ("db_type", "tool_name", "install_hints", "DEFAULT_TIMEOUT"):
            raise AttributeError(f"{type(self).__name__}.{name} 是实现类硬编码的类级常量，禁止运行时修改。")
        super().__setattr__(name, value)

    # region ======== 数据库差异钩子 ========
    def _get_env(self, cfg: RdbCfg) -> dict[str, str] | None:
        """
        获取执行命令时需要的环境变量。

        用于封装各数据库传递敏感信息的方式差异（如 PostgreSQL 通过
        ``PGPASSWORD`` 环境变量传递密码，而非命令行参数）。

        Args:
            cfg: 数据库配置。

        Returns:
            环境变量字典，``None`` 表示继承当前进程的环境。
        """
        return None

    #: 数据库类型标识（如 mysql、postgresql、sqlite）。
    #: 基类只声明不实现（ClassVar 无默认值），子类以类级常量提供，如 ``db_type = 'mysql'``。
    db_type: ClassVar[str]

    #: 转储工具名称（如 mysqldump、pg_dump），子类以类级常量提供，基类按它在 PATH 上查找。
    tool_name: ClassVar[str]

    #: 转储工具的安装提示：包管理器名到安装命令的映射，子类以类级常量提供。
    #: 键用包管理器的命令名（如 ``yum``、``apt-get``、``brew``），``windows`` 留给
    #: Windows 上没有 winget 和 choco 时的提示。
    install_hints: ClassVar[dict[str, str]]

    def is_available(self) -> bool:
        """
        检查备份工具是否可用（按 :attr:`tool_name` 在 PATH 中查找）。
        """
        return self._resolve_tool() is not None

    def _resolve_tool(self) -> str | None:
        """
        查找转储工具的路径（内部工具）。

        Returns:
            工具路径，找不到时为 ``None``。
        """
        return shutil.which(self.tool_name)

    def _tool_missing_message(self) -> str:
        """
        拼出"转储工具没找到"的提示，带上当前系统适用的安装命令（内部工具）。

        Returns:
            提示文字。
        """
        return f"未找到 {self.tool_name}。{cmdutil.pick_install_hint(self.install_hints)}"

    def _check_tools(self, compress_format: str) -> str | None:
        """
        检查本次备份要用的工具是否都在。

        转储命令的实现默认检查转储工具；压缩格式是 7z 时还要有 7z 程序。
        不依赖命令行工具的实现可覆盖本方法。

        Args:
            compress_format: 本次备份的压缩格式。

        Returns:
            缺的工具说明；都在时为 ``None``。
        """
        if self._resolve_tool() is None:
            return self._tool_missing_message()
        if compress_format == compress.COMPRESS_7Z and compress.find_seven_zip() is None:
            return compress.SEVENZIP_MISSING_MESSAGE
        return None

    @abstractmethod
    def _build_dump_command(self, cfg: RdbCfg, options: RdbDumpOptions, work_dir: str) -> list[str]:
        """
        构建转储命令的参数列表。

        Args:
            cfg: 数据库配置。
            options: 本次备份的设置；``tables``、``exclude_tables``、``schema_only``、
                ``extra_args`` 由子类翻译成转储工具自己的参数。
            work_dir: 本次备份的临时目录，只在这次命令执行期间存在。
                需要落临时文件（如存放密码的选项文件）就放这里，命令结束后整个目录自动删除。

        Returns:
            命令参数列表，首个元素写 :attr:`tool_name`，基类会把它换成实际找到的工具路径。
        """
        pass

    def _is_dump_complete(self, tail: bytes, options: RdbDumpOptions) -> bool:
        """
        按转储输出的末尾判断备份是否完整。

        转储进程的退出码为 0 时才会调用。有的转储工具正常结束时会写一行固定的标记，
        子类覆盖本方法去认这个标记，能多挡住一类"退出码是 0 但输出不全"的情况。
        默认只看退出码，一律返回 ``True``。

        Args:
            tail: 转储输出的末尾若干字节（未压缩）。
            options: 本次备份的设置。

        Returns:
            备份完整返回 ``True``；返回 ``False`` 时本次备份按失败处理，不生成正式文件。
        """
        return True

    @abstractmethod
    def _build_restore_command(self, cfg: RdbCfg, work_dir: str) -> list[str]:
        """
        构建恢复命令的参数列表（SQL 经标准输入喂入）。

        恢复命令通常是另一个客户端可执行文件（如 mysqldump 对应 mysql、
        pg_dump 对应 psql），从标准输入读取 SQL 文本执行。

        Args:
            cfg: 数据库配置。
            work_dir: 本次恢复的临时目录，只在这次命令执行期间存在，用途同 :meth:`_build_dump_command`。

        Returns:
            命令参数列表，首个元素是恢复工具名；整体覆盖 :meth:`restore` 的实现可返回空列表。
        """
        pass

    # endregion

    # region ======== 备份 ========
    def dump(
        self,
        cfg: RdbCfg,
        output_path: str,
        options: RdbDumpOptions | None = None,
        *,
        verbose: bool = False,
        on_progress: Callable[[RdbDumpProgress], None] | None = None,
    ) -> RdbBackupResult:
        """
        执行数据库备份（模板方法）。

        串联：解析设置 → 检查转储工具和压缩工具 → 转储输出边读边压缩写进临时文件 →
        检查退出码和完成标记 → 把临时文件改成正式的备份文件。
        任何一步出错都不留下正式文件，错误信息写进结果。

        Args:
            cfg: 数据库配置。
            output_path: 备份文件路径，父目录不存在会自动创建。已存在的同名文件会在新备份完整写出后被替换。
            options: 本次备份的设置；``None`` 表示取 ``cfg.dump_options`` 里的设置，没配置时用内置默认值。
            verbose: 是否打印详细日志（命令与环境变量自动脱敏）。
            on_progress: 进度回调，每读到一块数据调用一次，两次之间至少隔 1 秒；``None`` 表示不回调。

        Returns:
            :class:`RdbBackupResult` 备份结果。
        """
        started = time.monotonic()
        try:
            opts = options if options is not None else RdbDumpOptions.from_cfg(cfg)
        except ValueError as e:
            return RdbBackupResult(False, error_message=str(e))

        # 检查设置
        if opts.compress not in compress.COMPRESS_FORMATS:
            formats = "、".join(compress.COMPRESS_FORMATS)
            return RdbBackupResult(False, error_message=f"不支持的压缩格式: {opts.compress!r}（可选: {formats}）")
        timeout = self._timeout_of(opts)
        if timeout <= 0:
            return RdbBackupResult(False, error_message=f"超时秒数必须大于 0，实际为 {timeout}")

        # 检查工具：缺哪个就当场报错，不让一次几十分钟的转储跑到最后才失败
        missing = self._check_tools(opts.compress)
        if missing:
            return RdbBackupResult(False, error_message=missing)

        output = Path(output_path)
        temp_path = output.with_name(output.name + TEMP_SUFFIX)
        try:
            fileutil.make_parent_dirs(output)
            with tempfile.TemporaryDirectory(prefix="rdb_dump_") as work_dir:
                ctx = RdbDumpContext(cfg, opts, work_dir, output, temp_path, timeout, on_progress, started, verbose)
                return self._run_dump(ctx)
        except (OSError, ValueError) as e:
            _discard(temp_path)
            message = str(e) or f"备份执行异常: {type(e).__name__}"
            return RdbBackupResult(False, error_message=message, duration=self._elapsed(started))
        except BaseException:
            # 进度回调抛错、用户按 Ctrl-C 等：同样不留临时文件
            _discard(temp_path)
            raise

    def _timeout_of(self, options: RdbDumpOptions) -> int:
        """
        返回本次命令执行的超时秒数（内部工具）。

        Args:
            options: 备份设置。

        Returns:
            ``options.timeout``；它是 ``None`` 时用 :attr:`DEFAULT_TIMEOUT`。
        """
        return options.timeout if options.timeout is not None else self.DEFAULT_TIMEOUT

    def _run_dump(self, ctx: RdbDumpContext) -> RdbBackupResult:
        """
        备份的执行部分：启动转储命令，把它的输出压缩写进临时文件，检查通过后改成正式文件。

        Args:
            ctx: 本次备份的执行参数。

        Returns:
            备份结果。失败时临时文件已删除。
        """
        tool = self._resolve_tool()
        if tool is None:
            return self._dump_failed(ctx.temp_path, self._tool_missing_message(), 0, ctx.started)
        cmd = self._build_dump_command(ctx.cfg, ctx.options, ctx.work_dir)
        cmd[0] = tool
        env = self._get_env(ctx.cfg)
        if ctx.verbose:
            cmdutil.log_command(cmd, env, log)
        return self._execute_dump(ctx, cmd, env)

    def _execute_dump(self, ctx: RdbDumpContext, cmd: list[str], env: dict[str, str] | None) -> RdbBackupResult:
        """
        启动转储进程，把它的输出压缩写进临时文件，检查通过后改成正式文件（内部工具）。

        Args:
            ctx: 本次备份的执行参数。
            cmd: 转储命令，首个元素已是工具路径。
            env: 传给子进程的环境变量，``None`` 表示继承当前进程的环境。

        Returns:
            备份结果。失败时临时文件已删除。
        """
        raw_size = 0
        watchdog = _ProcessWatchdog(ctx.timeout)
        watchdog.start()
        try:
            with (
                self._open_output(ctx.temp_path, ctx.options.compress, watchdog) as sink,
                _stderr_capture() as stderr_file,
            ):
                process = subprocess.Popen(
                    cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=stderr_file, env=env
                )
                watchdog.register(process)
                raw_size, tail = self._pump_dump(ctx, process, sink)
                dump_stderr = _read_tail(stderr_file)
                # 压缩进程在离开 with 时才收尾，所以退出码的检查放到后面
        except (compress.CompressError, OSError, subprocess.SubprocessError) as e:
            if watchdog.timed_out:
                return self._dump_failed(ctx.temp_path, f"备份超时（超过 {ctx.timeout} 秒）", raw_size, ctx.started)
            return self._dump_failed(ctx.temp_path, f"备份执行异常: {e}", raw_size, ctx.started)
        finally:
            watchdog.cancel()

        if watchdog.timed_out:
            return self._dump_failed(ctx.temp_path, f"备份超时（超过 {ctx.timeout} 秒）", raw_size, ctx.started)
        returncode = process.returncode
        if returncode != 0:
            detail = dump_stderr or f"退出码 {returncode}"
            return self._dump_failed(ctx.temp_path, f"转储命令执行失败: {detail}", raw_size, ctx.started)
        if not self._is_dump_complete(tail, ctx.options):
            reason = f"{self.tool_name} 正常退出，但输出的末尾没有完成标记，备份文件可能不完整"
            return self._dump_failed(ctx.temp_path, reason, raw_size, ctx.started)
        return self._finish_dump(ctx, raw_size)

    def _finish_dump(self, ctx: RdbDumpContext, raw_size: int) -> RdbBackupResult:
        """
        全部检查通过，把临时文件改成正式的备份文件（内部工具）。

        Args:
            ctx: 本次备份的执行参数。
            raw_size: 转储输出的原始大小，单位字节。

        Returns:
            成功的备份结果；改名失败时是失败结果，临时文件已删除。
        """
        try:
            file_size = ctx.temp_path.stat().st_size
            os.replace(ctx.temp_path, ctx.output)
        except OSError as e:
            return self._dump_failed(ctx.temp_path, f"备份文件改名失败: {e}", raw_size, ctx.started)
        log.info("备份成功: %s", ctx.output)
        return RdbBackupResult(True, str(ctx.output), file_size, raw_size=raw_size, duration=self._elapsed(ctx.started))

    def _elapsed(self, started: float) -> float:
        """
        返回从 ``started`` 到现在经过的秒数（内部工具）。

        Args:
            started: :func:`time.monotonic` 取得的起始时刻。

        Returns:
            经过的秒数。
        """
        return round(time.monotonic() - started, 3)

    def _dump_failed(self, temp_path: Path, message: str, raw_size: int, started: float) -> RdbBackupResult:
        """
        删除临时文件并返回失败结果（内部工具）。

        Args:
            temp_path: 临时文件。
            message: 失败原因。
            raw_size: 失败前已读到的字节数。
            started: 起始时刻。

        Returns:
            失败的备份结果。
        """
        _discard(temp_path)
        log.warning("备份失败: %s", message)
        return RdbBackupResult(False, error_message=message, raw_size=raw_size, duration=self._elapsed(started))

    def _report_progress(self, ctx: RdbDumpContext, raw_size: int, last_report: float) -> float:
        """
        距上次回调满 :data:`PROGRESS_INTERVAL_SECONDS` 就回调一次（内部工具）。

        Args:
            ctx: 本次备份的执行参数。
            raw_size: 已写入的原始字节数。
            last_report: 上次回调（或开始）的时刻。

        Returns:
            下次计时用的时刻：回调过是现在，否则仍是 ``last_report``。
        """
        now = time.monotonic()
        if ctx.on_progress is not None and now - last_report >= PROGRESS_INTERVAL_SECONDS:
            ctx.on_progress(RdbDumpProgress(raw_size, _file_size(ctx.temp_path), round(now - ctx.started, 3)))
            return now
        return last_report

    def _pump_dump(
        self, ctx: RdbDumpContext, process: subprocess.Popen[bytes], sink: compress.ByteWriter
    ) -> tuple[int, bytes]:
        """
        把转储进程的输出写进备份文件（内部工具）。

        读到末尾后等转储进程退出再返回。中途出错（写不进备份文件、被中断）时强杀转储进程：
        没人读它的输出了，不杀它会一直卡在写管道上。

        Args:
            ctx: 本次备份的执行参数。
            process: 转储进程，标准输出里有数据可读。
            sink: 备份文件的写入端。

        Returns:
            ``(已读字节数, 输出的末尾若干字节)``。

        Raises:
            OSError: 写备份文件失败，比如磁盘满了、压缩进程先退出了。
        """
        stdout = process.stdout
        if stdout is None:
            raise RuntimeError("转储进程没有标准输出，无法读取备份数据")
        raw_size = 0
        tail = b""
        last_report = ctx.started
        try:
            while chunk := stdout.read(CHUNK_SIZE):
                raw_size += len(chunk)
                tail = chunk[-TAIL_BYTES:] if len(chunk) >= TAIL_BYTES else (tail + chunk)[-TAIL_BYTES:]
                sink.write(chunk)
                last_report = self._report_progress(ctx, raw_size, last_report)
        except BaseException:
            process.kill()
            raise
        process.wait()
        return raw_size, tail

    @contextmanager
    def _open_output(
        self, path: Path, format_name: str, watchdog: _ProcessWatchdog | None
    ) -> Generator[compress.ByteWriter]:
        """
        打开备份文件的写入端（内部工具）。

        标准库支持的格式直接打开文件；7z 格式启动 7z 进程，产出它的标准输入。

        Args:
            path: 要写入的文件，如 ``db.sql.7z.part``。
            format_name: 压缩格式，取值见 :data:`pykunlun.db.rdb.compress.COMPRESS_FORMATS`。
            watchdog: 负责超时强杀的看门狗，7z 进程会登记到它那里；``None`` 表示不设超时。

        Yields:
            可写的二进制流。

        Raises:
            compress.CompressError: 格式是 7z 但找不到 7z 程序。
        """
        if format_name == compress.COMPRESS_7Z:
            with self._seven_zip_output(path, watchdog) as stdin:
                yield stdin
        else:
            with compress.open_output(path, format_name) as file:
                yield file

    @contextmanager
    def _seven_zip_output(self, path: Path, watchdog: _ProcessWatchdog | None) -> Generator[compress.ByteWriter]:
        """
        启动 7z 压缩进程，产出它的标准输入；离开 ``with`` 时等它把压缩包写完（内部工具）。

        正常离开时检查它的退出码。因为别的错误离开时只做清理，不让它的报错盖住原因。

        Args:
            path: 要写入的 7z 文件。
            watchdog: 负责超时强杀的看门狗；``None`` 表示不设超时。

        Yields:
            7z 进程的标准输入。

        Raises:
            compress.CompressError: 找不到 7z 程序，或正常离开时它的退出码不是 0。
        """
        seven_zip = compress.find_seven_zip()
        if seven_zip is None:
            raise compress.CompressError(compress.SEVENZIP_MISSING_MESSAGE)
        with _stderr_capture() as stderr_file:
            cmd = compress.seven_zip_compress_command(seven_zip, path, _entry_name(path))
            process = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=stderr_file)
            stdin = process.stdin
            if stdin is None:
                process.kill()
                process.wait()
                raise RuntimeError("7z 进程没有标准输入，无法写入备份数据")
            if watchdog is not None:
                watchdog.register(process)
            try:
                yield stdin
            except BaseException:
                with suppress(OSError):
                    stdin.close()
                if process.poll() is None:
                    process.kill()
                process.wait()
                raise
            with suppress(OSError):
                stdin.close()
            returncode = process.wait()
            if returncode != 0:
                raise compress.CompressError(f"压缩程序执行失败（退出码 {returncode}）: {_read_tail(stderr_file)}")

    # endregion

    # region ======== 恢复 ========
    def restore(
        self, cfg: RdbCfg, input_path: str, verbose: bool = False, timeout: int | None = None
    ) -> RdbBackupResult:
        """
        从备份文件恢复数据库（模板方法）。

        串联：检查备份文件 → 构建恢复命令 → 按文件后缀解压 → 解压出的 SQL 经标准输入喂给恢复命令。
        支持的压缩格式与备份一致：不压缩、gzip、xz 用标准库解压，7z 调用 7-Zip 命令行程序。

        Args:
            cfg: 数据库配置。
            input_path: 备份文件路径。
            verbose: 是否打印脱敏后的命令与环境变量。
            timeout: 命令执行超时秒数，``None`` 用 :attr:`DEFAULT_TIMEOUT`。

        Returns:
            :class:`RdbBackupResult` 恢复结果（成功时 ``output_path`` 为空）。
        """
        started = time.monotonic()
        path = Path(input_path)
        if not path.is_file():
            return RdbBackupResult(False, error_message=f"备份文件不存在: {input_path}")

        actual_timeout = timeout if timeout is not None else self.DEFAULT_TIMEOUT
        if actual_timeout <= 0:
            return RdbBackupResult(False, error_message=f"超时秒数必须大于 0，实际为 {actual_timeout}")

        try:
            with tempfile.TemporaryDirectory(prefix="rdb_restore_") as work_dir:
                cmd = self._build_restore_command(cfg, work_dir)
                if not cmd:
                    return RdbBackupResult(False, error_message="当前备份服务不支持命令行恢复")
                restore_tool = shutil.which(cmd[0])
                if restore_tool is None:
                    return RdbBackupResult(False, error_message=self._tool_missing_message_for(cmd[0]))
                cmd[0] = restore_tool
                env = self._get_env(cfg)
                if verbose:
                    cmdutil.log_command(cmd, env, log)
                return self._execute_restore(cmd, env, path, actual_timeout, started)
        except (OSError, ValueError) as e:
            return RdbBackupResult(False, error_message=f"恢复执行异常: {e}", duration=self._elapsed(started))

    def _tool_missing_message_for(self, tool: str) -> str:
        """
        拼出"恢复工具没找到"的提示（内部工具）。

        恢复工具和转储工具通常来自同一个安装包，所以沿用 :attr:`install_hints`。

        Args:
            tool: 恢复工具名。

        Returns:
            提示文字。
        """
        return f"未找到 {tool}。{cmdutil.pick_install_hint(self.install_hints)}"

    def _execute_restore(
        self, cmd: list[str], env: dict[str, str] | None, path: Path, timeout: int, started: float
    ) -> RdbBackupResult:
        """
        启动恢复进程，把解压出的备份内容经标准输入喂给它（内部工具）。

        Args:
            cmd: 恢复命令，首个元素已是工具路径。
            env: 传给子进程的环境变量，``None`` 表示继承当前进程的环境。
            path: 备份文件。
            timeout: 超时秒数。
            started: 起始时刻。

        Returns:
            恢复结果。
        """
        watchdog = _ProcessWatchdog(timeout)
        watchdog.start()
        try:
            with (
                self._open_input(path, compress.detect_compress(path), watchdog) as source,
                _stderr_capture() as stderr_file,
            ):
                process = subprocess.Popen(
                    cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=stderr_file, env=env
                )
                watchdog.register(process)
                try:
                    self._feed_restore(source, process)
                except BaseException:
                    # 数据没喂完就中断了（解压失败、被中断）：恢复进程收不全数据，直接杀掉
                    if process.poll() is None:
                        process.kill()
                    process.wait()
                    raise
                # 数据喂完后等恢复进程自己跑完，它还要接着执行收到的 SQL
                process.wait()
                restore_stderr = _read_tail(stderr_file)
        except (compress.CompressError, OSError, subprocess.SubprocessError) as e:
            if watchdog.timed_out:
                return self._restore_failed(f"恢复超时（超过 {timeout} 秒）", started)
            return self._restore_failed(f"恢复执行异常: {e}", started)
        finally:
            watchdog.cancel()

        if watchdog.timed_out:
            return self._restore_failed(f"恢复超时（超过 {timeout} 秒）", started)
        returncode = process.returncode
        if returncode != 0:
            return self._restore_failed(f"恢复命令执行失败: {restore_stderr or f'退出码 {returncode}'}", started)
        log.info("恢复成功: %s", path)
        return RdbBackupResult(True, duration=self._elapsed(started))

    def _restore_failed(self, message: str, started: float) -> RdbBackupResult:
        """
        记录日志并返回失败的恢复结果（内部工具）。

        Args:
            message: 失败原因。
            started: 起始时刻。

        Returns:
            失败的恢复结果。
        """
        log.warning("恢复失败: %s", message)
        return RdbBackupResult(False, error_message=message, duration=self._elapsed(started))

    def _feed_restore(self, source: compress.ByteReader, process: subprocess.Popen[bytes]) -> None:
        """
        把解压出的内容写进恢复进程的标准输入（内部工具）。

        恢复进程提前退出时管道会断，往里写随之报错（POSIX 上是管道断裂，Windows 上是参数错误）。
        这不是要处理的错误：恢复是否成功由它的退出码决定，所以直接结束，成败留给调用方判断。
        读备份文件的错误（文件损坏、没写完）不在此列，照常抛出。

        Args:
            source: 已解压的备份内容。
            process: 恢复进程，标准输入可写。

        Raises:
            compress.CompressError: 备份文件解压失败。
        """
        stdin = process.stdin
        if stdin is None:
            raise RuntimeError("恢复进程没有标准输入，无法喂入备份数据")
        while chunk := source.read(CHUNK_SIZE):
            try:
                stdin.write(chunk)
            except OSError:
                return
        with suppress(OSError):
            stdin.close()

    @contextmanager
    def _open_input(
        self, path: Path, format_name: str, watchdog: _ProcessWatchdog | None
    ) -> Generator[compress.ByteReader]:
        """
        打开备份文件，返回已解压的读流（内部工具）。

        标准库支持的格式直接打开文件；7z 格式启动 7z 进程解压到标准输出，离开 ``with`` 时结束进程。

        Args:
            path: 备份文件。
            format_name: 压缩格式，取值见 :data:`pykunlun.db.rdb.compress.COMPRESS_FORMATS`。
            watchdog: 负责超时强杀的看门狗；7z 进程会登记到它那里，``None`` 表示不设超时。

        Yields:
            可读的二进制流。

        Raises:
            compress.CompressError: 格式是 7z 但找不到 7z 程序。
        """
        if format_name == compress.COMPRESS_7Z:
            with self._seven_zip_input(path, watchdog) as reader:
                yield reader
        else:
            with compress.open_input(path, format_name) as file:
                yield file

    @contextmanager
    def _seven_zip_input(self, path: Path, watchdog: _ProcessWatchdog | None) -> Generator[compress.ByteReader]:
        """
        启动 7z 进程把备份文件解压到标准输出；离开 ``with`` 时结束进程（内部工具）。

        读到末尾时由 :class:`_ProcessOutput` 检查进程的退出码。

        Args:
            path: 要解压的 7z 文件。
            watchdog: 负责超时强杀的看门狗；``None`` 表示不设超时。

        Yields:
            已解压的二进制读流。

        Raises:
            compress.CompressError: 找不到 7z 程序。
        """
        seven_zip = compress.find_seven_zip()
        if seven_zip is None:
            raise compress.CompressError(compress.SEVENZIP_MISSING_MESSAGE)
        with _stderr_capture() as stderr_file:
            cmd = compress.seven_zip_extract_command(seven_zip, path)
            process = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=stderr_file)
            if watchdog is not None:
                watchdog.register(process)
            reader = _ProcessOutput(process, stderr_file, "解压")
            try:
                yield reader
            finally:
                reader.close()

    # endregion
