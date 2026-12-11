"""Fork: Shader variants are dropped when their .fs file is not in the show folder."""
from src.effects.library import load_effect_library
from src.variants.library import load_variant_library


def _shaders(vl):
    return {n for n, v in vl.variants.items() if v.base_effect.lower() == "shader"}


def test_check_off_keeps_all_shader_variants(tmp_path, monkeypatch):
    monkeypatch.setenv("XLIGHT_LAYOUT_DIR", str(tmp_path))
    monkeypatch.setenv("XLIGHT_SHADER_CHECK", "off")
    assert _shaders(load_variant_library(effect_library=load_effect_library()))


def test_missing_shader_files_are_dropped(tmp_path, monkeypatch):
    (tmp_path / "Shaders").mkdir()
    (tmp_path / "Shaders" / "plasma emitter.FS").write_text("// stub")  # case-insensitive
    monkeypatch.setenv("XLIGHT_LAYOUT_DIR", str(tmp_path))
    monkeypatch.setenv("XLIGHT_SHADER_CHECK", "on")
    left = _shaders(load_variant_library(effect_library=load_effect_library()))
    assert left and all(n.startswith("Shader Plasma Emitter") for n in left)


def test_no_shaders_dir_drops_all(tmp_path, monkeypatch):
    monkeypatch.setenv("XLIGHT_LAYOUT_DIR", str(tmp_path))
    monkeypatch.setenv("XLIGHT_SHADER_CHECK", "on")
    assert not _shaders(load_variant_library(effect_library=load_effect_library()))
