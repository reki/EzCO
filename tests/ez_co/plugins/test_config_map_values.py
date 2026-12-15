"""対象: ez_co.plugins.config_map — map のメモリ操作と JSON 変換。"""
import math
from datetime import datetime

from ez_co.plugins.config_map import MapConfig, export_json_map, normalize_map_default


def test_assignment_changes_only_that_instance():
    """代入と削除が別インスタンスや元の dict まで書き換わる。"""
    source = {"bookmark1": "sample", "group": {"name": "a"}}
    current = MapConfig(source)
    other = MapConfig(source)
    current["foo"] = "foo.zip"
    del current["bookmark1"]
    current["group"]["name"] = "b"
    assert source == {"bookmark1": "sample", "group": {"name": "a"}}
    assert other["bookmark1"] == "sample"
    assert other["group"]["name"] == "a"
    assert current["foo"] == "foo.zip"
    assert "bookmark1" not in current


def test_export_keeps_json_types():
    """文字列、数値、真偽、None、配列、オブジェクトの型が落ちる。"""
    exported = export_json_map(
        {
            "s": "a",
            "n": 2,
            "f": 1.5,
            "b": True,
            "z": None,
            "arr": [1, "a", False, None],
            "obj": {"k": 1},
        }
    )
    assert exported == {
        "s": "a",
        "n": 2,
        "f": 1.5,
        "b": True,
        "z": None,
        "arr": [1, "a", False, None],
        "obj": {"k": 1},
    }
    assert isinstance(exported["n"], int)
    assert isinstance(exported["b"], bool)
    assert exported["z"] is None


def test_export_rejects_non_json_values():
    """対応表でない値、非 JSON、文字列でないキー、NaN、無限大が dict として通る。"""

    class _Box:
        """保存できない独自クラス。"""

    assert export_json_map(["a"]) is None
    assert export_json_map("text") is None
    assert export_json_map({1: "value"}) is None
    assert export_json_map({"nested": {1: "value"}}) is None
    assert export_json_map({"n": math.nan}) is None
    assert export_json_map({"n": math.inf}) is None
    assert export_json_map({"n": -math.inf}) is None
    assert export_json_map({"when": datetime(2026, 1, 1)}) is None
    assert export_json_map({"items": {1, 2}}) is None
    assert export_json_map({"raw": b"abc"}) is None
    assert export_json_map({"box": _Box()}) is None


def test_bad_default_becomes_empty_map():
    """対応表でない既定がそのまま残る。"""
    assert normalize_map_default("text") == {}
    assert normalize_map_default({1: "value"}) == {}
    assert normalize_map_default({"bookmark1": "sample"}) == {"bookmark1": "sample"}
