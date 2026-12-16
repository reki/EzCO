"""今のページに当たっている除外ルールを出すサイドバー。"""
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

from match import matching_rules, page_entry


def _current_document_and_path(host) -> tuple:
    """今のタブの document とページパスを返す。

    Args:
        host: プラグインホスト。

    Returns:
        document と path。無ければ空と None。
    """
    for tab in host.open_tabs():
        if tab.get("current"):
            return str(tab.get("document") or ""), tab.get("path")
    return "", None


class MatchSidebar(QWidget):
    """当たった行を文章で出す。"""

    def __init__(self, get_text, host):
        """空の表示で作る。

        Args:
            get_text: プラグインの文言関数。
            host: プラグインホスト。
        """
        super().__init__()
        self._get_text = get_text
        self._host = host
        layout = QVBoxLayout(self)
        self._body = QLabel(get_text("no_page"))
        self._body.setWordWrap(True)
        self._body.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._body)
        layout.addStretch()

    def show_current(self, _payload=None) -> None:
        """今のページに当たった行へ表示を更新する。

        Args:
            _payload: current_changed の値。中身は open_tabs を読む。
        """
        document, path = _current_document_and_path(self._host)
        if not path:
            self._body.setText(self._get_text("no_page"))
            return
        stored = self._host.get_config("rules", {"rules": []})
        hits = matching_rules(stored, page_entry(document, path))
        if not hits:
            self._body.setText(self._get_text("no_match"))
            return
        lines = []
        for hit in hits:
            kind = "match_exclude" if hit["mode"] == "exclude" else "match_include"
            lines.append(
                self._get_text(
                    "match_line",
                    kind=self._get_text(kind),
                    number=hit["index"] + 1,
                    pattern=str(hit["row"].get("image_pattern") or ""),
                )
            )
        self._body.setText("\n".join(lines))
