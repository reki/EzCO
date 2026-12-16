"""対象: plugins/exclude_list/src/plugin.py — タブごとの一覧フィルタ。"""
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

# このモジュールのテストは QApplication 付きで動かす。
pytestmark = pytest.mark.usefixtures("qapp")


def _load():
    """プラグインを、照合と画面モジュールと一緒に読む。

    Returns:
        plugin モジュール。
    """
    root = Path(__file__).resolve().parents[4] / "plugins" / "exclude_list" / "src"

    def load(name, file_name):
        """1ファイルをモジュールにする。

        Args:
            name: sys.modules に置く名前。
            file_name: src 内のファイル名。

        Returns:
            読み込んだモジュール。
        """
        spec = importlib.util.spec_from_file_location(name, root / file_name)
        module = importlib.util.module_from_spec(spec)
        sys.modules[name] = module
        spec.loader.exec_module(module)
        return module

    load("match", "match.py")
    load("dialog", "dialog.py")
    load("sidebar", "sidebar.py")
    module = load("exclude_list_plugin", "plugin.py")
    for name in ("match", "dialog", "sidebar"):
        sys.modules.pop(name, None)
    return module


plugin_module = _load()


class _Host:
    """一覧フィルタが読むタブとルール、読み直しの回数だけを持つ。"""

    def __init__(self, tabs, rules):
        """タブとルールを控える。

        Args:
            tabs: open_tabs が返すタブ。
            rules: ルールの配列。
        """
        self.tabs = tabs
        self.rules = {"rules": rules}
        self.reloads = 0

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

    def reload_open_tabs(self):
        """読み直しの回数を増やす。

        Returns:
            常に True。
        """
        self.reloads += 1
        return True


def _entry(name="a.jpg", root="C:/books"):
    """一覧の1件を作る。

    Args:
        name: ファイル名。
        root: 開いた document。

    Returns:
        照合に渡す要素。
    """
    return SimpleNamespace(kind="file", path=f"{root}/{name}", name=name, entry="", root=root)



def _rule(pattern="a.jpg"):
    """指定したファイル名を除外する1行を返す。

    Args:
        pattern: 画像側のパターン。

    Returns:
        ルール。
    """
    return {
        "container_target": "all",
        "container_method": "exact",
        "container_pattern": "",
        "mode": "exclude",
        "image_target": "name",
        "image_method": "exact",
        "image_pattern": pattern,
    }



def test_filter_skips_only_the_disabled_rule():
    """オフの行がまだ画像を落とし、別の行や別タブまで外れる。"""
    drop_a = _rule("a.jpg")
    drop_c = _rule("c.jpg")
    host = _Host(
        [{"current": True, "id": "7", "document": "C:/books"}],
        [drop_a, drop_c],
    )
    plugin = plugin_module.ExcludeListPlugin()
    plugin.host = host
    image = _entry()
    kept = _entry(name="b.jpg")
    other = _entry(name="c.jpg")
    assert plugin.listed_entries("C:/books") is None
    assert plugin._filter([image, kept, other]) == [kept]
    assert plugin.listed_entries("C:\\books") == [image, kept, other]
    plugin.set_rule_enabled(drop_a, False)
    assert host.reloads == 1
    assert plugin._filter([image, kept, other]) == [image, kept]
    plugin.set_rule_enabled(drop_a, False)
    assert host.reloads == 1
    host.tabs = [{"current": True, "id": "8", "document": "C:/other"}]
    assert plugin._filter([image, kept, other]) == [image, kept]
    assert plugin.rule_enabled(drop_c) is True
