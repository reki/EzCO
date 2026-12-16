"""対象: ez_co.plugins.host — register の phase 検査と load 失敗の巻き戻し。"""
from __future__ import annotations

import pytest

from ez_co.plugins.host import PluginHost, PluginRegistrationDenied
from ez_co.utils.language_manager import get_text


def _denied(host: PluginHost, plugin_id: str, action):
    """登録が phase 違反の文言で拒否されることを確かめる。

    Args:
        host: 呼び出し側が渡すホスト。検査は action だけを見る。
        plugin_id: 呼び出し側が渡すプラグイン ID。検査は action だけを見る。
        action: 拒否されるはずの登録。
    """
    with pytest.raises(PluginRegistrationDenied, match=get_text("ui.plugin_register_wrong_phase")):
        action()


def test_init_rejects_every_register():
    """init で config、sidebar、config_sidebar、required_setting_sidebar、action、filter、設定ダイアログ、一覧フィルタ、on のいずれかが通る。"""
    host = PluginHost()
    host.set_manifest_permissions("com.example.x", {
        "filter": True,
        "file_list": True,
        "sidebar": True,
        "custom_config_dialog": True,
    })
    host.enter_phase("com.example.x", "init")
    scoped = host.scoped("com.example.x")
    _denied(host, "com.example.x", lambda: scoped.register_config("flag", "bool", True))
    _denied(host, "com.example.x", lambda: scoped.register_sidebar("main", "Title", object()))
    _denied(host, "com.example.x", lambda: scoped.register_config_sidebar("main", "Title"))
    _denied(host, "com.example.x", lambda: scoped.required_setting_sidebar())
    _denied(host, "com.example.x", lambda: scoped.register_action("reload", "Reload", lambda: None))
    _denied(host, "com.example.x", lambda: scoped.register_filter("sharp", "Sharp", lambda image, context: image))
    _denied(host, "com.example.x", lambda: scoped.register_config_dialog(lambda parent: None))
    _denied(host, "com.example.x", lambda: scoped.register_file_filter(lambda entries: entries))
    _denied(host, "com.example.x", lambda: scoped.on("config_changed", lambda payload: None))


def test_load_allows_config_rejects_ui_register():
    """load で config が登録されず、sidebar 以降の UI 登録が通る。"""
    host = PluginHost()
    host.set_manifest_permissions("com.example.x", {
        "filter": True,
        "file_list": True,
        "sidebar": True,
        "custom_config_dialog": True,
    })
    host.enter_phase("com.example.x", "load")
    scoped = host.scoped("com.example.x")
    scoped.register_config("flag", "bool", True)
    assert [field.key for field in host.configs_for("com.example.x")] == ["flag"]
    _denied(host, "com.example.x", lambda: scoped.register_sidebar("main", "Title", object()))
    _denied(host, "com.example.x", lambda: scoped.register_config_sidebar("main", "Title"))
    _denied(host, "com.example.x", lambda: scoped.required_setting_sidebar())
    _denied(host, "com.example.x", lambda: scoped.register_action("reload", "Reload", lambda: None))
    _denied(host, "com.example.x", lambda: scoped.register_filter("sharp", "Sharp", lambda image, context: image))
    _denied(host, "com.example.x", lambda: scoped.register_config_dialog(lambda parent: None))
    _denied(host, "com.example.x", lambda: scoped.register_file_filter(lambda entries: entries))
    _denied(host, "com.example.x", lambda: scoped.on("config_changed", lambda payload: None))


def test_setup_allows_config_and_ui_register():
    """setup で config、sidebar、action、filter、設定ダイアログ、一覧フィルタ、on が台帳に残らない。"""
    host = PluginHost()
    host.set_manifest_permissions("com.example.x", {
        "filter": True,
        "file_list": True,
        "sidebar": True,
        "custom_config_dialog": True,
    })
    host.enter_phase("com.example.x", "setup")
    scoped = host.scoped("com.example.x")
    scoped.register_config("flag", "bool", True)
    scoped.register_sidebar("main", "Title", object())
    scoped.register_action("reload", "Reload", lambda: None)
    scoped.register_filter("sharp", "Sharp", lambda image, context: image)
    scoped.register_config_dialog(lambda parent: None)
    scoped.register_file_filter(lambda entries: entries)
    scoped.on("config_changed", lambda payload: None)
    assert host.sidebars_for("com.example.x")
    assert host.configs_for("com.example.x")
    assert host.has_config_dialog("com.example.x")
    assert host.has_file_filters()


def test_language_rejects_every_register():
    """language で登録と off が通る。"""
    host = PluginHost()
    host.set_manifest_permissions("com.example.x", {
        "filter": True,
        "file_list": True,
        "sidebar": True,
        "custom_config_dialog": True,
    })
    host.enter_phase("com.example.x", "language")
    scoped = host.scoped("com.example.x")
    _denied(host, "com.example.x", lambda: scoped.register_config("flag", "bool", True))
    _denied(host, "com.example.x", lambda: scoped.register_sidebar("main", "Title", object()))
    _denied(host, "com.example.x", lambda: scoped.register_config_sidebar("main", "Title"))
    _denied(host, "com.example.x", lambda: scoped.required_setting_sidebar())
    _denied(host, "com.example.x", lambda: scoped.register_action("reload", "Reload", lambda: None))
    _denied(host, "com.example.x", lambda: scoped.register_filter("sharp", "Sharp", lambda image, context: image))
    _denied(host, "com.example.x", lambda: scoped.register_config_dialog(lambda parent: None))
    _denied(host, "com.example.x", lambda: scoped.register_file_filter(lambda entries: entries))
    _denied(host, "com.example.x", lambda: scoped.on("config_changed", lambda payload: None))
    _denied(host, "com.example.x", lambda: scoped.off("config_changed"))


def test_abort_load_drops_own_schema_keeps_other_plugin():
    """load 中断で自分の schema が残るか、他プラグインの schema が消え、phase が idle に戻らない。"""
    host = PluginHost()
    host.enter_phase("com.example.keep", "load")
    host.scoped("com.example.keep").register_config("keep", "bool", True)
    host.enter_phase("com.example.keep", "idle")
    host.enter_phase("com.example.drop", "load")
    host.scoped("com.example.drop").register_config("flag", "bool", True)
    host.abort_load("com.example.drop")
    assert host.configs_for("com.example.drop") == []
    assert [field.key for field in host.configs_for("com.example.keep")] == ["keep"]
    assert host.phase_of("com.example.drop") == "idle"
