"""
动作管理器模块。

提供 :class:`ActionManager`：动作（任意可调用对象）的注册、查找、执行能力。
"""

import fnmatch
import threading
from collections.abc import Callable
from typing import Any


class ActionManager:
    """
    动作管理器。

    提供动作（Action）的注册、取消注册、获取和执行能力。每个动作由 name 唯一标识，
    支持按通配符模式查询动作名称；注册允许覆盖同名动作并返回被覆盖的旧动作
    （可用于「包装增强后回注册」的热替换）。

    动作为任意可调用对象（``Callable[..., Any]``），入参与返回值由调用方自行约定。
    管理器可多实例，各自持有独立的动作表，互不串扰。

    线程安全：内部使用 ``threading.Lock`` 保护动作表，所有公开方法均可在多线程
    环境下安全调用；:meth:`execute` 仅在锁内完成动作查找、在锁外调用动作本体
    （避免业务回调中再次访问动作表造成死锁）。

    用法示例::

        from pykunlun.action import ActionManager

        def query_ip(ip):                 # 动作就是普通可调用对象，入参和返回值自己约定
            return {'ip': ip, 'region': '内网'}

        def query_ip_v2(ip):
            return {'ip': ip, 'region': '内网', 'version': 2}

        manager = ActionManager()

        # 1) 注册动作；实现可替换——覆盖注册返回旧实现
        manager.register('ip.query', query_ip)
        old = manager.register('ip.query', query_ip_v2)   # old is query_ip

        # 2) 统一门面执行
        result = manager.execute('ip.query', '1.2.3.4')   # 走的是后注册的 query_ip_v2

        # 3) 通配符查询已注册的动作名
        names = manager.get_names('ip.*')                 # ['ip.query']
    """

    def __init__(self) -> None:
        """
        初始化动作管理器，创建空的动作注册表和线程锁。
        """
        self._actions: dict[str, Callable[..., Any]] = {}
        self._lock = threading.Lock()

    # region ======== 内部工具 ========
    @staticmethod
    def _resolve_name(name: str | None) -> str:
        """
        解析动作名称：去除前后空格，且不能为空。

        Args:
            name: 原始名称。

        Returns:
            strip 后的名称。

        Raises:
            ValueError: name 为 None 或空白字符串时抛出。
        """
        if name is None:
            raise ValueError("动作名称 name 不能为空")
        stripped = name.strip()
        if not stripped:
            raise ValueError("动作名称 name 不能为空")
        return stripped

    def _match_names_unlocked(self, name_pattern: str | None) -> list[str]:
        """
        无锁版名称匹配（调用方必须已持有 ``self._lock``）。

        Args:
            name_pattern: 名称匹配模式，支持通配符（* ?）；为 None 时匹配全部。

        Returns:
            匹配到的动作名称列表（按名称升序排序）。
        """
        if name_pattern is None:
            return sorted(self._actions.keys())
        return sorted(fnmatch.filter(self._actions.keys(), name_pattern))

    # endregion

    # region ======== 注册表维护 ========
    def register(
        self,
        name: str,
        action_obj: Callable[..., Any],
    ) -> Callable[..., Any] | None:
        """
        注册动作（允许覆盖同名动作）。

        Args:
            name: 动作名称；不能为空，前后空格会被去除。
            action_obj: 可调用对象。

        Returns:
            被覆盖的旧动作；无旧值时为 None。

        Raises:
            TypeError: action_obj 不可调用时抛出。
            ValueError: name 为空时抛出。
        """
        if not callable(action_obj):
            raise TypeError(f"action 必须是可调用对象，实际类型: {type(action_obj)}")
        name = self._resolve_name(name)
        with self._lock:
            old = self._actions.get(name)
            self._actions[name] = action_obj
            return old

    def unregister(self, name: str) -> Callable[..., Any] | None:
        """
        取消注册动作。

        Args:
            name: 动作名称；不能为空，前后空格会被去除。

        Returns:
            被移除的动作；不存在时为 None。

        Raises:
            ValueError: name 为空时抛出。
        """
        name = self._resolve_name(name)
        with self._lock:
            return self._actions.pop(name, None)

    # endregion

    # region ======== 查询 ========
    def get_action(self, name: str) -> Callable[..., Any] | None:
        """
        获取指定动作。

        Args:
            name: 动作名称；不能为空，前后空格会被去除。

        Returns:
            动作对象；不存在时为 None。

        Raises:
            ValueError: name 为空时抛出。
        """
        name = self._resolve_name(name)
        with self._lock:
            return self._actions.get(name)

    def has_action(self, name: str) -> bool:
        """
        判断动作是否存在。

        Args:
            name: 动作名称；不能为空，前后空格会被去除。

        Returns:
            存在返回 True，否则 False。

        Raises:
            ValueError: name 为空时抛出。
        """
        name = self._resolve_name(name)
        with self._lock:
            return name in self._actions

    def get_names(self, name_pattern: str | None = None) -> list[str]:
        """
        获取匹配的动作名称列表。

        Args:
            name_pattern: 名称匹配模式（支持通配符 * ?）。若为 None，返回全部。

        Returns:
            匹配到的动作名称列表（按名称排序）。
        """
        with self._lock:
            return self._match_names_unlocked(name_pattern)

    # endregion

    # region ======== 清理与执行 ========
    def clear(self, name_pattern: str | None = None) -> int:
        """
        清空动作。

        Args:
            name_pattern: 名称匹配模式。若为 None，清空全部。

        Returns:
            实际清除的动作数量。
        """
        with self._lock:
            if name_pattern is None:
                count = len(self._actions)
                self._actions.clear()
                return count
            names = self._match_names_unlocked(name_pattern)
            for name in names:
                self._actions.pop(name, None)
            return len(names)

    def execute(
        self,
        name: str,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        """
        执行单个动作。

        执行时不在锁内调用动作本体（避免业务回调中再次访问动作表造成死锁），
        仅在锁内完成动作对象的查找。

        Args:
            name: 动作名称；不能为空，前后空格会被去除。
            *args: 透传给动作的位置参数。
            **kwargs: 透传给动作的关键字参数。

        Returns:
            执行结果。

        Raises:
            ValueError: name 为空时抛出。
            KeyError: 动作不存在时抛出。
        """
        name = self._resolve_name(name)
        with self._lock:
            action_obj = self._actions.get(name)
        if action_obj is None:
            raise KeyError(name)
        return action_obj(*args, **kwargs)

    # endregion
