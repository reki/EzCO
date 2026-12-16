"""開いたフォルダや書庫の中から、ルールに合う画像だけを残す。

ホストは Class() のあと load(root, get_text, host) を渡す。
ez_co は import しない。設定は hidden の map。画面はプラグインが開く。
ファイル一覧は host.register_file_filter が1回渡す。
"""
from dialog import ExcludeRulesDialog
from match import keep_entries, root_key, rule_key
from sidebar import MatchSidebar


class ExcludeListPlugin:
    """除外リスト。"""

    def __init__(self):
        """ホストを受け取る前の空の状態にする。"""
        self.root = None
        self.get_text = None
        self.host = None
        self._sidebar = None
        self._rule_off: set[tuple] = set()
        self._listed: dict[str, list] = {}

    def load(self, root, get_text, host) -> None:
        """ルール用の map を登録する。

        Args:
            root: プラグインルート。
            get_text: 文言関数。
            host: プラグインホスト。
        """
        self.root = root
        self.get_text = get_text
        self.host = host
        host.register_config("rules", "map", default={"rules": []}, hidden=True)

    def setup(self) -> None:
        """設定ダイアログ、一覧フィルタ、サイドバー、メニュー項目を登録する。"""
        self.host.register_config_dialog(self._open_dialog)
        self.host.register_file_filter(self._filter)
        self._sidebar = MatchSidebar(self.get_text, self.host, self)
        self.host.register_sidebar("exclude_list", "{sidebar_title}", self._sidebar)
        self.host.register_action("open_settings", "{open_settings}", self._open_from_menu, add_menu=True)
        self.host.on("current_changed", self._sidebar.show_current)

    def teardown(self) -> None:
        """サイドバー参照だけ外す。登録の解除は本体が行う。"""
        self._sidebar = None

    def rule_enabled(self, row: dict) -> bool:
        """その行を除外に使うなら True。記録が無い行はオン。

        Args:
            row: 保存されている1行。

        Returns:
            その行を使うとき True。
        """
        return rule_key(row) not in self._rule_off

    def set_rule_enabled(self, row: dict, enabled: bool) -> None:
        """その行の使用を切り替え、変わったときだけ開いているタブを読み直す。

        Args:
            row: 保存されている1行。
            enabled: オンなら True。
        """
        key = rule_key(row)
        if enabled:
            if key not in self._rule_off:
                return
            self._rule_off.discard(key)
        else:
            if key in self._rule_off:
                return
            self._rule_off.add(key)
        self.host.reload_open_tabs()

    def listed_entries(self, document: str):
        """その document の、フィルタ前の一覧を返す。まだ見ていなければ None。

        Args:
            document: 開いたファイルまたはフォルダ。

        Returns:
            フィルタ前の一覧。未読なら None。
        """
        key = root_key(document)
        if not key or key not in self._listed:
            return None
        return self._listed[key]

    def _open_dialog(self, parent) -> None:
        """除外ルールのダイアログを開く。

        Args:
            parent: 親ウィジェット。
        """
        dialog = ExcludeRulesDialog(self.host, self.get_text, parent)
        if dialog.exec():
            self.host.reload_open_tabs()

    def _open_from_menu(self) -> None:
        """メニューから除外ルールのダイアログを開く。"""
        self._open_dialog(None)

    def _filter(self, entries: list) -> list:
        """一覧を1回受け取り、残す要素を返す。

        Args:
            entries: ホストが渡した一覧。

        Returns:
            残す要素。ルールが空、またはオフの行だけならそのまま。
        """
        if entries:
            key = root_key(getattr(entries[0], "root", ""))
            if key:
                self._listed[key] = list(entries)
        stored = self.host.get_config("rules", {"rules": []})
        return keep_entries(stored, entries, self._rule_off)
