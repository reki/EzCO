"""対象: plugins/exclude_list/src/dialog.py — 作業コピー、今のタブ、検証。"""
import importlib.util
import sys
from pathlib import Path

import pytest

# このモジュールのテストは QApplication 付きで動かす。
pytestmark = pytest.mark.usefixtures("qapp")


def _load():
    """ダイアログを、照合モジュールと一緒に読む。

    Returns:
        dialog モジュール。
    """
    root = Path(__file__).resolve().parents[4] / "plugins" / "exclude_list" / "src"
    match_spec = importlib.util.spec_from_file_location("exclude_list_match_for_dialog", root / "match.py")
    match_module = importlib.util.module_from_spec(match_spec)
    match_spec.loader.exec_module(match_module)
    sys.modules["match"] = match_module
    spec = importlib.util.spec_from_file_location("exclude_list_dialog", root / "dialog.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.modules.pop("match", None)
    return module


dialog = _load()


class _Host:
    """ダイアログが読む設定とタブだけを持つ。"""

    def __init__(self, rules=None, tabs=None):
        """保存値とタブを控える。

        Args:
            rules: ルールの配列。
            tabs: open_tabs が返すタブ。
        """
        self.rules = {"rules": list(rules or [])}
        self.tabs = list(tabs or [])
        self.saved = []

    def get_config(self, key, default=None):
        """保存済みの map を返す。

        Args:
            key: 設定キー。未使用。
            default: 未保存のときの値。未使用。

        Returns:
            rules を持つ辞書。
        """
        return self.rules

    def set_config(self, key, value):
        """保存した map を覚える。

        Args:
            key: 設定キー。未使用。
            value: 保存する map。

        Returns:
            True。
        """
        self.saved.append(value)
        self.rules = value
        return True

    def open_tabs(self):
        """控えたタブを返す。

        Returns:
            タブの配列。
        """
        return self.tabs


def _text(key, **kwargs):
    """キーをそのまま返す。

    Args:
        key: 文言キー。
        kwargs: 埋め込み。未使用。

    Returns:
        キー。
    """
    return key


def _saved_row():
    """保存済みとして読める1行を返す。

    Returns:
        ルール。
    """
    return {
        "container_target": "name",
        "container_method": "partial",
        "container_pattern": "old",
        "mode": "exclude",
        "image_target": "name",
        "image_method": "wildcard",
        "image_pattern": "*.png",
    }


def test_empty_list_can_be_edited_without_add(monkeypatch):
    """一覧が空のとき編集欄が無効で、追加を押すまで保存できない。"""
    monkeypatch.setattr(dialog.QMessageBox, "warning", lambda *args, **kwargs: None)
    host = _Host([])
    window = dialog.ExcludeRulesDialog(host, _text)
    assert window._image_pattern.isEnabled() is True
    assert window._container_pattern.isEnabled() is True
    window._save()
    assert host.saved == [{"rules": []}]
    window._container_target.setCurrentIndex(window._container_target.findData("all"))
    window._image_pattern.setText("*.png")
    window._save()
    saved = host.saved[-1]["rules"]
    assert len(saved) == 1
    assert saved[0]["container_target"] == "all"
    assert saved[0]["image_pattern"] == "*.png"


def test_from_tab_on_empty_list_fills_the_draft():
    """一覧が空のとき、今のタブの名前が編集欄に入らない。"""
    host = _Host([], [{"current": True, "document": "C:/comics/Book.ZIP"}])
    window = dialog.ExcludeRulesDialog(host, _text)
    window._from_tab()
    window._image_pattern.setText("*.png")
    window._save()
    saved = host.saved[-1]["rules"][0]
    assert saved["container_target"] == "name"
    assert saved["container_method"] == "exact"
    assert saved["container_pattern"] == "Book.ZIP"
    assert saved["image_pattern"] == "*.png"


def test_from_current_tab_sets_exact_file_name():
    """今のタブが無いとき名前が変わり、開いているときは完全一致にならない。"""
    closed = _Host([_saved_row()], [])
    closed_dialog = dialog.ExcludeRulesDialog(closed, _text)
    closed_dialog._from_tab()
    assert closed_dialog._rows[0]["container_pattern"] == "old"
    host = _Host([_saved_row()], [{"current": True, "document": "C:/comics/Book.ZIP"}])
    opened = dialog.ExcludeRulesDialog(host, _text)
    opened._from_tab()
    assert opened._rows[0]["container_target"] == "name"
    assert opened._rows[0]["container_method"] == "exact"
    assert opened._rows[0]["container_pattern"] == "Book.ZIP"


def test_reset_then_cancel_keeps_saved_rules():
    """初期化して閉じると、保存済みの行が消える。"""
    host = _Host([_saved_row()])
    window = dialog.ExcludeRulesDialog(host, _text)
    window._reset()
    window.reject()
    assert host.saved == []
    assert host.get_config("rules")["rules"][0]["container_pattern"] == "old"


def test_rows_added_after_reset_are_saved_on_ok(monkeypatch):
    """初期化のあと足した行が、OK でも保存されない。"""
    monkeypatch.setattr(dialog.QMessageBox, "warning", lambda *args, **kwargs: None)
    host = _Host([_saved_row()])
    window = dialog.ExcludeRulesDialog(host, _text)
    window._reset()
    window._add()
    window._container_target.setCurrentIndex(window._container_target.findData("all"))
    window._image_pattern.setText("*.png")
    window._save()
    saved = host.saved[-1]["rules"][0]
    assert saved["container_target"] == "all"
    assert saved["image_pattern"] == "*.png"


def test_invalid_regex_and_blank_pattern_are_not_saved(monkeypatch):
    """壊れた正規表現や空のパターンが保存される。"""
    monkeypatch.setattr(dialog.QMessageBox, "warning", lambda *args, **kwargs: None)
    host = _Host([_saved_row()])
    window = dialog.ExcludeRulesDialog(host, _text)
    window._image_method.setCurrentIndex(window._image_method.findData("regex"))
    window._image_pattern.setText("[a-")
    window._save()
    assert host.saved == []
    window._image_method.setCurrentIndex(window._image_method.findData("exact"))
    window._image_pattern.setText("   ")
    window._save()
    assert host.saved == []
    window._container_target.setCurrentIndex(window._container_target.findData("all"))
    window._container_pattern.setText("   ")
    window._image_pattern.setText("  keep  ")
    window._save()
    saved = host.saved[-1]["rules"][0]
    assert saved["container_target"] == "all"
    assert saved["image_pattern"] == "  keep  "
    assert window._container_method.isEnabled() is False
    assert window._container_pattern.isEnabled() is False


def test_add_does_not_keep_a_blank_row(monkeypatch):
    """空の下書きで追加すると、空の行が一覧に入る。"""
    monkeypatch.setattr(dialog.QMessageBox, "warning", lambda *args, **kwargs: None)
    host = _Host([])
    window = dialog.ExcludeRulesDialog(host, _text)
    window._add()
    assert window._rows == []
    assert window._remove_button.isEnabled() is False
    assert window._edit_button.isEnabled() is False


def test_add_while_selected_appends_without_changing_the_row(monkeypatch):
    """選択中に追加すると、元の行のパターンが編集欄の値に変わる。"""
    monkeypatch.setattr(dialog.QMessageBox, "warning", lambda *args, **kwargs: None)
    host = _Host([_saved_row()])
    window = dialog.ExcludeRulesDialog(host, _text)
    window._container_pattern.setText("newer")
    window._add()
    assert window._rows[0]["container_pattern"] == "old"
    assert window._rows[1]["container_pattern"] == "newer"
    assert window._index == -1
    assert window._edit_button.isEnabled() is False


def test_edit_updates_only_the_selected_row(monkeypatch):
    """編集が、選択の無い下書きや空のパターンでも行を書き換える。"""
    monkeypatch.setattr(dialog.QMessageBox, "warning", lambda *args, **kwargs: None)
    host = _Host([_saved_row()])
    window = dialog.ExcludeRulesDialog(host, _text)
    assert window._edit_button.isEnabled() is True
    window._image_pattern.setText("   ")
    window._edit()
    assert window._rows[0]["image_pattern"] == "*.png"
    window._image_pattern.setText("keep.jpg")
    window._edit()
    assert window._rows[0]["image_pattern"] == "keep.jpg"
    assert window._index == 0
    assert window._list.count() == 1


def test_from_tab_uses_full_path_when_target_is_path():
    """フルパスの対象でも、今のタブからがファイル名へ切り替える。"""
    row = _saved_row()
    row["container_target"] = "path"
    host = _Host([row], [{"current": True, "document": "C:/comics/Book.ZIP"}])
    window = dialog.ExcludeRulesDialog(host, _text)
    window._from_tab()
    assert window._rows[0]["container_target"] == "path"
    assert window._rows[0]["container_method"] == "exact"
    assert window._rows[0]["container_pattern"] == "C:/comics/Book.ZIP"


def test_from_tab_all_switches_to_exact_file_name():
    """対象がすべてのとき、今のタブからがすべてと空パターンのままになる。"""
    row = _saved_row()
    row["container_target"] = "all"
    row["container_pattern"] = ""
    host = _Host([row], [{"current": True, "document": "C:/comics/Book.ZIP"}])
    window = dialog.ExcludeRulesDialog(host, _text)
    window._from_tab()
    assert window._rows[0]["container_target"] == "name"
    assert window._rows[0]["container_method"] == "exact"
    assert window._rows[0]["container_pattern"] == "Book.ZIP"
