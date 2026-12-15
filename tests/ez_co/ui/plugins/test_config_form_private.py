"""対象: ez_co.ui.plugins.config_form — 設定サイドバーから非表示項目を除く。"""
import pytest
from PySide6.QtWidgets import QMessageBox

from ez_co.plugins.host import PluginHost
from ez_co.ui.plugins.config_form import PluginConfigForm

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


def test_config_form_omits_hidden_and_map_fields():
    """hidden と map が設定フォームの項目に残る。"""
    host = PluginHost()
    host._db = _MemoryDb()
    scoped = host.scoped("com.example.x")
    scoped.register_config("label", "string", default="visible")
    scoped.register_config("note", "string", default="secret", hidden=True)
    scoped.register_config("bookmarks", "map", default={"bookmark1": "sample"})
    form = PluginConfigForm(host, "com.example.x")
    assert [field.key for field in form._fields] == ["label"]
    assert list(form._widgets) == ["label"]


def test_sidebar_reset_also_returns_private_data(monkeypatch):
    """サイドバーの初期化が見えている項目だけ戻り、hidden と map が残る。"""
    host = PluginHost()
    host._db = _MemoryDb()
    scoped = host.scoped("com.example.x")
    scoped.register_config("label", "string", default="visible")
    scoped.register_config("note", "string", default="secret", hidden=True)
    scoped.register_config("bookmarks", "map", default={"bookmark1": "sample"})
    scoped.set_config("label", "shown")
    scoped.set_config("note", "kept")
    scoped.set_config("bookmarks", {"bookmark1": "a.zip"})
    form = PluginConfigForm(host, "com.example.x")
    monkeypatch.setattr(
        QMessageBox,
        "question",
        lambda *args, **kwargs: QMessageBox.StandardButton.Yes,
    )
    form._reset_to_defaults()
    assert scoped.get_config("label") == "visible"
    assert scoped.get_config("note") == "secret"
    assert scoped.get_config("bookmarks")["bookmark1"] == "sample"
