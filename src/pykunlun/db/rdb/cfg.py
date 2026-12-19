"""
关系型数据库连接配置与备份设置。

:class:`RdbCfg` 封装数据库连接所需的所有参数，支持多种数据库类型。
它是纯数据容器，自身不做任何校验；各数据库的校验与默认值补全交由
:meth:`pykunlun.db.rdb.client.RdbClient._validate_and_prepare_cfg`
在构造客户端实例时自动完成。

:class:`RdbDumpOptions` 是一次备份的设置，既可由调用方直接传入，也可写在实例配置的
``dump_options`` 字段里。
"""

from collections.abc import Mapping
from dataclasses import dataclass, field, fields, replace
from typing import Any, cast

from .compress import COMPRESS_FORMATS, COMPRESS_GZ


@dataclass
class RdbCfg:
    """
    SQL 数据库连接配置。

    封装数据库连接所需的所有参数，支持多种数据库类型。
    所有字段均可选（默认 ``None`` 表示未设置），
    必填性与默认值交由各 :class:`RdbClient` 实现的 :meth:`~RdbClient._validate_and_prepare_cfg`
    在构造客户端时校验与补全，
    便于仅需少量参数的数据库（如 SQLite，仅需 :attr:`database`）使用。

    Attributes:
        host: 服务器地址。
        port: 服务端口。
        username: 用户名。
        password: 密码。
        database: 数据库名称；对文件型数据库（如 SQLite）为数据库文件路径。
        db_type: 数据库类型标识，如 ``mysql``、``postgresql``、``sqlite``；
            省略（``None``）时由所构造的实现类 :attr:`~RdbClient.db_type` 推导，显式传入则校验一致性。
        charset: 数据库字符集；
            省略时由实现类按数据库类型补全默认（如 MySQL ``utf8mb4``、PostgreSQL ``utf8``），无默认则用驱动默认。
        validation_query: 连接探活 SQL；省略时补全为 ``SELECT 1``。
        read_only: 是否以只读方式打开连接（默认 ``False``）。
            适用于查询外部正在写入的库（如其他进程的 SQLite 文件库），避免误写、避免锁库。
            各驱动按自身方式支持：
              - SQLite：用 URI ``file:<path>?mode=ro`` 打开（连不存在的库会失败而非创建），
                由数据库引擎自身拒绝任何写操作；``:memory:`` 内存库忽略此选项（内存库不支持只读）。
              - MySQL / PostgreSQL 等网络库：驱动连接层无法指定只读，由 :class:`RdbManager` 在注册时
                自动用 :class:`RdbReadOnlyClient` 代理包裹真实客户端，于客户端层解析 SQL 首动词，
                命中写操作（INSERT/UPDATE/DELETE/CREATE/DROP/...）即拒绝；为启发式拦截，非数据库级权限保障。
        aliases: 实例别名列表（默认空列表）。
            供 :class:`RdbManager` 按别名查找实例：注册实例时登记进别名索引，
            之后 :meth:`RdbManager.get_client` / :meth:`RdbManager.query` / :meth:`RdbManager.execute`
            既可用实例名也可用别名定位实例。仅为本库内的名字映射用，**不参与数据库连接**，
            不会被传给任何数据库驱动。
        dump_options: 备份设置（默认 ``None``），内容是 :class:`RdbDumpOptions` 各字段名到取值的映射。
            只在备份时由 :meth:`RdbBackupService.dump` 读取，**不参与数据库连接**，不会被传给任何数据库驱动。
            省略或为 ``None`` 时全部取 :class:`RdbDumpOptions` 的内置默认值。

    校验策略：RdbCfg 为纯数据容器，自身不做任何校验；
    各数据库的校验与默认值补全（必填字段差异）
    交由 :meth:`RdbClient._validate_and_prepare_cfg` 在构造客户端实例时自动完成。
    """

    db_type: str | None = None
    charset: str | None = None
    host: str | None = None
    port: int | None = None
    username: str | None = None
    password: str | None = None
    database: str | None = None
    validation_query: str | None = None
    read_only: bool = False
    aliases: list[str] = field(default_factory=list[str])
    dump_options: dict[str, Any] | None = None  # 备份设置，字段同 RdbDumpOptions；None 表示用内置默认值


@dataclass
class RdbDumpOptions:
    """
    一次数据库备份的设置。

    设置有三个来源，优先级从高到低：调用方直接传入的本类实例 > 数据库配置里的
    :attr:`RdbCfg.dump_options` > 这里的内置默认值。
    :meth:`pykunlun.db.rdb.backup.RdbBackupService.dump`
    收到实例就按它执行，没收到才读 ``dump_options``；要把前两者逐项合并（调用方只写了其中几项时）
    用 :meth:`overridden`。不写任何配置也能备份：全库、gzip 压缩、超时 3600 秒。

    Attributes:
        tables: 只备份这些表；``None`` 表示不限。
        exclude_tables: 不备份这些表；``None`` 表示不排除。
        schema_only: 只备份结构，不备份数据（默认 ``False``）。
        compress: 压缩格式，取值见 :data:`pykunlun.db.rdb.compress.COMPRESS_FORMATS`。
        timeout: 转储命令的超时秒数；``None`` 表示用备份服务的 ``DEFAULT_TIMEOUT``（默认 3600）。
        extra_args: 追加给转储命令的参数，排在内置参数之后。
    """

    tables: list[str] | None = None  # 只备份这些表；None 表示不限
    exclude_tables: list[str] | None = None  # 不备份这些表；None 表示不排除
    schema_only: bool = False  # 只备份结构，不备份数据
    compress: str = COMPRESS_GZ  # 压缩格式：none / gz / xz / 7z
    timeout: int | None = None  # 转储命令的超时秒数；None 用备份服务的 DEFAULT_TIMEOUT
    extra_args: list[str] = field(default_factory=list[str])  # 追加给转储命令的参数

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any] | None) -> "RdbDumpOptions":
        """
        从配置里的 ``dump_options`` 内容构造备份设置。

        校验从严：出现不认识的键、取值类型不对、压缩格式不支持时直接报错，不静默忽略。
        写错一个键就悄悄按默认值备份（比如想排除的表没排除），比当场报错更难发现。

        Args:
            data: ``dump_options`` 的内容；``None`` 或空映射时全部取内置默认值。

        Returns:
            备份设置。

        Raises:
            ValueError: 含不认识的键、取值类型不对或压缩格式不支持时抛出。
        """
        if not data:
            return cls()

        known = {f.name for f in fields(cls)}
        unknown = sorted(set(data) - known)
        if unknown:
            raise ValueError(f"备份设置里有不认识的键: {', '.join(unknown)}（可用的键: {', '.join(sorted(known))}）")

        kwargs: dict[str, Any] = {}
        for name in ("tables", "exclude_tables", "extra_args"):
            value = data.get(name)
            if value is not None:
                kwargs[name] = _string_list(value, name)

        schema_only = data.get("schema_only")
        if schema_only is not None:
            if not isinstance(schema_only, bool):
                raise ValueError(f"备份设置 schema_only 应为布尔值，实际为 {schema_only!r}")
            kwargs["schema_only"] = schema_only

        format_name = data.get("compress")
        if format_name is not None:
            if not isinstance(format_name, str) or format_name not in COMPRESS_FORMATS:
                raise ValueError(f"备份设置 compress 只能是 {'、'.join(COMPRESS_FORMATS)} 之一，实际为 {format_name!r}")
            kwargs["compress"] = format_name

        timeout = data.get("timeout")
        if timeout is not None:
            if isinstance(timeout, bool) or not isinstance(timeout, int) or timeout <= 0:
                raise ValueError(f"备份设置 timeout 应为大于 0 的整数（秒），实际为 {timeout!r}")
            kwargs["timeout"] = timeout

        return cls(**kwargs)

    @classmethod
    def from_cfg(cls, cfg: RdbCfg) -> "RdbDumpOptions":
        """
        取实例配置里的备份设置，没配置时全部取内置默认值。

        Args:
            cfg: 数据库配置。

        Returns:
            备份设置。

        Raises:
            ValueError: ``cfg.dump_options`` 内容有误时抛出，见 :meth:`from_mapping`。
        """
        return cls.from_mapping(cfg.dump_options)

    def overridden(self, **changes: Any) -> "RdbDumpOptions":
        """
        返回一份替换了部分设置的新对象，原对象不变。

        值为 ``None`` 的项表示"没有指定"，保持原样；其余项按传入值替换。
        命令行参数覆盖实例配置时用：命令行没写的选项解析出来是 ``None``。

        Args:
            **changes: 要替换的字段名和新值。

        Returns:
            新的备份设置。

        Raises:
            TypeError: 出现本类没有的字段名时抛出。
        """
        return replace(self, **{name: value for name, value in changes.items() if value is not None})


@dataclass
class RdbDumpProgress:
    """
    备份过程中的进度快照，作为参数传给 :meth:`RdbBackupService.dump` 的 ``on_progress`` 回调。

    Attributes:
        raw_size: 转储命令已输出的字节数（未压缩）。
        file_size: 备份文件当前的大小，单位字节；压缩格式下会小于 ``raw_size``。
        elapsed_seconds: 已用时间，单位秒。
    """

    raw_size: int = 0  # 转储命令已输出的字节数（未压缩）
    file_size: int = 0  # 备份文件当前的大小，单位字节
    elapsed_seconds: float = 0.0  # 已用时间，单位秒


def _string_list(value: Any, name: str) -> list[str]:
    """
    校验配置里的字符串数组字段，并去掉每项首尾的空白（内部工具）。

    Args:
        value: 配置里的原始取值。
        name: 字段名，用在报错信息里。

    Returns:
        去掉空白后的字符串列表。

    Raises:
        ValueError: 取值不是字符串数组时抛出。
    """
    if not isinstance(value, list):
        raise ValueError(f"备份设置 {name} 应为字符串数组，实际为 {value!r}")  # noqa: TRY004
    items: list[str] = []
    for item in cast("list[object]", value):
        if not isinstance(item, str):
            raise ValueError(f"备份设置 {name} 应为字符串数组，其中有一项不是字符串: {item!r}")  # noqa: TRY004
        if item.strip():
            items.append(item.strip())
    return items
