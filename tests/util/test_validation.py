"""
pykunlun.util.validation 数据校验工具的单元测试。

覆盖两个 dataclass 字段校验：
  - :func:`check_dataclass_required_fields`：无默认值的字段必填；带默认值的字段不必填，
    无论默认值是直接给定的还是由 default_factory 生成；
  - :func:`check_dataclass_unknown_fields`：dataclass 未定义的字段被拒绝；InitVar 是合法入参，
    ClassVar 不是。
"""

import dataclasses
from typing import ClassVar

import pytest

from pykunlun.util.validation import check_dataclass_required_fields, check_dataclass_unknown_fields


@dataclasses.dataclass
class AppConfig:
    """
    测试用配置类，覆盖五种字段形态：必填、默认值、default_factory、InitVar、ClassVar。
    """

    name: str
    env: str = "dev"
    tags: list[str] = dataclasses.field(default_factory=list[str])
    port: dataclasses.InitVar[int] = 8080
    KIND: ClassVar[str] = "config"


# region ======== check_dataclass_required_fields ========
class TestCheckDataclassRequiredFields:
    """
    测试必填字段的判定。
    """

    def test_field_without_default_is_required(self) -> None:
        """
        无默认值的字段缺失时报错，并列出缺的字段名。
        """
        with pytest.raises(ValueError, match="AppConfig 缺少字段: name"):
            check_dataclass_required_fields({"env": "prod"}, AppConfig)

    def test_field_with_default_is_optional(self) -> None:
        """
        带默认值的字段可以不出现在数据里。
        """
        check_dataclass_required_fields({"name": "a"}, AppConfig)

    def test_field_with_default_factory_is_optional(self) -> None:
        """
        默认值由 default_factory 生成的字段同样不必填。
        """
        check_dataclass_required_fields({"name": "a"}, AppConfig)

    def test_explicit_required_fields_overrides(self) -> None:
        """
        显式传入 required_fields 时以它为准，不再从 dataclass 推导。
        """
        with pytest.raises(ValueError, match="缺少字段: env"):
            check_dataclass_required_fields({"name": "a"}, AppConfig, required_fields=["env"])
        check_dataclass_required_fields({"env": "x"}, AppConfig, required_fields=["env"])


# endregion


# region ======== check_dataclass_unknown_fields ========
class TestCheckDataclassUnknownFields:
    """
    测试未定义字段的判定，以构造器签名为准。
    """

    def test_defined_fields_accepted(self) -> None:
        """
        dataclass 定义过的字段（含 InitVar 入参）都算已定义。
        """
        data = {"name": "a", "env": "prod", "tags": ["x"], "port": 9000}
        check_dataclass_unknown_fields(data, AppConfig)

    def test_unknown_fields_rejected(self) -> None:
        """
        dataclass 没定义的键被拒绝，报错里按字母序列出全部多余键。
        """
        data = {"name": "a", "nmae": "b", "envv": "c"}
        with pytest.raises(ValueError, match="AppConfig 含未定义字段: envv, nmae"):
            check_dataclass_unknown_fields(data, AppConfig)

    def test_class_var_is_not_accepted(self) -> None:
        """
        ClassVar 不是构造入参，出现在数据里按未定义处理。
        """
        with pytest.raises(ValueError, match="含未定义字段: KIND"):
            check_dataclass_unknown_fields({"name": "a", "KIND": "x"}, AppConfig)


# endregion
