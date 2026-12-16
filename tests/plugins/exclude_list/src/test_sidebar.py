"""対象: plugins/exclude_list/src/sidebar.py — 今のファイルに当たった行。"""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

# このモジュールのテストは QApplication 付きで動かす。
pytestmark = pytest.mark.usefixtures("qapp")


def _load():
    """サイドバーを、照合モジュールと一緒に読む。

    Returns:
        sidebar モジュール。
    """
    root = Path(__file__).resolve().parents[4] / "plugins" / "exclude_list" / "src"
    match_spec = importlib.util.spec_from_file_location("exclude_list_match_for_sidebar", root / "match.py")
    match_module = importlib.util.module_from_spec(match_spec)
    match_spec.loader.exec_module(match_module)
    sys.modules["match"] = match_module
    spec = importlib.util.spec_from_file_location("exclude_list_sidebar", root / "sidebar.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    sys.modules.pop("match", None)
    return module


sidebar = _load()


class _Host:
    """サイドバーが読むタブとルールだけを持つ。"""

    def __init__(self, tabs, rules):
        """タブとルールを控える。

        Args:
            tabs: open_tabs が返すタブ。
            rules: ルールの配列。
        """
        self.tabs = tabs
        self.rules = {"rules": rules}

    def open_tabs(self):
        """控えたタブを返す。

        Returns:
            タブの配列。
        """
        return self.tabs

    def get_config(self, key, default=None):
        """保存済みの map を返す。

        Args:
            key: 設定キー。未使用。
            default: 未保存のときの値。未使用。

        Returns:
            rules を持つ辞書。
        """
        return self.rules


def _row_key(row):
    """行のオンオフを見分ける内容を返す。

    Args:
        row: ルール。

    Returns:
        モード、ファイルパターン、画像パターン。
    """
    return (row.get("mode"), row.get("container_pattern"), row.get("image_pattern"))



class _Plugin:
    """行ごとのオンオフだけを持つ。"""

    def __init__(self):
        """全部オンで、切り替えの記録を空にする。"""
        self.off = set()
        self.sets = []
        self.listed = None
        self.opens = 0

    def rule_enabled(self, row: dict) -> bool:
        """オフにしていない行なら True。

        Args:
            row: ルール。

        Returns:
            その行を使うとき True。
        """
        return _row_key(row) not in self.off

    def set_rule_enabled(self, row: dict, enabled: bool) -> None:
        """切り替えを記録する。読み直しはしない。

        Args:
            row: ルール。
            enabled: オンなら True。
        """
        key = _row_key(row)
        self.sets.append((key, enabled))
        if enabled:
            self.off.discard(key)
        else:
            self.off.add(key)

    def listed_entries(self, document: str):
        """控えた一覧を返す。未設定なら None。

        Args:
            document: 開いたファイル。未使用。

        Returns:
            フィルタ前の一覧。
        """
        return self.listed

    def _open_from_menu(self) -> None:
        """除外設定を開いた回数を増やす。"""
        self.opens += 1



def _text(key, **kwargs):
    """キーと埋め込みを1つの文字列にする。

    Args:
        key: 文言キー。
        kwargs: 埋め込み。

    Returns:
        連結した文字列。
    """
    parts = [key]
    for name in ("kind", "number", "pattern"):
        if name in kwargs:
            parts.append(str(kwargs[name]))
    return " ".join(parts)



def _rule(mode, pattern, container="books"):
    """ファイル名が完全一致する1行を返す。

    Args:
        mode: exclude または include。
        pattern: 画像側のパターン。
        container: ファイルマッチの名前。

    Returns:
        ルール。
    """
    return {
        "container_target": "name",
        "container_method": "exact",
        "container_pattern": container,
        "mode": mode,
        "image_target": "name",
        "image_method": "exact",
        "image_pattern": pattern,
    }


def test_sidebar_lists_file_matches_not_the_current_page():
    """ファイルが無い、当たらない、ページの画像が違ってもファイルに当たる、が入れ替わらない。"""
    plugin = _Plugin()
    empty = sidebar.MatchSidebar(_text, _Host([], []), plugin)
    empty.show_current()
    assert empty._message.text() == "no_file"
    assert empty._boxes == []
    host = _Host(
        [{
            "current": True,
            "id": "7",
            "document": "C:/books",
            "path": "archive://C:/books/bonus/book.zip|001.jpg",
        }],
        [
            _rule("exclude", "001.jpg"),
            _rule("include", "001.jpg"),
            _rule("exclude", "other.jpg"),
            _rule("exclude", "001.jpg", container="book.zip"),
        ],
    )
    panel = sidebar.MatchSidebar(_text, host, plugin)
    panel.show_current()
    labels = [box.text() for box in panel._boxes]
    assert len(labels) == 3
    assert all(box.isChecked() for box in panel._boxes)
    assert any("other.jpg" in label for label in labels)
    assert sum("001.jpg" in label for label in labels) == 2
    miss = sidebar.MatchSidebar(_text, _Host(host.tabs, [_rule("exclude", "nope.jpg", container="elsewhere")]), plugin)
    miss.show_current()
    assert miss._message.text() == "no_file_match"
    assert miss._boxes == []


def test_sidebar_toggle_records_that_row_only():
    """チェックを外しても別の行までオフになり、表示更新が切り替えを足す。"""
    plugin = _Plugin()
    host = _Host(
        [{"current": True, "id": "7", "document": "C:/books", "path": "a.jpg"}],
        [_rule("exclude", "a.jpg"), _rule("exclude", "b.jpg")],
    )
    panel = sidebar.MatchSidebar(_text, host, plugin)
    panel.show_current()
    target = next(box for box in panel._boxes if "b.jpg" in box.text())
    target.setChecked(False)
    assert plugin.sets == [(("exclude", "books", "b.jpg"), False)]
    plugin.sets.clear()
    panel.show_current()
    assert plugin.sets == []
    checked = {box.text(): box.isChecked() for box in panel._boxes}
    assert checked[next(text for text in checked if "b.jpg" in text)] is False
    assert checked[next(text for text in checked if "a.jpg" in text)] is True


def test_sidebar_dims_rows_that_hit_no_image():
    """画像に当たった行が下へ落ち、当たっていない行が通常の色のまま残る。"""
    plugin = _Plugin()
    plugin.listed = [SimpleNamespace(kind="file", path="C:/books/other.jpg", name="other.jpg", entry="", root="C:/books")]
    host = _Host(
        [{"current": True, "id": "7", "document": "C:/books", "path": "001.jpg"}],
        [
            _rule("exclude", "001.jpg"),
            _rule("include", "001.jpg"),
            _rule("exclude", "other.jpg"),
        ],
    )
    panel = sidebar.MatchSidebar(_text, host, plugin)
    panel.show_current()
    assert "other.jpg" in panel._boxes[0].text()
    assert panel._boxes[0].dimmed is False
    assert panel._boxes[1].dimmed is True
    assert panel._boxes[2].dimmed is True
    assert "001.jpg" in panel._boxes[1].text()
    assert "001.jpg" in panel._boxes[2].text()


def test_sidebar_open_button_calls_the_settings_dialog():
    """下のボタンを押しても除外設定が開かない。"""
    plugin = _Plugin()
    panel = sidebar.MatchSidebar(_text, _Host([], []), plugin)
    assert panel._open.text() == "open_settings"
    panel._open.click()
    assert plugin.opens == 1
