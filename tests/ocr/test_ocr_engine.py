"""
pykunlun.ai.ocr 的单元测试。

用**不依赖 rapidocr / opencv** 的 stub 引擎类验证：
  - :class:`OcrEngine` 的 ``engine_type`` 推导与类型不匹配校验；
  - :class:`OcrEngine` 的 ``engine_type`` / ``cfg`` 运行时不可变保护；
  - :class:`OcrManager` 类注册表（:meth:`register_engine_class` /
    :meth:`get_engine_class` / :meth:`get_registered_engine_types` /
    :meth:`unregister_engine_class`）；
  - :class:`OcrManager` 实例注册表（:meth:`register_engine` 工厂化创建与直传实例、
    :meth:`get_engine` 按名查找、:meth:`get_registered_engine_names`、
    :meth:`unregister_engine`），以及同类型多别名并存；
  - :meth:`OcrEngine.draw_results`：识别结果已有时只画框、不再识别（需要 opencv，没装则跳过）。
"""

from pathlib import Path

import pytest

from pykunlun.ai.ocr import OcrCfg, OcrEngine, OcrManager, OcrResult


class _StubOcr(OcrEngine):
    """
    最小 stub 引擎：engine_type='stub'，识别恒定返回空（不触达任何重依赖）。
    """

    engine_type = "stub"

    def _recognize_array(self, image: object) -> list[OcrResult]:
        del image
        return []


# region ======== OcrEngine：engine_type 与不可变性 ========
class TestOcrEngineEngineType:
    def test_engine_type_derived_when_cfg_omits(self) -> None:
        # cfg.engine_type 省略时由实现类常量推导并回填 cfg
        cfg = OcrCfg()
        eng = _StubOcr(cfg)
        assert eng.engine_type == "stub"
        assert cfg.engine_type == "stub"

    def test_engine_type_explicit_match_ok(self) -> None:
        eng = _StubOcr(OcrCfg(engine_type="stub"))
        assert eng.engine_type == "stub"

    def test_engine_type_mismatch_raises(self) -> None:
        # 显式传入与实现类常量不一致 → 类型不匹配
        with pytest.raises(ValueError, match="引擎类型不匹配"):
            _StubOcr(OcrCfg(engine_type="another"))

    def test_engine_type_immutable(self) -> None:
        eng = _StubOcr(OcrCfg())
        with pytest.raises(AttributeError):
            eng.engine_type = "x"  # type: ignore[misc]  # pyright: ignore[reportAttributeAccessIssue]

    def test_cfg_immutable_after_construction(self) -> None:
        eng = _StubOcr(OcrCfg())
        with pytest.raises(AttributeError):
            eng.cfg = OcrCfg()


# endregion


# region ======== OcrManager：类注册表 + 工厂 + 实例别名 ========
class TestOcrManager:
    def test_register_engine_class_and_lookup(self) -> None:
        m = OcrManager()
        m.register_engine_class(_StubOcr)
        assert m.get_engine_class("stub") is _StubOcr
        assert "stub" in m.get_registered_engine_types()

    def test_register_engine_class_case_insensitive(self) -> None:
        m = OcrManager()
        m.register_engine_class(_StubOcr)
        assert m.get_engine_class("STUB") is _StubOcr

    def test_unregister_engine_class(self) -> None:
        m = OcrManager()
        m.register_engine_class(_StubOcr)
        assert m.unregister_engine_class("stub") is True
        assert "stub" not in m.get_registered_engine_types()

    def test_register_engine_factory_from_cfg(self) -> None:
        m = OcrManager()
        m.register_engine_class(_StubOcr)
        m.register_engine("default", OcrCfg(engine_type="stub"))
        eng = m.get_engine()
        assert isinstance(eng, _StubOcr)
        assert "default" in m.get_registered_engine_names()

    def test_register_engine_factory_unknown_type_raises(self) -> None:
        m = OcrManager()
        m.register_engine_class(_StubOcr)
        with pytest.raises(ValueError, match="未找到 engine_type"):
            m.register_engine("x", OcrCfg(engine_type="missing"))

    def test_register_engine_direct_instance(self) -> None:
        m = OcrManager()
        eng = _StubOcr(OcrCfg())
        m.register_engine("a", eng)
        assert m.get_engine("a") is eng

    def test_same_type_multiple_names_coexist(self) -> None:
        # "A 与定制版并存"：同 engine_type、不同配置，靠 name 别名区分
        m = OcrManager()
        m.register_engine_class(_StubOcr)
        m.register_engine("default", OcrCfg(engine_type="stub", use_angle_cls=True))
        m.register_engine("fast", OcrCfg(engine_type="stub", use_angle_cls=False))
        assert isinstance(m.get_engine("default"), _StubOcr)
        assert isinstance(m.get_engine("fast"), _StubOcr)
        assert m.get_engine("default").cfg.use_angle_cls is True
        assert m.get_engine("fast").cfg.use_angle_cls is False

    def test_get_engine_missing_raises(self) -> None:
        m = OcrManager()
        with pytest.raises(ValueError, match="未找到实例"):
            m.get_engine("nope")

    def test_unregister_engine(self) -> None:
        m = OcrManager()
        m.register_engine_class(_StubOcr)
        m.register_engine("default", OcrCfg(engine_type="stub"))
        assert m.unregister_engine() is True
        assert "default" not in m.get_registered_engine_names()

    def test_config_loader_fallback(self) -> None:
        loaded: list[str] = []

        def loader(mgr: OcrManager, name: str) -> None:
            loaded.append(name)
            mgr.register_engine(name, _StubOcr(OcrCfg()))

        m = OcrManager(config_loader=loader)
        eng = m.get_engine("lazy")  # 首次未命中 → 触发 loader
        assert loaded == ["lazy"]
        assert isinstance(eng, _StubOcr)


# endregion


# region ======== OcrEngine：结果已有时只画框，不再识别 ========
class TestDrawResults:
    """draw_results 不触发识别；recognize_and_draw 仍是识别一次。需要 opencv，没装则跳过。"""

    def test_draw_results_does_not_recognize_again(self) -> None:
        pytest.importorskip("cv2")
        import numpy as np

        calls: list[int] = []

        class _CountOcr(OcrEngine):
            engine_type = "count"

            def _recognize_array(self, image: object) -> list[OcrResult]:
                calls.append(1)
                return [OcrResult(text="demo", bbox=[(2, 2), (18, 2), (18, 18), (2, 18)], confidence=1.0)]

        eng = _CountOcr(OcrCfg())
        img = np.zeros((40, 100, 3), np.uint8)
        results = eng.recognize_with_details(img)
        assert len(calls) == 1

        drawn = eng.draw_results(img, results)
        assert len(calls) == 1  # 结果已有，只是画框
        assert drawn.any()  # 画上了东西
        assert not img.any()  # 传入的原图没动

        eng.recognize_and_draw(img)
        assert len(calls) == 2  # 认一次、画一次，不是两次

    def test_draw_results_saves_file_and_skips_boxless(self, tmp_path: Path) -> None:
        pytest.importorskip("cv2")
        import numpy as np

        boxed = OcrResult(text="demo", bbox=[(2, 2), (18, 2), (18, 18), (2, 18)], confidence=1.0)
        boxless = OcrResult(text="no box", bbox=[], confidence=1.0)
        out = tmp_path / "标注.png"
        _StubOcr(OcrCfg()).draw_results(np.zeros((40, 100, 3), np.uint8), [boxed, boxless], output_path=str(out))
        assert out.exists()


# endregion
