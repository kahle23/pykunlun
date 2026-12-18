"""
pykunlun.db.rdb 实例别名功能的单元测试。

覆盖（全部用 ``:memory:`` SQLite 实例，不连任何真实数据库）：
  - :class:`~pykunlun.db.rdb.RdbCfg`：``aliases`` 默认空列表、实例间互不影响；
  - :class:`~pykunlun.db.rdb.RdbManager`：按别名 get_client、别名撞实例名/撞其他实例时跳过、
    重复注册清旧别名、unregister 清别名、配置加载器触发后重新解析、get_alias_map。
"""

from typing import Any

import pytest

from pykunlun.db.rdb import RdbCfg, RdbManager, RdbReadOnlyClient, SqliteClient


def _sqlite_cfg(**kwargs: Any) -> RdbCfg:
    """
    构造一个 ``:memory:`` SQLite 配置（注册不建连接，无外部依赖）。
    """
    kwargs.setdefault("db_type", "sqlite")
    kwargs.setdefault("database", ":memory:")
    return RdbCfg(**kwargs)


# region ======== RdbCfg.aliases ========
class TestRdbCfgAliases:
    """
    测试 RdbCfg 的 aliases 字段默认值与实例隔离。
    """

    def test_default_empty_list(self) -> None:
        assert RdbCfg().aliases == []

    def test_default_lists_independent(self) -> None:
        """
        两个实例的默认 aliases 列表互不影响（default_factory 每次新建）。
        """
        a, b = RdbCfg(), RdbCfg()
        a.aliases.append("生产库")
        assert b.aliases == []
        assert RdbCfg().aliases == []


# endregion


# region ======== RdbManager 别名解析 ========
class TestAliasResolution:
    """
    测试 RdbManager 按别名查找实例。
    """

    def _make_manager(self) -> RdbManager:
        manager = RdbManager()
        manager.register_client_class(SqliteClient)
        return manager

    def test_get_client_by_alias(self) -> None:
        manager = self._make_manager()
        manager.register("prod", _sqlite_cfg(aliases=["生产库", "线上库"]))
        manager.register("dev", _sqlite_cfg())
        assert manager.get_client("生产库") is manager.get_client("prod")
        assert manager.get_client("线上库") is manager.get_client("prod")
        assert manager.get_client("dev") is not manager.get_client("prod")

    def test_alias_stripped_and_blank_skipped(self) -> None:
        """
        别名去首尾空白；空白串不入索引。
        """
        manager = self._make_manager()
        manager.register("prod", _sqlite_cfg(aliases=["  生产库  ", "   "]))
        assert manager.get_client("生产库") is manager.get_client("prod")
        assert manager.get_alias_map() == {"prod": ["生产库"]}

    def test_alias_colliding_with_instance_name_skipped(self) -> None:
        """
        别名与已有实例名相同 → 跳过该别名（实例名优先）。
        """
        manager = self._make_manager()
        manager.register("dev", _sqlite_cfg())
        manager.register("prod", _sqlite_cfg(aliases=["dev"]))
        assert manager.get_client("dev") is manager.get_client("dev")  # 仍解析到实例 dev 本身
        assert manager._alias_registry.get("dev") is None

    def test_alias_owned_by_other_instance_skipped(self) -> None:
        """
        别名已被其他实例占用 → 跳过，先注册者优先。
        """
        manager = self._make_manager()
        manager.register("prod", _sqlite_cfg(aliases=["线上"]))
        manager.register("dev", _sqlite_cfg(aliases=["线上"]))
        assert manager.get_client("线上") is manager.get_client("prod")
        assert manager.get_alias_map() == {"prod": ["线上"], "dev": []}

    def test_instance_name_wins_over_existing_alias(self) -> None:
        """
        后注册的实例名撞上已有别名 → 移除该别名（实例名优先）。
        """
        manager = self._make_manager()
        manager.register("prod", _sqlite_cfg(aliases=["test"]))
        manager.register("test", _sqlite_cfg())
        assert manager.get_client("test") is manager.get_client("test")
        assert "test" not in manager._alias_registry

    def test_reregister_clears_old_aliases(self) -> None:
        """
        同一实例重复注册：旧别名清掉，只留新别名。
        """
        manager = self._make_manager()
        manager.register("prod", _sqlite_cfg(aliases=["旧别名"]))
        manager.register("prod", _sqlite_cfg(aliases=["新别名"]))
        assert manager.get_client("新别名") is manager.get_client("prod")
        assert "旧别名" not in manager._alias_registry
        assert manager.get_alias_map() == {"prod": ["新别名"]}

    def test_unregister_clears_aliases(self) -> None:
        manager = self._make_manager()
        manager.register("prod", _sqlite_cfg(aliases=["生产库"]))
        assert manager.unregister("prod") is True
        assert manager.get_registered_names() == []
        assert manager._alias_registry == {}
        assert manager.get_alias_map() == {}

    def test_alias_map_lists_all_instances(self) -> None:
        """
        get_alias_map 覆盖全部实例，无别名的实例对应空列表。
        """
        manager = self._make_manager()
        manager.register("prod", _sqlite_cfg(aliases=["b", "a"]))
        manager.register("dev", _sqlite_cfg())
        assert manager.get_alias_map() == {"prod": ["b", "a"], "dev": []}

    def test_unknown_name_kept_for_error_message(self) -> None:
        """
        既非实例名也非别名的名字原样保留，报错信息里展示调用方输入。
        """
        manager = self._make_manager()
        manager.register("prod", _sqlite_cfg())
        with pytest.raises(ValueError, match="未找到实例 'nope'"):
            manager.get_client("nope")
        assert manager._resolve_name("nope") == "nope"

    def test_readonly_client_alias_before_wrap(self) -> None:
        """
        只读实例被代理包裹后，别名仍指向该实例（包裹前已提取别名）。
        """
        manager = self._make_manager()
        manager.register("prod", _sqlite_cfg(read_only=True, aliases=["只读库"]))
        assert isinstance(manager.get_client("只读库"), RdbReadOnlyClient)


class TestConfigLoaderFallback:
    """
    测试 get_client 未命中时调用配置加载器、加载后重新解析别名。
    """

    def test_alias_resolved_after_loader(self) -> None:
        """
        首次调用时别名尚未登记，加载器跑完注册全部实例后须重新解析一次。
        """
        manager = RdbManager()
        manager.register_client_class(SqliteClient)
        loaded: list[str] = []

        def loader(mgr: RdbManager, name: str) -> None:
            loaded.append(name)
            mgr.register("prod", _sqlite_cfg(aliases=["生产库"]))
            mgr.register("dev", _sqlite_cfg())

        manager._config_loader = loader
        # 第一次用别名查：初始索引为空，解析不出 → 触发 loader → 重新解析命中
        client = manager.get_client("生产库")
        assert loaded == ["生产库"]
        assert client is manager.get_client("prod")
        # loader 已跑过、别名已登记：再次按别名直接命中，不再触发 loader
        assert manager.get_client("生产库") is client
        assert loaded == ["生产库"]


# endregion
