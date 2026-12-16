"""対象: ez_co.ui.plugins.plugin_session — プラグインメニューの出し入れ。"""
import pytest
from PySide6.QtWidgets import QMenu, QWidget

from ez_co.ui.plugins.plugin_session import PluginSession

# このモジュールのテストは QApplication 付きで動かす。
pytestmark = pytest.mark.usefixtures("qapp")


class _Host:
    """メニュー文言と実行だけを持つホストの代わり。"""

    def action_label(self, action_id):
        """公開 ID をそのまま返す。

        Args:
            action_id: 公開 ID。

        Returns:
            同じ文字列。
        """
        return action_id

    def action_ids_for(self, action_id):
        """公開 ID だけを返す。

        Args:
            action_id: 公開 ID。

        Returns:
            1件のリスト。
        """
        return [action_id]

    def invoke_registered(self, action_id):
        """実行できたことにする。

        Args:
            action_id: 公開 ID。未使用。

        Returns:
            True。
        """
        return True


def test_plugin_menu_is_absent_until_an_action_is_mounted():
    """項目が無いのにプラグインメニューが出て、外しても残る。"""
    session = PluginSession()
    session._window = QWidget()
    session._host = _Host()
    extensions = QMenu()
    sidebar = extensions.addMenu("sidebar")
    plugin = QMenu("plugins")
    session._extensions_menu = lambda: extensions
    session._sidebar_menu = lambda: sidebar
    session._plugin_menu = lambda: plugin
    assert plugin.menuAction() not in extensions.actions()
    session.mount_plugin_action("plugin:com.example.x:open")
    assert plugin.menuAction() in extensions.actions()
    assert [item.text() for item in plugin.actions()] == ["plugin:com.example.x:open"]
    session.unmount_plugin_action("plugin:com.example.x:open")
    assert plugin.menuAction() not in extensions.actions()
    assert plugin.actions() == []
