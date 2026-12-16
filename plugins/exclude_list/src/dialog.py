"""除外ルールの編集ダイアログ。"""
import re

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
)

from match import _blank, rule_rows

# コンテナ側の比較対象。
_CONTAINER_TARGETS = ("all", "name", "path")
# 画像側の比較対象。
_IMAGE_TARGETS = ("name", "parent", "relative", "path")
# 照合方法。
_METHODS = ("exact", "partial", "wildcard", "regex")
# 行のモード。
_MODES = ("exclude", "include")


def _fresh_rule() -> dict:
    """空の編集行を返す。

    Returns:
        既定のフィールドを持つ辞書。
    """
    return {
        "container_target": "name",
        "container_method": "exact",
        "container_pattern": "",
        "mode": "exclude",
        "image_target": "name",
        "image_method": "wildcard",
        "image_pattern": "",
    }


def _current_document(host) -> str:
    """今のタブの document を、/ 区切りで返す。

    Args:
        host: プラグインホスト。

    Returns:
        末尾の / を除いたパス。開いていなければ空文字。
    """
    for tab in host.open_tabs():
        if not tab.get("current"):
            continue
        return str(tab.get("document") or "").replace("\\", "/").rstrip("/")
    return ""


def _choice(box: QComboBox, token: str) -> None:
    """トークンに合う項目を選ぶ。

    Args:
        box: 選択肢。
        token: 保存値。
    """
    index = box.findData(token)
    if index >= 0:
        box.setCurrentIndex(index)


def _regex_ok(pattern: str) -> bool:
    """正規表現としてコンパイルできれば True。

    Args:
        pattern: 調べる文字列。

    Returns:
        コンパイルできれば True。
    """
    try:
        re.compile(pattern)
    except re.error:
        # 壊れていれば保存しない。
        return False
    return True


class ExcludeRulesDialog(QDialog):
    """除外ルールの一覧と、選択行の編集欄。"""

    def __init__(self, host, get_text, parent=None):
        """保存済みの行を作業コピーとして開く。

        Args:
            host: プラグインホスト。
            get_text: プラグインの文言関数。
            parent: 親ウィジェット。
        """
        super().__init__(parent)
        self._host = host
        self._get_text = get_text
        stored = host.get_config("rules", {"rules": []})
        self._rows = [
            dict(row) if isinstance(row, dict) else _fresh_rule()
            for row in rule_rows(stored)
        ]
        self._index = -1
        self._draft = None
        self._filling = False
        self._reloading = False
        self.setWindowTitle(get_text("dialog_title"))
        self._build()
        self._reload_list()

    def _build(self) -> None:
        """一覧、編集欄、ボタンを置く。"""
        get_text = self._get_text
        layout = QVBoxLayout(self)
        self._list = QListWidget()
        self._list.currentRowChanged.connect(self._on_row)
        layout.addWidget(self._list)
        row_buttons = QHBoxLayout()
        add_button = QPushButton(get_text("add"))
        add_button.clicked.connect(self._add)
        self._edit_button = QPushButton(get_text("edit"))
        self._edit_button.clicked.connect(self._edit)
        self._remove_button = QPushButton(get_text("remove"))
        self._remove_button.clicked.connect(self._remove)
        help_button = QPushButton(get_text("help"))
        help_button.clicked.connect(self._help)
        row_buttons.addWidget(add_button)
        row_buttons.addWidget(self._edit_button)
        row_buttons.addWidget(self._remove_button)
        row_buttons.addStretch()
        row_buttons.addWidget(help_button)
        layout.addLayout(row_buttons)
        form = QFormLayout()
        self._container_target = self._combo(_CONTAINER_TARGETS, "target_")
        self._container_target.currentIndexChanged.connect(self._sync_container_enabled)
        self._container_method = self._combo(_METHODS, "method_")
        self._container_pattern = QLineEdit()
        from_tab = QPushButton(get_text("from_tab"))
        from_tab.clicked.connect(self._from_tab)
        pattern_row = QHBoxLayout()
        pattern_row.addWidget(self._container_pattern)
        pattern_row.addWidget(from_tab)
        self._mode = self._combo(_MODES, "mode_")
        self._image_target = self._combo(_IMAGE_TARGETS, "target_")
        self._image_method = self._combo(_METHODS, "method_")
        self._image_pattern = QLineEdit()
        form.addRow(get_text("container_target"), self._container_target)
        form.addRow(get_text("container_method"), self._container_method)
        form.addRow(get_text("container_pattern"), pattern_row)
        form.addRow(get_text("mode"), self._mode)
        form.addRow(get_text("image_target"), self._image_target)
        form.addRow(get_text("image_method"), self._image_method)
        form.addRow(get_text("image_pattern"), self._image_pattern)
        layout.addLayout(form)
        buttons = QHBoxLayout()
        buttons.addStretch()
        reset_button = QPushButton(get_text("reset"))
        reset_button.clicked.connect(self._reset)
        ok_button = QPushButton(get_text("ok"))
        ok_button.clicked.connect(self._save)
        cancel_button = QPushButton(get_text("cancel"))
        cancel_button.clicked.connect(self.reject)
        buttons.addWidget(reset_button)
        buttons.addWidget(ok_button)
        buttons.addWidget(cancel_button)
        layout.addLayout(buttons)

    def _combo(self, tokens: tuple, prefix: str) -> QComboBox:
        """トークンを保存値にした選択肢を作る。

        Args:
            tokens: 保存する値。
            prefix: 文言キーの前半。

        Returns:
            選択肢。
        """
        box = QComboBox()
        for token in tokens:
            box.addItem(self._get_text(prefix + token), token)
        return box

    def _reload_list(self) -> None:
        """作業コピーを一覧へ描き直す。0件のときは編集欄を新しい1件として開く。"""
        self._reloading = True
        self._index = -1
        self._list.clear()
        for index, row in enumerate(self._rows, start=1):
            self._list.addItem(self._summary(index, row))
        self._reloading = False
        if self._rows:
            self._draft = None
            self._list.setCurrentRow(0)
            self._sync_row_buttons()
            return
        self._draft = _fresh_rule()
        self._fill(self._draft)
        self._sync_row_buttons()

    def _summary(self, index: int, row: dict) -> str:
        """一覧に出す短い文を返す。

        Args:
            index: 1 始まりの番号。
            row: 行。

        Returns:
            表示文。
        """
        target = str(row.get("container_target") or "all")
        pattern = str(row.get("container_pattern") or "")
        if target == "all" or not pattern:
            container = self._get_text("target_" + target)
        else:
            container = pattern
        return self._get_text(
            "rule_summary",
            number=index,
            mode=self._get_text("mode_" + str(row.get("mode") or "exclude")),
            container=container,
            image=str(row.get("image_pattern") or ""),
        )

    def _on_row(self, index: int) -> None:
        """選択行を変える前に、編集欄を作業コピーへ戻す。

        Args:
            index: 新しい行。無ければ -1。
        """
        if self._reloading:
            return
        self._store()
        self._index = index
        if 0 <= index < len(self._rows):
            self._draft = None
            self._fill(self._rows[index])
            self._sync_row_buttons()
            return
        if not self._rows:
            self._draft = self._draft or _fresh_rule()
            self._fill(self._draft)
            self._sync_row_buttons()
            return
        self._fill(None)
        self._sync_row_buttons()

    def _fill(self, row) -> None:
        """編集欄へ行を出す。行が無ければ空にする。

        Args:
            row: 出す行。無ければ None。
        """
        self._filling = True
        enabled = row is not None
        for widget in (
            self._container_target,
            self._container_method,
            self._container_pattern,
            self._mode,
            self._image_target,
            self._image_method,
            self._image_pattern,
        ):
            widget.setEnabled(enabled)
        if row is None:
            self._container_pattern.clear()
            self._image_pattern.clear()
            self._filling = False
            return
        _choice(self._container_target, str(row.get("container_target") or "name"))
        _choice(self._container_method, str(row.get("container_method") or "exact"))
        self._container_pattern.setText(str(row.get("container_pattern") or ""))
        _choice(self._mode, str(row.get("mode") or "exclude"))
        _choice(self._image_target, str(row.get("image_target") or "name"))
        _choice(self._image_method, str(row.get("image_method") or "wildcard"))
        self._image_pattern.setText(str(row.get("image_pattern") or ""))
        self._filling = False
        self._sync_container_enabled()

    def _store(self) -> None:
        """編集欄の内容を、選択中の行か、一覧が空のときの下書きへ書く。"""
        if self._filling:
            return
        if 0 <= self._index < len(self._rows):
            row = self._rows[self._index]
        elif self._index < 0 and self._draft is not None:
            row = self._draft
        else:
            return
        row["container_target"] = self._container_target.currentData()
        row["container_method"] = self._container_method.currentData()
        row["container_pattern"] = self._container_pattern.text()
        row["mode"] = self._mode.currentData()
        row["image_target"] = self._image_target.currentData()
        row["image_method"] = self._image_method.currentData()
        row["image_pattern"] = self._image_pattern.text()
        item = self._list.item(self._index) if self._index >= 0 else None
        if item is not None:
            item.setText(self._summary(self._index + 1, row))

    def _take_draft(self) -> None:
        """既定から変えた下書きを、一覧の1件にする。"""
        if self._index >= 0 or self._draft is None or self._draft == _fresh_rule():
            return
        self._rows.append(dict(self._draft))
        self._draft = None
        self._reloading = True
        self._list.addItem(self._summary(len(self._rows), self._rows[-1]))
        self._reloading = False
        self._list.setCurrentRow(len(self._rows) - 1)

    def _sync_container_enabled(self) -> None:
        """コンテナがすべてのとき、照合方法とパターンを無効にする。"""
        if self._filling:
            return
        enabled = self._container_target.currentData() != "all" and self._container_target.isEnabled()
        self._container_method.setEnabled(enabled)
        self._container_pattern.setEnabled(enabled)

    def _editor_row(self) -> dict:
        """編集欄の内容を、一覧へは書かずに返す。

        Returns:
            今の入力。
        """
        return {
            "container_target": self._container_target.currentData(),
            "container_method": self._container_method.currentData(),
            "container_pattern": self._container_pattern.text(),
            "mode": self._mode.currentData(),
            "image_target": self._image_target.currentData(),
            "image_method": self._image_method.currentData(),
            "image_pattern": self._image_pattern.text(),
        }

    def _row_problems(self, row: dict, number: int) -> list:
        """1行を保存できない理由を返す。

        Args:
            row: 調べる行。
            number: 1 始まりの番号。

        Returns:
            文言の列。空ならその行は保存できる。
        """
        found = []
        if row.get("container_target") != "all":
            pattern = str(row.get("container_pattern") or "")
            if _blank(pattern):
                found.append(self._get_text("empty_pattern", number=number, side=self._get_text("container")))
            elif row.get("container_method") == "regex" and not _regex_ok(pattern):
                found.append(self._get_text("invalid_regex", number=number, side=self._get_text("container")))
        image_pattern = str(row.get("image_pattern") or "")
        if _blank(image_pattern):
            found.append(self._get_text("empty_pattern", number=number, side=self._get_text("image")))
        elif row.get("image_method") == "regex" and not _regex_ok(image_pattern):
            found.append(self._get_text("invalid_regex", number=number, side=self._get_text("image")))
        return found

    def _warn(self, problems: list) -> None:
        """保存できない理由を出す。

        Args:
            problems: 出す文言。
        """
        QMessageBox.warning(self, self._get_text("dialog_title"), "\n".join(problems))

    def _open_draft(self) -> None:
        """選択を外し、一覧に入っていない空の下書きを出す。"""
        self._reloading = True
        self._list.setCurrentRow(-1)
        self._reloading = False
        self._index = -1
        self._draft = _fresh_rule()
        self._fill(self._draft)
        self._sync_row_buttons()

    def _selected(self) -> bool:
        """一覧の行を選んでいるかを返す。

        Returns:
            選んでいれば True。
        """
        return 0 <= self._index < len(self._rows)

    def _sync_row_buttons(self) -> None:
        """編集と削除を、行を選んでいるときだけ押せるようにする。"""
        selected = self._selected()
        self._edit_button.setEnabled(selected)
        self._remove_button.setEnabled(selected)

    def _add(self) -> None:
        """入力が必須を満たすときだけ、新しい行を足す。選んでいる行は変えない。"""
        candidate = self._editor_row()
        problems = self._row_problems(candidate, len(self._rows) + 1)
        if problems:
            self._warn(problems)
            return
        self._rows.append(candidate)
        self._reloading = True
        self._list.addItem(self._summary(len(self._rows), candidate))
        self._reloading = False
        self._open_draft()

    def _edit(self) -> None:
        """選択中の行を、編集欄の内容で更新する。"""
        if not self._selected():
            return
        candidate = self._editor_row()
        problems = self._row_problems(candidate, self._index + 1)
        if problems:
            self._warn(problems)
            return
        self._rows[self._index] = candidate
        item = self._list.item(self._index)
        if item is not None:
            item.setText(self._summary(self._index + 1, candidate))

    def _remove(self) -> None:
        """選択中の行を作業コピーから外す。"""
        if not (0 <= self._index < len(self._rows)):
            return
        del self._rows[self._index]
        self._index = -1
        self._reload_list()

    def _reset(self) -> None:
        """作業コピーを空にする。保存はしない。"""
        self._rows = []
        self._index = -1
        self._reload_list()

    def _from_tab(self) -> None:
        """今のタブを、選んでいるファイルマッチ対象に合わせて入れる。"""
        if self._index < 0 and self._draft is None:
            return
        document = _current_document(self._host)
        if not document:
            return
        if self._container_target.currentData() == "path":
            pattern = document
        else:
            _choice(self._container_target, "name")
            pattern = document.rsplit("/", 1)[-1]
        _choice(self._container_method, "exact")
        self._container_pattern.setText(pattern)
        self._sync_container_enabled()
        self._store()

    def _help(self) -> None:
        """照合の説明を、項目ごとに読める幅で開く。"""
        box = QDialog(self)
        box.setWindowTitle(self._get_text("help_title"))
        layout = QVBoxLayout(box)
        label = QLabel(self._get_text("help_body"))
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        label.setAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop)
        label.setMinimumWidth(520)
        layout.addWidget(label)
        buttons = QHBoxLayout()
        buttons.addStretch()
        close_button = QPushButton(self._get_text("ok"))
        close_button.clicked.connect(box.accept)
        buttons.addWidget(close_button)
        layout.addLayout(buttons)
        box.exec()

    def _problems(self) -> list:
        """保存できない行の説明を返す。

        Returns:
            文言の列。空なら保存できる。
        """
        found = []
        for index, row in enumerate(self._rows, start=1):
            found.extend(self._row_problems(row, index))
        return found

    def _save(self) -> None:
        """検証してから map 全体を保存する。"""
        self._store()
        self._take_draft()
        problems = self._problems()
        if problems:
            self._warn(problems)
            return
        if self._host.set_config("rules", {"rules": self._rows}):
            self.accept()
