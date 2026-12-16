"""対象: ez_co.ui.plugins.plugin_dialog — 非表示だけの設定ボタンと行クリック。"""
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMessageBox, QPushButton, QTableWidget, QTableWidgetItem

from ez_co.plugins.host import ConfigField, PluginHost
from ez_co.ui.plugins.plugin_dialog import PLUGIN_COLUMNS, PluginDialog
from ez_co.utils.language_manager import get_text

# このモジュールのテストは QApplication 付きで動かす。
pytestmark = pytest.mark.usefixtures("qapp")


class _MemoryDb:
    """プラグイン設定をプロセス内の辞書だけに置く。"""

    def __init__(self):
        """空の行を用意する。"""
        self.rows = {}

    def get_plugin_setting(self, plugin_id, key, default=None):
        """保存済みの値を返す。無ければ default。

        Args:
            plugin_id: プラグイン ID。
            key: 設定キー。
            default: 未保存のときの値。

        Returns:
            保存値、または default。
        """
        return self.rows.get((plugin_id, key), default)

    def set_plugin_setting(self, plugin_id, key, value):
        """設定を辞書へ上書きする。

        Args:
            plugin_id: プラグイン ID。
            key: 設定キー。
            value: 保存する値。

        Returns:
            保存できたとき True。
        """
        self.rows[(plugin_id, key)] = value
        return True

    def delete_plugin_setting(self, plugin_id, key):
        """設定の行を消す。無くても失敗にしない。

        Args:
            plugin_id: プラグイン ID。
            key: 設定キー。

        Returns:
            消す処理を終えたとき True。
        """
        self.rows.pop((plugin_id, key), None)
        return True


def _plugin():
    """一覧の1行に置くプラグインを返す。

    Returns:
        設定ボタンを出せるプラグイン。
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


def _dialog(host):
    """設定ボタンだけを置けるダイアログを返す。

    Args:
        host: configs_for と clear_private_config を持つホスト。

    Returns:
        未初期化の本体を埋めたダイアログ。
    """
    dialog = PluginDialog.__new__(PluginDialog)
    dialog.plugin_manager = SimpleNamespace(
        plugins=[_plugin()],
        skipped=[],
        failed=[],
        host=host,
    )
    dialog.plugin_table = QTableWidget(1, len(PLUGIN_COLUMNS))
    return dialog


def _settings_button(dialog):
    """設定列のボタンを返す。

    Args:
        dialog: 探すダイアログ。

    Returns:
        ボタン。無ければ None。
    """
    holder = dialog.plugin_table.cellWidget(0, PLUGIN_COLUMNS.index("settings"))
    if holder is None:
        return None
    return holder.findChild(QPushButton)


def test_private_only_settings_button_clears_without_opening_dialog(monkeypatch):
    """非表示だけの設定ボタンがダイアログを開き、了解しても値が残る。"""
    host = PluginHost()
    host._db = _MemoryDb()
    scoped = host.scoped("com.example.x")
    scoped.register_config("note", "string", default="secret", hidden=True)
    scoped.register_config("bookmarks", "map", default={"bookmark1": "sample"})
    scoped.set_config("note", "kept")
    scoped.set_config("bookmarks", {"bookmark1": "a.zip"})
    dialog = _dialog(host)
    opened = []
    dialog._open_plugin_config = lambda plugin: opened.append(plugin.plugin_id)
    monkeypatch.setattr(
        "ez_co.plugins.zip_loader.peek_license",
        lambda path: None,
    )
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    dialog._set_action_cells(0, _plugin())
    button = _settings_button(dialog)
    assert button is not None
    assert button.text() == get_text("ui.plugin_private_config_clear")
    button.click()
    assert opened == []
    assert scoped.get_config("note") == "secret"
    assert scoped.get_config("bookmarks")["bookmark1"] == "sample"


def test_private_only_row_click_does_not_open_settings():
    """非表示だけの行をクリックすると設定が開く。"""
    plugin = _plugin()
    dialog = PluginDialog.__new__(PluginDialog)
    dialog.plugin_manager = SimpleNamespace(
        plugins=[plugin],
        skipped=[],
        failed=[],
        host=SimpleNamespace(
            configs_for=lambda plugin_id: [ConfigField(key="bookmarks", value_type="map")],
            has_config_dialog=lambda plugin_id: False,
        ),
    )
    dialog.plugin_table = QTableWidget(1, len(PLUGIN_COLUMNS))
    item = QTableWidgetItem(plugin.name)
    item.setData(Qt.ItemDataRole.UserRole, plugin.plugin_id)
    dialog.plugin_table.setItem(0, PLUGIN_COLUMNS.index("name"), item)
    opened = []
    dialog._open_plugin_config = lambda target: opened.append(target.plugin_id)
    dialog._on_plugin_cell_clicked(0, PLUGIN_COLUMNS.index("name"))
    assert opened == []


def test_plugin_without_fields_keeps_settings_dash(monkeypatch):
    """設定項目が無い行の設定列がハイフンにならない。"""
    host = PluginHost()
    dialog = _dialog(host)
    monkeypatch.setattr(
        "ez_co.plugins.zip_loader.peek_license",
        lambda path: None,
    )
    dialog._set_action_cells(0, _plugin())
    cell = dialog.plugin_table.item(0, PLUGIN_COLUMNS.index("settings"))
    assert cell is not None
    assert cell.text() == "-"
    assert _settings_button(dialog) is None
