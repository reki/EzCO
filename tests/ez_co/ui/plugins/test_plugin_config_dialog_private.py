"""対象: ez_co.ui.plugins.plugin_config_dialog — 非表示項目と一括削除。"""
import pytest
from PySide6.QtWidgets import QMessageBox, QPushButton

from ez_co.plugins.host import PluginHost
from ez_co.ui.plugins.plugin_config_dialog import PluginConfigDialog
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


def _dialog():
    """見えている項目と非表示項目を登録したダイアログを返す。

    Returns:
        host、scoped、ダイアログ。
    """
    host = PluginHost()
    host._db = _MemoryDb()
    scoped = host.scoped("com.example.x")
    scoped.register_config("label", "string", default="visible")
    scoped.register_config("note", "string", default="secret", hidden=True)
    scoped.register_config("bookmarks", "map", default={"bookmark1": "sample"})
    return host, scoped, PluginConfigDialog(host, "com.example.x")


def _reset_button(dialog):
    """初期化ボタンを返す。

    Args:
        dialog: 探すダイアログ。

    Returns:
        ボタン。無ければ None。
    """
    label = get_text("ui.reset")
    for button in dialog.findChildren(QPushButton):
        if button.text() == label:
            return button
    return None


def _button_index(dialog, button) -> int:
    """ボタン行の中での位置を返す。

    Args:
        dialog: ボタンを持つダイアログ。
        button: 探すボタン。

    Returns:
        0 始まりの位置。見つからなければ -1。
    """
    row = dialog.layout().itemAt(dialog.layout().count() - 1).layout()
    for index in range(row.count()):
        if row.itemAt(index).widget() is button:
            return index
    return -1


def _clear_button(dialog):
    """非表示データの削除ボタンを返す。

    Args:
        dialog: 探すダイアログ。

    Returns:
        ボタン。無ければ None。
    """
    label = get_text("ui.plugin_private_config_clear")
    for button in dialog.findChildren(QPushButton):
        if button.text() == label:
            return button
    return None


def test_dialog_hides_private_fields_and_shows_clear_button():
    """hidden と map が表に残り、削除ボタンが初期化の隣に出ない。"""
    _host, _scoped, dialog = _dialog()
    assert [field.key for field in dialog._fields] == ["label"]
    clear_button = _clear_button(dialog)
    assert clear_button is not None
    assert _button_index(dialog, clear_button) == _button_index(dialog, _reset_button(dialog)) + 1


def test_dialog_without_private_fields_has_no_clear_button():
    """見えている項目だけのダイアログに削除ボタンが出る。"""
    host = PluginHost()
    host._db = _MemoryDb()
    host.scoped("com.example.x").register_config("label", "string", default="visible")
    dialog = PluginConfigDialog(host, "com.example.x")
    assert _clear_button(dialog) is None


def test_reset_also_returns_private_data():
    """初期化が見えている項目だけ戻り、hidden と map の保存値が残る。"""
    _host, scoped, dialog = _dialog()
    scoped.set_config("label", "shown")
    scoped.set_config("note", "kept")
    scoped.set_config("bookmarks", {"bookmark1": "a.zip"})
    dialog._widgets["label"].setText("shown")
    dialog._reset_to_defaults()
    assert scoped.get_config("note") == "secret"
    assert scoped.get_config("bookmarks")["bookmark1"] == "sample"
    assert dialog._save()
    assert scoped.get_config("label") == "visible"


def test_cancel_after_clear_button_keeps_private_defaults(monkeypatch):
    """削除ボタンのあとキャンセルしても、非表示データが開いた値へ戻る。"""
    host = PluginHost()
    host._db = _MemoryDb()
    scoped = host.scoped("com.example.x")
    scoped.register_config("label", "string", default="visible")
    scoped.register_config("note", "string", default="secret", hidden=True)
    scoped.set_config("note", "kept")
    dialog = PluginConfigDialog(host, "com.example.x")
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    dialog._clear_private()
    dialog.reject()
    assert scoped.get_config("note") == "secret"


def test_cancel_after_reset_restores_private_data():
    """初期化のあとキャンセルすると、非表示データが既定のまま残る。"""
    host = PluginHost()
    host._db = _MemoryDb()
    scoped = host.scoped("com.example.x")
    scoped.register_config("label", "string", default="visible")
    scoped.register_config("note", "string", default="secret", hidden=True)
    scoped.register_config("bookmarks", "map", default={"bookmark1": "sample"})
    scoped.set_config("note", "kept")
    scoped.set_config("bookmarks", {"bookmark1": "a.zip"})
    dialog = PluginConfigDialog(host, "com.example.x")
    dialog._reset_to_defaults()
    dialog.reject()
    assert scoped.get_config("note") == "kept"
    assert scoped.get_config("bookmarks")["bookmark1"] == "a.zip"


def test_cancel_clear_changes_neither_values_nor_events(monkeypatch):
    """削除のキャンセルが値とイベントを変えないまま終わらない。"""
    host, scoped, dialog = _dialog()
    scoped.set_config("note", "kept")
    scoped.set_config("bookmarks", {"bookmark1": "a.zip"})
    seen = []
    scoped.on("private_config_clearing", lambda payload: seen.append(payload))
    scoped.on("private_config_cleared", lambda payload: seen.append(payload))
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.No,
    )
    _clear_button(dialog).click()
    assert seen == []
    assert scoped.get_config("note") == "kept"
    assert scoped.get_config("bookmarks")["bookmark1"] == "a.zip"
    assert host._db.rows[("com.example.x", "note")] == "kept"


def test_clear_button_resets_every_private_key(monkeypatch):
    """了解した削除が非表示のキーを残し、見えている値を消す。"""
    _host, scoped, dialog = _dialog()
    scoped.set_config("label", "shown")
    scoped.set_config("note", "kept")
    scoped.set_config("bookmarks", {"bookmark1": "a.zip"})
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    _clear_button(dialog).click()
    assert scoped.get_config("label") == "shown"
    assert scoped.get_config("note") == "secret"
    assert scoped.get_config("bookmarks")["bookmark1"] == "sample"
