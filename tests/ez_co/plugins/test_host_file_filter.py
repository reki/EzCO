"""対象: ez_co.plugins.host — 読み込み一覧のフィルタ。"""
from __future__ import annotations

import pytest

from ez_co.plugins.host import PluginHost, PluginRegistrationDenied


def _ready(plugin_id="com.example.x"):
    """file_list を宣言した setup 中のホストを返す。

    Args:
        plugin_id: プラグイン ID。

    Returns:
        そのホスト。
    """
    host = PluginHost()
    host.set_manifest_permissions(plugin_id, {"file_list": True})
    host.enter_phase(plugin_id, "setup")
    return host


def test_register_file_filter_requires_permission():
    """file_list が無くても一覧フィルタの登録が通る。"""
    host = PluginHost()
    host.enter_phase("com.example.x", "setup")
    with pytest.raises(PluginRegistrationDenied):
        host.scoped("com.example.x").register_file_filter(lambda entries: entries)
    assert host.has_file_filters() is False


def test_register_file_filter_rejects_non_callable():
    """callback が None でも ValueError にならない。"""
    host = _ready()
    with pytest.raises(ValueError):
        host.scoped("com.example.x").register_file_filter(None)


def test_file_filter_without_registration_does_not_call_plugin():
    """フィルタが無いときに callback が呼ばれ、元の一覧と別物になる。"""
    host = PluginHost()
    items = ["a", "b"]
    assert host.has_file_filters() is False
    assert host.filter_file_list(items) == ["a", "b"]
    assert items == ["a", "b"]


def test_file_filter_keeps_previous_list_on_bad_return_or_error():
    """list でない戻りや例外で、直前の一覧が落ちる。"""
    host = _ready()
    host.scoped("com.example.x").register_file_filter(lambda entries: "nope")
    host.set_manifest_permissions("com.example.y", {"file_list": True})
    host.enter_phase("com.example.y", "setup")

    def fail(entries):
        """一覧を受け取って例外を出す。

        Args:
            entries: 一覧。未使用。
        """
        raise RuntimeError("boom")

    host.scoped("com.example.y").register_file_filter(fail)
    items = ["a", "b"]
    assert host.filter_file_list(items) == ["a", "b"]


def test_file_filter_ignores_unknown_items_and_reordering():
    """知らない要素や並び替えで、入力順の既知要素が落ちる。"""
    host = _ready()
    first = object()
    second = object()
    stranger = object()

    def reorder(entries):
        """逆順に知らない要素を足して返す。

        Args:
            entries: 渡された一覧。

        Returns:
            逆順と知らない要素。
        """
        return [stranger, entries[1], entries[0], entries[1]]

    host.scoped("com.example.x").register_file_filter(reorder)
    assert host.filter_file_list([first, second]) == [first, second]


def test_file_filter_cannot_restore_dropped_items():
    """後のフィルタが、前で落ちた要素を戻せる。"""
    host = _ready()
    kept = object()
    dropped = object()
    host.scoped("com.example.x").register_file_filter(lambda entries: [entries[0]])
    host.set_manifest_permissions("com.example.y", {"file_list": True})
    host.enter_phase("com.example.y", "setup")
    host.scoped("com.example.y").register_file_filter(lambda entries: [kept, dropped])
    assert host.filter_file_list([kept, dropped]) == [kept]


def test_file_filter_empty_result_stays_empty():
    """0件の結果が元の一覧に戻る。"""
    host = _ready()
    host.scoped("com.example.x").register_file_filter(lambda entries: [])
    assert host.filter_file_list(["a", "b"]) == []


def test_file_filter_does_not_let_plugin_rewrite_input():
    """callback が受け取った list を空にすると、呼び出し元の一覧も空になる。"""
    host = _ready()
    first = object()
    second = object()
    items = [first, second]

    def wipe(entries):
        """受け取った list を空にして、残す要素だけを返す。

        Args:
            entries: 渡された一覧。

        Returns:
            先頭のオブジェクト。
        """
        entries.clear()
        return [first]

    host.scoped("com.example.x").register_file_filter(wipe)
    assert host.filter_file_list(items) == [first]
    assert items == [first, second]


def test_clear_plugin_drops_file_filter():
    """clear_plugin のあと、落ちていた要素が次の一覧でも落ちる。"""
    host = _ready()
    host.scoped("com.example.x").register_file_filter(lambda entries: [])
    host.clear_plugin("com.example.x")
    assert host.has_file_filters() is False
    assert host.filter_file_list(["a"]) == ["a"]
