"""対象: ez_co.plugins.host — register_action の add_menu。"""
import pytest

from ez_co.plugins.host import PluginHost


def test_add_menu_mounts_only_when_true():
    """add_menu が False でもメニューへ出て、True では出ない。"""
    host = PluginHost()
    host.enter_phase("com.example.x", "setup")
    mounted = []
    host.bind(
        parent=None,
        mount_menu_action=lambda public_id: mounted.append(public_id),
        unmount_menu_action=lambda public_id: mounted.append("off:" + public_id),
    )
    scoped = host.scoped("com.example.x")
    scoped.register_action("plain", "Plain", lambda: None)
    scoped.register_action("open", "Open", lambda: None, add_menu=True)
    assert mounted == ["plugin:com.example.x:open"]
    host.clear_plugin("com.example.x")
    assert mounted == ["plugin:com.example.x:open", "off:plugin:com.example.x:open"]


def test_add_menu_rejects_non_bool():
    """add_menu が文字列でも登録される。"""
    host = PluginHost()
    host.enter_phase("com.example.x", "setup")
    scoped = host.scoped("com.example.x")
    with pytest.raises(ValueError):
        scoped.register_action("open", "Open", lambda: None, add_menu="yes")
