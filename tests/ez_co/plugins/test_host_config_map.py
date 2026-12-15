"""対象: ez_co.plugins.host — hidden と map の保存、非表示、一括削除。"""
import json
import math
from datetime import datetime

from ez_co.plugins.config_map import MapConfig
from ez_co.plugins.host import (
    PluginHost,
    config_field_private,
    config_field_visible,
)


class _MemoryDb:
    """JSON を往復してプラグイン設定を持つテスト用 DB。"""

    def __init__(self):
        """行を空にする。"""
        self.rows = {}

    def get_plugin_setting(self, plugin_id, key, default=None):
        """保存済みの値を返す。

        Args:
            plugin_id: プラグイン ID。
            key: 設定キー。
            default: 行が無いときの値。

        Returns:
            保存値。無ければ default。
        """
        return self.rows.get((plugin_id, key), default)

    def set_plugin_setting(self, plugin_id, key, value):
        """JSON にしてから読み戻して保存する。

        Args:
            plugin_id: プラグイン ID。
            key: 設定キー。
            value: 保存する値。

        Returns:
            常に真。
        """
        self.rows[(plugin_id, key)] = json.loads(json.dumps(value, ensure_ascii=False))
        return True

    def delete_plugin_setting(self, plugin_id, key):
        """行を消す。無くても成功にする。

        Args:
            plugin_id: プラグイン ID。
            key: 設定キー。

        Returns:
            常に真。
        """
        self.rows.pop((plugin_id, key), None)
        return True


class _FailKeyDb(_MemoryDb):
    """指定キーの削除だけ失敗する DB。"""

    def delete_plugin_setting(self, plugin_id, key):
        """bad の削除を拒み、それ以外は消す。

        Args:
            plugin_id: プラグイン ID。
            key: 設定キー。

        Returns:
            bad 以外なら真。
        """
        if key == "bad":
            return False
        return super().delete_plugin_setting(plugin_id, key)


class _Root:
    """設定 JSON のバイト列を持つ root。"""

    def __init__(self, raw: bytes):
        """fields.json のバイト列を持つ。

        Args:
            raw: JSON のバイト列。
        """
        self.raw = raw

    def read_bytes(self, name: str) -> bytes:
        """fields.json のバイト列を返す。

        Args:
            name: 相対パス。

        Returns:
            コンストラクタで渡したバイト列。

        Raises:
            KeyError: fields.json 以外のとき。
        """
        if name != "resources/config/fields.json":
            raise KeyError(name)
        return self.raw


def _scoped():
    """map と hidden を登録したプラグイン口を返す。

    Returns:
        host、scoped、DB。
    """
    host = PluginHost()
    db = _MemoryDb()
    host._db = db
    scoped = host.scoped("com.example.x")
    scoped.register_config("label", "string", default="visible")
    scoped.register_config("note", "string", default="secret", hidden=True)
    scoped.register_config(
        "bookmarks",
        "map",
        default={"bookmark1": "sample", "group": {"name": "a"}, "tags": ["x"]},
        hidden=False,
        multiple=True,
        sync=True,
        required=True,
    )
    return host, scoped, db


def test_hidden_and_map_register_as_private_fields():
    """hidden の通常型と、hidden がオフの map が画面対象のまま残る。"""
    host, _scoped_host, _db = _scoped()
    fields = {field.key: field for field in host.configs_for("com.example.x")}
    assert config_field_visible(fields["label"]) is True
    assert config_field_private(fields["note"]) is True
    assert fields["note"].hidden is True
    assert fields["bookmarks"].value_type == "map"
    assert fields["bookmarks"].hidden is False
    assert config_field_visible(fields["bookmarks"]) is False
    assert config_field_private(fields["bookmarks"]) is True
    assert fields["bookmarks"].multiple is False
    assert fields["bookmarks"].sync is False
    assert fields["bookmarks"].required is False
    assert [field.key for field in host.configs_for("com.example.x")] == ["label", "note", "bookmarks"]


def test_map_round_trip_keeps_json_types():
    """保存した文字列、数値、真偽、None、配列、オブジェクトの型が読み戻しで落ちる。"""
    _host, scoped, _db = _scoped()
    current = scoped.get_config("bookmarks")
    current["s"] = "a"
    current["n"] = 2
    current["f"] = 1.5
    current["b"] = True
    current["z"] = None
    current["arr"] = [1, "a", False, None]
    current["obj"] = {"k": 1}
    assert scoped.set_config("bookmarks", current) is True
    loaded = scoped.get_config("bookmarks")
    assert isinstance(loaded, MapConfig)
    assert loaded is not current
    assert loaded["s"] == "a"
    assert isinstance(loaded["n"], int) and loaded["n"] == 2
    assert loaded["f"] == 1.5
    assert isinstance(loaded["b"], bool) and loaded["b"] is True
    assert loaded["z"] is None
    assert loaded["arr"] == [1, "a", False, None]
    assert loaded["obj"] == {"k": 1}
    assert scoped.set_config("bookmarks", {"plain": "dict"}) is True
    assert scoped.get_config("bookmarks")["plain"] == "dict"


def test_map_assignment_does_not_persist_until_set_config():
    """補助クラスへの代入と削除だけで DB と config_changed が変わる。"""
    _host, scoped, db = _scoped()
    seen = []
    scoped.on("config_changed", lambda payload: seen.append(payload))
    current = scoped.get_config("bookmarks")
    current["foo"] = "foo.zip"
    del current["bookmark1"]
    assert seen == []
    assert ("com.example.x", "bookmarks") not in db.rows
    assert scoped.get_config("bookmarks")["bookmark1"] == "sample"
    assert scoped.set_config("bookmarks", current) is True
    assert isinstance(seen[0]["value"], MapConfig)
    assert seen[0]["value"] is not current
    assert seen[0]["value"]["foo"] == "foo.zip"
    assert scoped.get_config("bookmarks")["foo"] == "foo.zip"


def test_map_rejects_values_that_are_not_json():
    """対応表でない値、非 JSON、文字列でないキー、NaN、無限大が保存され、通知が出る。"""
    _host, scoped, db = _scoped()
    scoped.set_config("bookmarks", {"bookmark1": "kept"})
    seen = []
    scoped.on("config_changed", lambda payload: seen.append(payload))

    class _Box:
        """保存できない独自クラス。"""

    rejected = [
        "text",
        ["a"],
        {1: "value"},
        {"nested": {1: "value"}},
        {"n": math.nan},
        {"n": math.inf},
        {"n": -math.inf},
        {"when": datetime(2026, 1, 1)},
        {"items": {1, 2}},
        {"raw": b"abc"},
        {"box": _Box()},
    ]
    for value in rejected:
        assert scoped.set_config("bookmarks", value) is False
    assert seen == []
    assert scoped.get_config("bookmarks")["bookmark1"] == "kept"
    assert db.rows[("com.example.x", "bookmarks")]["bookmark1"] == "kept"


def test_get_config_copies_do_not_share_nested_values():
    """戻りやネストの書き換えが既定、別の get_config、DB まで届く。"""
    host, scoped, db = _scoped()
    field = next(field for field in host.configs_for("com.example.x") if field.key == "bookmarks")
    first = scoped.get_config("bookmarks")
    first["group"]["name"] = "b"
    first["tags"].append("y")
    first["extra"] = "z"
    second = scoped.get_config("bookmarks")
    assert field.default == {"bookmark1": "sample", "group": {"name": "a"}, "tags": ["x"]}
    assert second["group"]["name"] == "a"
    assert second["tags"] == ["x"]
    assert "extra" not in second
    assert ("com.example.x", "bookmarks") not in db.rows
    second["group"]["name"] = "c"
    assert first["group"]["name"] == "b"


def test_clear_private_config_resets_every_private_key():
    """一括削除が override を残し、見えている値とスキーマを消す。"""
    host, scoped, db = _scoped()
    scoped.set_config("label", "shown")
    scoped.set_config("note", "kept")
    scoped.set_config("bookmarks", {"bookmark1": "a.zip"})
    phases = []
    scoped.on("private_config_clearing", lambda payload: phases.append(("clearing", dict(scoped.get_config("bookmarks")), payload["keys"])))
    scoped.on("private_config_cleared", lambda payload: phases.append(("cleared", dict(scoped.get_config("bookmarks")), payload["keys"])))
    host.clear_private_config("com.example.x")
    assert phases[0][0] == "clearing"
    assert phases[0][1]["bookmark1"] == "a.zip"
    assert phases[0][2] == ["note", "bookmarks"]
    assert phases[1][0] == "cleared"
    assert phases[1][1] == {"bookmark1": "sample", "group": {"name": "a"}, "tags": ["x"]}
    assert phases[1][2] == ["note", "bookmarks"]
    assert scoped.get_config("note") == "secret"
    assert scoped.get_config("label") == "shown"
    assert ("com.example.x", "note") not in db.rows
    assert ("com.example.x", "bookmarks") not in db.rows
    assert [field.key for field in host.configs_for("com.example.x")] == ["label", "note", "bookmarks"]


def test_clear_private_config_continues_after_listener_errors():
    """clearing、config_changed、cleared の例外で残りの削除が止まる。"""
    host, scoped, _db = _scoped()
    scoped.set_config("note", "kept")
    scoped.set_config("bookmarks", {"bookmark1": "a.zip"})

    def _boom(_payload=None):
        """購読の失敗を起こす。"""
        raise RuntimeError("listener")

    scoped.on("private_config_clearing", _boom)
    scoped.on("config_changed", _boom)
    scoped.on("private_config_cleared", _boom)
    host.clear_private_config("com.example.x")
    assert scoped.get_config("note") == "secret"
    assert scoped.get_config("bookmarks")["bookmark1"] == "sample"


def test_clear_private_config_keeps_going_when_one_delete_fails():
    """1キーの削除失敗で、成功したキーが戻り、後続キーが残る。"""
    host = PluginHost()
    host._db = _FailKeyDb()
    scoped = host.scoped("com.example.x")
    scoped.register_config("bad", "string", default="d", hidden=True)
    scoped.register_config("bookmarks", "map", default={})
    scoped.set_config("bad", "kept")
    scoped.set_config("bookmarks", {"bookmark1": "a.zip"})
    seen = []
    scoped.on("private_config_cleared", lambda payload: seen.append(payload["keys"]))
    host.clear_private_config("com.example.x")
    assert scoped.get_config("bad") == "kept"
    assert dict(scoped.get_config("bookmarks")) == {}
    assert seen == [["bad", "bookmarks"]]


def test_rewriting_during_clearing_does_not_stick():
    """clearing 中の対象キーの書き換えが、その後のリセットより残る。"""
    host, scoped, _db = _scoped()
    scoped.set_config("bookmarks", {"bookmark1": "a.zip"})

    def _rewrite(_payload):
        """削除前に対象を書き換える。"""
        scoped.set_config("bookmarks", {"bookmark1": "rewritten"})

    scoped.on("private_config_clearing", _rewrite)
    host.clear_private_config("com.example.x")
    assert scoped.get_config("bookmarks")["bookmark1"] == "sample"


def test_register_config_json_keeps_hidden_and_map():
    """JSON の hidden と map が落ち、map の既定が空になる。"""
    host = PluginHost()
    host.enter_phase("com.example.x", "load")
    scoped = host.scoped("com.example.x")
    raw = json.dumps(
        [
            {"key": "note", "value_type": "string", "default": "secret", "hidden": True},
            {"key": "bookmarks", "value_type": "map", "default": {"bookmark1": "sample"}},
        ]
    ).encode("utf-8")
    scoped.bind_plugin(_Root(raw), lambda key, **kwargs: key)
    scoped.register_config_json("fields.json")
    fields = {field.key: field for field in host.configs_for("com.example.x")}
    assert fields["note"].hidden is True
    assert fields["bookmarks"].value_type == "map"
    assert fields["bookmarks"].default == {"bookmark1": "sample"}
    assert isinstance(scoped.get_config("bookmarks"), MapConfig)
    assert scoped.get_config("note") == "secret"


def test_map_default_that_is_not_a_map_becomes_empty():
    """対応表でない既定が登録後も残り、get_config が空にならない。"""
    host = PluginHost()
    scoped = host.scoped("com.example.x")
    scoped.register_config("bookmarks", "map", default="text")
    field = host.configs_for("com.example.x")[0]
    assert field.default == {}
    assert dict(scoped.get_config("bookmarks")) == {}
