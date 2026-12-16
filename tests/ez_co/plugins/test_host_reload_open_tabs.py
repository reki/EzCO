"""対象: ez_co.plugins.host — reload_open_tabs。"""
from ez_co.plugins.host import PluginHost


def test_reload_open_tabs_calls_the_bound_callback():
    """束ねた再読込が呼ばれず、未接続でも True になる。"""
    host = PluginHost()
    called = []
    host.bind(parent=None, reload_open_tabs=lambda: called.append("go") or True)
    assert host.reload_open_tabs() is True
    scoped = host.scoped("com.example.x")
    assert scoped.reload_open_tabs() is True
    assert called == ["go", "go"]


def test_reload_open_tabs_without_callback_is_false():
    """再読込を束ねていないのに True になる。"""
    host = PluginHost()
    assert host.reload_open_tabs() is False
