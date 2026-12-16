"""開いているファイルに当たっている除外ルールを出すサイドバー。"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QCheckBox, QLabel, QPushButton, QVBoxLayout, QWidget

from match import matching_file_rules, rule_hits_image, rule_key


def _current_document(host) -> str:
    """今のタブの document を返す。

    Args:
        host: プラグインホスト。

    Returns:
        document。無ければ空。
    """
    for tab in host.open_tabs():
        if tab.get("current"):
            return str(tab.get("document") or "")
    return ""



class MatchSidebar(QWidget):
    """当たった行と、その行を使うかを出す。"""

    def __init__(self, get_text, host, plugin):
        """空の表示で作る。

        Args:
            get_text: プラグインの文言関数。
            host: プラグインホスト。
            plugin: 行ごとのオンオフを持つプラグイン。
        """
        super().__init__()
        self._get_text = get_text
        self._host = host
        self._plugin = plugin
        self._boxes: list[QCheckBox] = []
        layout = QVBoxLayout(self)
        self._message = QLabel(get_text("no_file"))
        self._message.setWordWrap(True)
        self._message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._message)
        self._checks = QVBoxLayout()
        layout.addLayout(self._checks)
        layout.addStretch()
        self._open = QPushButton(get_text("open_settings"))
        self._open.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._open.clicked.connect(self._open_settings)
        layout.addWidget(self._open)

    def show_current(self, _payload=None) -> None:
        """今のファイルに当たった行と、各行のチェックへ表示を更新する。

        Args:
            _payload: current_changed の値。中身は open_tabs を読む。
        """
        document = _current_document(self._host)
        if not document:
            self._clear_checks()
            self._show_message("no_file")
            return
        stored = self._host.get_config("rules", {"rules": []})
        hits = matching_file_rules(stored, document)
        if not hits:
            self._clear_checks()
            self._show_message("no_file_match")
            return
        self._message.clear()
        self._message.setVisible(False)
        self._show_hits(self._ranked(hits, document))

    def _show_message(self, key: str) -> None:
        """行が無いときの文を出す。

        Args:
            key: 文言キー。
        """
        self._message.setText(self._get_text(key))
        self._message.setVisible(True)

    def _line(self, hit: dict) -> str:
        """1行の表示文を返す。

        Args:
            hit: 当たったコンパイル済みの行。

        Returns:
            種類、番号、画像パターンを埋め込んだ文。
        """
        kind = "match_exclude" if hit["mode"] == "exclude" else "match_include"
        return self._get_text(
            "match_line",
            kind=self._get_text(kind),
            number=hit["index"] + 1,
            pattern=str(hit["row"].get("image_pattern") or ""),
        )

    def _ranked(self, hits: list, document: str) -> list:
        """画像に当たった行を先、当たっていない行を後にする。

        Args:
            hits: ファイルマッチに当たった行。
            document: 開いたファイルまたはフォルダ。

        Returns:
            (行, 灰色にするか) の配列。一覧をまだ見ていなければ入力順で、灰色にしない。
        """
        entries = self._plugin.listed_entries(document)
        if entries is None:
            return [(hit, False) for hit in hits]
        return sorted(
            ((hit, not rule_hits_image(hit, entries)) for hit in hits),
            key=lambda item: (item[1], item[0]["index"]),
        )

    def _show_hits(self, ranked: list) -> None:
        """当たった行のチェックを、同じ並びなら作り直さず合わせる。

        Args:
            ranked: (行, 灰色にするか) の配列。
        """
        keys = [rule_key(hit["row"]) for hit, _dim in ranked]
        if len(self._boxes) == len(ranked) and [box.rule_key for box in self._boxes] == keys:
            for box, (hit, dim) in zip(self._boxes, ranked):
                self._paint(box, hit, dim)
            return
        self._clear_checks()
        for hit, dim in ranked:
            box = QCheckBox(self._line(hit))
            box.rule_key = rule_key(hit["row"])
            box.setFocusPolicy(Qt.FocusPolicy.NoFocus)
            self._paint(box, hit, dim)
            row = hit["row"]
            box.toggled.connect(lambda checked, row=row: self._toggle(row, checked))
            self._checks.addWidget(box)
            self._boxes.append(box)

    def _paint(self, box, hit: dict, dim: bool) -> None:
        """チェックと、当たっていない行の灰色を合わせる。

        Args:
            box: 行のチェック。
            hit: 当たったコンパイル済みの行。
            dim: 今のファイルの画像に当たっていなければ True。
        """
        box.blockSignals(True)
        box.setText(self._line(hit))
        box.setChecked(self._plugin.rule_enabled(hit["row"]))
        box.dimmed = bool(dim)
        if dim:
            box.setStyleSheet("QCheckBox { color: palette(mid); }")
        else:
            box.setStyleSheet("")
        box.blockSignals(False)

    def _clear_checks(self) -> None:
        """出している行のチェックを外す。"""
        while self._checks.count():
            item = self._checks.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.setParent(None)
                widget.deleteLater()
        self._boxes = []

    def _open_settings(self) -> None:
        """除外設定ダイアログを開く。"""
        self._plugin._open_from_menu()

    def _toggle(self, row: dict, checked: bool) -> None:
        """その行を、チェックの状態にする。

        Args:
            row: 保存されている1行。
            checked: オンなら True。
        """
        self._plugin.set_rule_enabled(row, bool(checked))
