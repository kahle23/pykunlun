"""
数据验证模块，提供 dataclass 等数据结构的通用校验方法。

支持必填字段存在性检查和非空校验两种验证模式，
有效防止因字段缺失或为空导致的运行时错误。
"""

import inspect
from collections.abc import Sequence
from dataclasses import MISSING, fields
from typing import Any, TypeVar

# 定义类型变量 T，用于表示 dataclass 配置类的实例类型
T = TypeVar('T')


def check_dataclass_required_fields(data: dict[str, Any], data_class: type[T],
    required_fields: list[str] | None = None
) -> None:
    """
    检查数据字典是否包含构造 dataclass 所需的必填字段。

    防止 data_class(**data) 因缺少必填字段而抛出 TypeError。

    支持两种模式：
    1. 传入 required_fields：检查指定的字段列表
    2. required_fields 为 None：自动从 data_class 获取没有默认值的字段
    （带默认值的字段不算必填，默认值无论是直接给定还是由 default_factory 生成）

    Args:
        data: 待校验的数据字典。
        data_class: dataclass 类类型。
        required_fields: 指定的必填字段列表，为 None 时自动获取。

    Raises:
        ValueError: 当数据字典缺少必填字段时抛出。
    """
    # 确定必填字段集合
    if required_fields is not None:
        required = set(required_fields)
    else:
        # 默认值有两种形态（default 与 default_factory），都没有才算必填
        required = {
            f.name
            for f in fields(data_class)  # type: ignore[arg-type]
            if f.default is MISSING and f.default_factory is MISSING
        }
    # 检查字段是否存在
    missing = required - data.keys()
    if missing:
        raise ValueError(f"{data_class.__name__} 缺少字段: {', '.join(sorted(missing))}")


def check_dataclass_unknown_fields(data: dict[str, Any], data_class: type[T]) -> None:
    """
    检查数据字典是否含有 dataclass 未定义的字段。

    与 :func:`check_dataclass_required_fields` 配对：前者管缺字段，本函数管多字段。
    多出来的键多为字段名拼错。放任不管的话，会在 data_class(**data) 处抛出不易定位的 TypeError。

    以构造器签名为准而非 dataclasses.fields()：InitVar 是合法入参但不在 fields() 的结果里，
    ClassVar 不是入参；签名恰好只含构造时能传的名字。

    Args:
        data: 待校验的数据字典。
        data_class: dataclass 类类型。

    Raises:
        ValueError: 当数据字典含有 dataclass 未定义的字段时抛出。
    """
    # 取构造器认的全部入参名，减去它，剩下的就是数据里多出来的键
    known = set(inspect.signature(data_class).parameters)
    unknown = data.keys() - known
    if unknown:
        raise ValueError(f"{data_class.__name__} 含未定义字段: {', '.join(sorted(unknown))}")


def check_required_fields_not_empty(obj: Any, required_fields: Sequence[str],
    context: str | None = None
) -> None:
    """
    检查对象的必填字段是否有值（非 None、非空字符串）。

    通用的对象字段非空校验方法，适用于 dataclass 实例等具有属性的对象。

    Args:
        obj: 待校验的对象实例。
        required_fields: 必填字段名列表。
        context: 上下文描述，用于错误提示，默认为对象的类名。

    Raises:
        ValueError: 当必填字段为空时抛出。
    """
    context = context or type(obj).__name__
    for field in required_fields:
        value = getattr(obj, field, None)
        if value is None or (isinstance(value, str) and not value.strip()):
            raise ValueError(f"{context} 字段 '{field}' 不能为空")
