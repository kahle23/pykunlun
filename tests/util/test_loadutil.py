"""
pykunlun.util.loadutil 数据加载工具的单元测试。

覆盖 :func:`load_dataclass_from_json_file` 的正常加载与各类坏输入：
文件不存在、JSON 顶层不是对象、含未定义字段、缺少必填字段、JSON 语法错误。
"""

import json
from dataclasses import dataclass, field
from pathlib import Path

import pytest

from pykunlun.util.loadutil import load_dataclass_from_json_file


@dataclass
class DbConfig:
    """
    测试用配置类：name 必填，tags 带 default_factory。
    """

    name: str
    tags: list[str] = field(default_factory=list[str])


def _write_config(tmp_path: Path, content: str) -> Path:
    """
    把内容写成配置文件并返回其路径。
    """
    path = tmp_path / "config.json"
    path.write_text(content, encoding="utf-8")
    return path


# region ======== 正常加载 ========
class TestLoadOk:
    """
    测试正常路径。
    """

    def test_loads_all_fields(self, tmp_path: Path) -> None:
        """
        JSON 里的字段原样进入 dataclass。
        """
        path = _write_config(tmp_path, '{"name": "a", "tags": ["x", "y"]}')
        assert load_dataclass_from_json_file(path, DbConfig) == DbConfig(name="a", tags=["x", "y"])

    def test_default_factory_field_can_be_absent(self, tmp_path: Path) -> None:
        """
        带 default_factory 的字段不出现在 JSON 里也能加载，取默认值。
        """
        path = _write_config(tmp_path, '{"name": "a"}')
        assert load_dataclass_from_json_file(path, DbConfig) == DbConfig(name="a", tags=[])

    def test_accepts_str_path(self, tmp_path: Path) -> None:
        """
        路径既可传 Path 也可传 str。
        """
        path = _write_config(tmp_path, '{"name": "a"}')
        assert load_dataclass_from_json_file(str(path), DbConfig).name == "a"


# endregion


# region ======== 坏输入 ========
class TestBadInput:
    """
    测试各类坏输入各自抛出约定的异常。
    """

    def test_missing_file(self, tmp_path: Path) -> None:
        """
        文件不存在抛 FileNotFoundError。
        """
        with pytest.raises(FileNotFoundError, match="文件不存在"):
            load_dataclass_from_json_file(tmp_path / "nope.json", DbConfig)

    def test_top_level_array(self, tmp_path: Path) -> None:
        """
        JSON 顶层是数组：抛 ValueError，而不是在取 keys 时冒出 AttributeError。
        """
        path = _write_config(tmp_path, "[1, 2]")
        with pytest.raises(ValueError, match="不是 JSON 对象"):
            load_dataclass_from_json_file(path, DbConfig)

    def test_unknown_field(self, tmp_path: Path) -> None:
        """
        含未定义字段：抛 ValueError，并指出是哪个键。
        """
        path = _write_config(tmp_path, '{"name": "a", "nmae": "typo"}')
        with pytest.raises(ValueError, match="DbConfig 含未定义字段: nmae"):
            load_dataclass_from_json_file(path, DbConfig)

    def test_missing_required_field(self, tmp_path: Path) -> None:
        """
        缺少必填字段：抛 ValueError，并指出缺哪个。
        """
        path = _write_config(tmp_path, '{"tags": []}')
        with pytest.raises(ValueError, match="DbConfig 缺少字段: name"):
            load_dataclass_from_json_file(path, DbConfig)

    def test_invalid_json(self, tmp_path: Path) -> None:
        """
        JSON 语法错误原样抛 json.JSONDecodeError。
        """
        path = _write_config(tmp_path, "{not json")
        with pytest.raises(json.JSONDecodeError):
            load_dataclass_from_json_file(path, DbConfig)


# endregion
