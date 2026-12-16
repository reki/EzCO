"""対象: ez_co.ui.plugins.plugin_dialog — 差し替えた設定ダイアログ。"""
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QPushButton, QTableWidget, QTableWidgetItem

from ez_co.plugins.host import PluginHost
from ez_co.ui.plugins.plugin_dialog import PLUGIN_COLUMNS, PluginDialog
from ez_co.utils.language_manager import get_text

# このモジュールのテストは QApplication 付きで動かす。
pytestmark = pytest.mark.usefixtures("qapp")


def _plugin():
    """設定ボタンを置けるプラグイン行を返す。

    Returns:
        表に置くプラグイン。
    """
    return SimpleNamespace(
        plugin_id="com.example.x",
        name="Example",
        formats=[],
        has_sidebar=False,
        error=None,
        zip_path=Path("."),
        manifest=SimpleNamespace(version="1.0.0", description=""),
    )


def _dialog(host, opened):
    """差し替えと汎用ダイアログのどちらが開いたかを残すダイアログを返す。

    Args:
        host: プラグインホスト。
        opened: 汎用ダイアログへ渡したプラグイン ID。

    Returns:
        未初期化の本体を埋めたダイアログ。
    """
    plugin = _plugin()
    dialog = PluginDialog.__new__(PluginDialog)
    dialog.plugin_manager = SimpleNamespace(
        plugins=[plugin],
        skipped=[],
        failed=[],
        host=host,
    )
    dialog.plugin_table = QTableWidget(1, len(PLUGIN_COLUMNS))
    item = QTableWidgetItem(plugin.name)
    item.setData(Qt.ItemDataRole.UserRole, plugin.plugin_id)
    dialog.plugin_table.setItem(0, PLUGIN_COLUMNS.index("name"), item)
    dialog._open_plugin_config = lambda target: opened.append(target.plugin_id)
    return dialog


def _host():
    """設定ダイアログを差し替えたホストを返す。

    Returns:
        ホストと、差し替えが受けた親。
    """
    host = PluginHost()
    host.set_manifest_permissions("com.example.x", {"custom_config_dialog": True})
    host.enter_phase("com.example.x", "setup")
    parents = []
    host.scoped("com.example.x").register_config("rules", "map", default={"rules": []}, hidden=True)
    host.scoped("com.example.x").register_config_dialog(lambda parent: parents.append(parent))
    return host, parents


def test_settings_button_opens_override_not_generic(monkeypatch):
    """差し替えがある行の設定ボタンが、汎用ダイアログか非表示データの削除になる。"""
    host, parents = _host()
    opened = []
    dialog = _dialog(host, opened)
    monkeypatch.setattr("ez_co.plugins.zip_loader.peek_license", lambda path: None)
    dialog._set_action_cells(0, _plugin())
    button = dialog.plugin_table.cellWidget(0, PLUGIN_COLUMNS.index("settings")).findChild(QPushButton)
    assert button.text() == get_text("ui.settings")
    button.click()
    assert parents == [dialog]
    assert opened == []


def test_row_click_opens_override_not_generic():
    """差し替えがある行をクリックすると汎用ダイアログが開く。"""
    host, parents = _host()
    opened = []
    dialog = _dialog(host, opened)
    dialog._on_plugin_cell_clicked(0, PLUGIN_COLUMNS.index("name"))
    assert parents == [dialog]
    assert opened == []
