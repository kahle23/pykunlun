"""
数据加载工具函数。

提供从 JSON 文件加载 dataclass 实例的便捷方法，
适用于配置文件读取和数据对象构建场景。
"""

import json
from pathlib import Path
from typing import Any, TypeVar, cast

from . import logutil
from .validation import check_dataclass_required_fields, check_dataclass_unknown_fields

log = logutil.getLogger(__name__)

# 定义类型变量 T，用于表示 dataclass 配置类的实例类型
T = TypeVar("T")


def load_dataclass_from_json_file(file_path: str | Path, data_class: type[T]) -> T:
    """
    从 JSON 文件加载 dataclass 实例对象。

    读取指定路径的 JSON 文件，校验后返回实例对象：文件顶层必须是 JSON 对象，
    其中的键必须是 dataclass 定义过的字段，必填字段不得缺失。
    适用于所有使用 dataclass 定义的类。

    Args:
        file_path: 配置文件路径，可以是字符串或 Path 对象。
        data_class: dataclass 类类型。

    Returns:
        dataclass 实例对象。

    Raises:
        FileNotFoundError: 文件不存在时抛出。
        ValueError: 文件顶层不是 JSON 对象、含未定义的字段、或缺少必填字段时抛出。
        json.JSONDecodeError: JSON 格式解析失败时抛出。
    """
    # 检查文件是否存在
    file_path = Path(file_path)
    log.info("加载文件: %s", file_path)
    if not file_path.exists():
        raise FileNotFoundError(f"文件不存在: {file_path}")

    # 读取并解析
    data: Any = json.loads(file_path.read_text(encoding="utf-8"))

    # 校验结构：顶层须为 JSON 对象
    if not isinstance(data, dict):
        # 内容不是对象属于外部数据损坏、而非入参类型误用，故抛 ValueError（先例见 oss 旁车读取）
        raise ValueError(f"配置文件不是 JSON 对象: {file_path}，实际为 {type(data).__name__}")  # noqa: TRY004
    fields_map: dict[str, Any] = cast("dict[str, Any]", data)

    # 校验字段：不得多（未定义）、不得缺（必填）
    check_dataclass_unknown_fields(fields_map, data_class)
    check_dataclass_required_fields(fields_map, data_class)
    return data_class(**fields_map)
