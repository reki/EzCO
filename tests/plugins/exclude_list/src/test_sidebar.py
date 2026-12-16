"""対象: plugins/exclude_list/src/sidebar.py — 今のページに当たった行。"""
import importlib.util
import sys
from pathlib import Path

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


def test_sidebar_lists_only_hits_for_the_current_page():
    """ページが無い、当たらない、当たる、の表示が入れ替わる。"""
    empty = sidebar.MatchSidebar(_text, _Host([], []))
    empty.show_current()
    assert empty._body.text() == "no_page"
    host = _Host(
        [{"current": True, "document": "C:/books", "path": "archive://C:/books/bonus/book.zip|001.jpg"}],
        [
            _rule("exclude", "001.jpg"),
            _rule("include", "001.jpg"),
            _rule("exclude", "other.jpg"),
            _rule("exclude", "001.jpg", container="book.zip"),
        ],
    )
    panel = sidebar.MatchSidebar(_text, host)
    panel.show_current()
    text = panel._body.text()
    assert "match_exclude" in text
    assert "match_include" in text
    assert "other.jpg" not in text
    assert text.count("001.jpg") == 2
    miss = sidebar.MatchSidebar(_text, _Host(host.tabs, [_rule("exclude", "nope.jpg")]))
    miss.show_current()
    assert miss._body.text() == "no_match"
