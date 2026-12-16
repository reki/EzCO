"""対象: ez_co.plugins.zip_loader — peek_manifest（dir / ZIP / 壊れ）。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from ez_co.plugins.zip_loader import peek_manifest

FIXTURE_DIR = Path(__file__).parent / "fixtures" / "probe"
FIXTURE_ZIP = Path(__file__).parent / "fixtures" / "probe.zip"


def test_peek_manifest_from_directory():
    """ディレクトリの id、name、version、description、formats、sidebar の偽が読めない。"""
    info = peek_manifest(FIXTURE_DIR)
    assert info["id"] == "com.ezco.test.probe"
    assert info["name"] == "Probe"
    assert info["version"] == "1.0.0"
    assert info["description"] == "Probe description"
    assert info["formats"] == [[".probe", "image"]]
    assert info["sidebar"] is False


def test_peek_manifest_sidebar_comes_from_permission(tmp_path, dir_plugin):
    """permissions.sidebar もルートの sidebar も peek の真にならない。"""
    root = dir_plugin(
        tmp_path,
        plugin_id="com.example.peekside",
        folder_name="peekside",
        manifest_extra={"sidebar": True, "permissions": {"sidebar": True}},
    )
    assert peek_manifest(root)["sidebar"] is True
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    manifest.pop("permissions", None)
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    assert peek_manifest(root)["sidebar"] is True


def test_peek_manifest_from_zip():
    """ZIP の id と name が読めない。"""
    info = peek_manifest(FIXTURE_ZIP)
    assert info["id"] == "com.ezco.test.probe"
    assert info["name"] == "Probe"


def test_peek_manifest_name_falls_back_to_path(tmp_path, dir_plugin):
    """name が無いときフォルダ名が name に入らない。"""
    root = dir_plugin(tmp_path, plugin_id="com.example.anon", name="", folder_name="anon-folder")
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    manifest.pop("name", None)
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    info = peek_manifest(root)
    assert info["id"] == "com.example.anon"
    assert info["name"] == root.name


def test_peek_manifest_missing_file_raises(tmp_path):
    """manifest が無いディレクトリが manifest の ValueError にならない。"""
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ValueError, match="manifest"):
        peek_manifest(empty)


def test_peek_manifest_missing_id_raises(tmp_path, dir_plugin):
    """id の無い manifest が manifest.id の ValueError にならない。"""
    root = dir_plugin(tmp_path, plugin_id="com.example.x")
    (root / "manifest.json").write_text(json.dumps({"name": "NoId"}), encoding="utf-8")
    with pytest.raises(ValueError, match="manifest.id"):
        peek_manifest(root)


def test_peek_manifest_broken_zip_raises(tmp_path):
    """ZIP でないファイルが例外にならない。"""
    broken = tmp_path / "broken.zip"
    broken.write_bytes(b"not a zip")
    with pytest.raises(Exception):
        peek_manifest(broken)


def test_peek_manifest_generated_zip(tmp_path, zip_plugin):
    """作った ZIP の id と name が読めない。"""
    zip_path = zip_plugin(tmp_path, plugin_id="com.example.zipped", name="Zipped")
    info = peek_manifest(zip_path)
    assert info["id"] == "com.example.zipped"
    assert info["name"] == "Zipped"


def test_peek_manifest_localized_name_stays_a_dict(tmp_path, dir_plugin):
    """言語 map の name と description が dict のまま返る。"""
    from ez_co.utils.language_manager import language_manager

    root = dir_plugin(tmp_path, plugin_id="com.example.named")
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    manifest["name"] = {"ja": "日本語", "en": "English"}
    manifest["description"] = {"ja": "説明", "en": "Desc"}
    (root / "manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
    previous = language_manager.get_current_language()
    try:
        assert language_manager.set_language("en")
        info = peek_manifest(root)
        assert info["name"] == "English"
        assert info["description"] == "Desc"
    finally:
        language_manager.set_language(previous)
