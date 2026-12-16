"""対象: ez_co.plugins.host — 設定ダイアログの差し替え。"""
from __future__ import annotations

import pytest

from ez_co.plugins.host import PluginHost, PluginRegistrationDenied


def test_register_config_dialog_requires_permission():
    """custom_config_dialog が無くても設定ダイアログの登録が通る。"""
    host = PluginHost()
    host.enter_phase("com.example.x", "setup")
    with pytest.raises(PluginRegistrationDenied):
        host.scoped("com.example.x").register_config_dialog(lambda parent: None)
    assert host.has_config_dialog("com.example.x") is False


def test_register_config_dialog_rejects_non_callable():
    """callback が None でも ValueError にならない。"""
    host = PluginHost()
    host.set_manifest_permissions("com.example.x", {"custom_config_dialog": True})
    host.enter_phase("com.example.x", "setup")
    with pytest.raises(ValueError):
        host.scoped("com.example.x").register_config_dialog(None)


def test_open_config_dialog_logs_failure_and_stays_registered():
    """callback の例外が外へ出て、差し替えが外れる。"""
    host = PluginHost()
    host.set_manifest_permissions("com.example.x", {"custom_config_dialog": True})
    host.enter_phase("com.example.x", "setup")

    def fail(parent):
        """開く代わりに例外を出す。

        Args:
            parent: 親ウィジェット。未使用。
        """
        raise RuntimeError("boom")

    host.scoped("com.example.x").register_config_dialog(fail)
    assert host.open_config_dialog("com.example.x", None) is True
    assert host.has_config_dialog("com.example.x") is True


def test_clear_plugin_drops_config_dialog():
    """clear_plugin のあと設定ダイアログが残る。"""
    host = PluginHost()
    host.set_manifest_permissions("com.example.x", {"custom_config_dialog": True})
    host.enter_phase("com.example.x", "setup")
    host.scoped("com.example.x").register_config_dialog(lambda parent: None)
    host.clear_plugin("com.example.x")
    assert host.has_config_dialog("com.example.x") is False
    assert host.open_config_dialog("com.example.x", None) is False
