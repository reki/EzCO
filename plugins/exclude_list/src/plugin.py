"""開いたフォルダや書庫の中から、ルールに合う画像だけを残す。

ホストは Class() のあと load(root, get_text, host) を渡す。
ez_co は import しない。設定は hidden の map。画面はプラグインが開く。
ファイル一覧は host.register_file_filter が1回渡す。
"""
from dialog import ExcludeRulesDialog
from match import keep_entries
from sidebar import MatchSidebar


class ExcludeListPlugin:
    """除外リスト。"""

    def __init__(self):
        """ホストを受け取る前の空の状態にする。"""
        self.root = None
        self.get_text = None
        self.host = None
        self._sidebar = None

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
        self._sidebar = MatchSidebar(self.get_text, self.host)
        self.host.register_sidebar("exclude_list", "{sidebar_title}", self._sidebar)
        self.host.register_action("open_settings", "{open_settings}", self._open_from_menu, add_menu=True)
        self.host.on("current_changed", self._sidebar.show_current)

    def teardown(self) -> None:
        """サイドバー参照だけ外す。登録の解除は本体が行う。"""
        self._sidebar = None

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
            残す要素。ルールが空ならそのまま。
        """
        stored = self.host.get_config("rules", {"rules": []})
        return keep_entries(stored, entries)
