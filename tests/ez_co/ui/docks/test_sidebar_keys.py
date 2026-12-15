"""対象: ez_co.ui.docks.sidebar_keys — サイドバーのボタンはスペースを押さない。"""
import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDockWidget,
    QLineEdit,
    QMainWindow,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ez_co.ui.docks.sidebar_keys import install_sidebar_key_filter, remove_sidebar_key_filter

# このモジュールのテストは QApplication 付きで動かす。
pytestmark = pytest.mark.usefixtures("qapp")


class _Host(QMainWindow):
    """スペースが届いたキーと、フォーカスが戻った回数を記録するウィンドウ。"""

    def __init__(self):
        """記録を空にして、画面には出さない。"""
        super().__init__()
        self.pressed = []
        self.focus_returns = 0
        self.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)

    def setFocus(self, reason=Qt.FocusReason.OtherFocusReason):
        """フォーカスを戻した回数を数える。

        Args:
            reason: フォーカスを戻した理由。
        """
        self.focus_returns += 1
        super().setFocus(reason)

    def keyPressEvent(self, event):
        """押されたキーを記録する。

        Args:
            event: 届いたキー押下。
        """
        self.pressed.append(event.key())

    def keyReleaseEvent(self, event):
        """離しは記録せず、親の処理へ渡す。

        Args:
            event: 届いたキー離し。
        """
        super().keyReleaseEvent(event)


@pytest.fixture
def sidebar_keys():
    """スペースフィルタを付け、テストのあと外す。"""
    install_sidebar_key_filter()
    yield
    remove_sidebar_key_filter()


def _show(widget, qapp):
    """フォーカスとキーが届くよう、画面外で表示する。

    Args:
        widget: 表示するウィジェット。
        qapp: 表示イベントを流すアプリケーション。
    """
    widget.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    widget.show()
    qapp.processEvents()


def test_space_on_a_dock_button_reaches_the_window_and_does_not_click(qapp, sidebar_keys):
    """ドック内のボタンがスペースで押され、ウィンドウのショートカットへ届かない。"""
    host = _Host()
    dock = QDockWidget("side", host)
    button = QPushButton("add")
    clicks = []
    button.clicked.connect(lambda: clicks.append(1))
    dock.setWidget(button)
    host.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
    _show(host, qapp)

    QTest.keyClick(button, Qt.Key.Key_Space)
    qapp.processEvents()

    assert clicks == []
    assert host.pressed == [Qt.Key.Key_Space]
    assert button.focusPolicy() == Qt.FocusPolicy.NoFocus


def test_space_on_a_dock_checkbox_does_not_toggle(qapp, sidebar_keys):
    """ドック内のチェックがスペースで切り替わり、ウィンドウへ届かない。"""
    host = _Host()
    dock = QDockWidget("side", host)
    box = QCheckBox("loop")
    dock.setWidget(box)
    host.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
    _show(host, qapp)

    QTest.keyClick(box, Qt.Key.Key_Space)
    qapp.processEvents()

    assert box.isChecked() is False
    assert host.pressed == [Qt.Key.Key_Space]


def test_space_on_a_dialog_button_still_clicks(qapp, sidebar_keys):
    """ドックを親にしたダイアログのボタンが、スペースで押せなくなる。"""
    host = _Host()
    dock = QDockWidget("side", host)
    holder = QWidget()
    dock.setWidget(holder)
    host.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
    dialog = QDialog(holder)
    button = QPushButton("ok", dialog)
    layout = QVBoxLayout(dialog)
    layout.addWidget(button)
    clicks = []
    button.clicked.connect(lambda: clicks.append(1))
    _show(host, qapp)
    _show(dialog, qapp)

    QTest.keyClick(button, Qt.Key.Key_Space)
    qapp.processEvents()

    assert clicks == [1]
    assert host.pressed == []


def test_space_on_a_window_button_still_clicks(qapp, sidebar_keys):
    """ドックの外のボタンが、スペースで押せなくなる。"""
    host = _Host()
    button = QPushButton("ok", host)
    clicks = []
    button.clicked.connect(lambda: clicks.append(1))
    host.setCentralWidget(button)
    _show(host, qapp)

    QTest.keyClick(button, Qt.Key.Key_Space)
    qapp.processEvents()

    assert clicks == [1]
    assert host.pressed == []


def test_hiding_a_dock_drops_focus_inside_it(qapp, sidebar_keys, monkeypatch):
    """ドックを閉じても、中の入力欄にフォーカスが残る。"""
    host = _Host()
    dock = QDockWidget("side", host)
    edit = QLineEdit()
    dock.setWidget(edit)
    host.addDockWidget(Qt.DockWidgetArea.RightDockWidgetArea, dock)
    _show(host, qapp)
    monkeypatch.setattr(qapp.__class__, "focusWidget", lambda _app: edit)

    dock.hide()
    qapp.processEvents()

    assert host.focus_returns == 1
