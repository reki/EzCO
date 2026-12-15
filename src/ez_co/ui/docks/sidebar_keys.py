"""サイドバーのボタンがスペースキーをショートカットから奪わないようにする。"""
import shiboken6
from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import (
    QAbstractButton,
    QApplication,
    QDialog,
    QDockWidget,
    QMainWindow,
)

_filter = None


class SidebarKeyFilter(QObject):
    """ドック内のボタンからスペースと、閉じたあとのフォーカスを外す。"""

    def __init__(self, parent=None):
        """転送中の再入を止める印を下ろす。

        Args:
            parent: 生存を合わせる QApplication。
        """
        super().__init__(parent)
        self._installed = False
        self._forwarding = False

    def eventFilter(self, watched, event):
        """サイドバーのボタンへスペースを渡さず、閉じたドックのフォーカスを戻す。

        Args:
            watched: イベントの対象。
            event: 届いたイベント。

        Returns:
            スペースをボタンへ渡さないとき True。
        """
        if self._forwarding:
            return _swallow_forwarded_space(watched, event)
        if event.type() == QEvent.Type.Hide and isinstance(watched, QDockWidget):
            _release_dock_focus(watched)
            return False
        if event.type() in (QEvent.Type.Show, QEvent.Type.MouseButtonPress):
            _drop_sidebar_button_focus(watched)
            return False
        if event.type() not in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
            return False
        if event.key() != Qt.Key.Key_Space:
            return False
        if not isinstance(watched, QAbstractButton) or not _is_sidebar_button(watched):
            return False
        window = _main_window(watched)
        if window is None:
            return False
        self._forwarding = True
        try:
            if event.type() == QEvent.Type.KeyPress:
                window.keyPressEvent(event)
            else:
                window.keyReleaseEvent(event)
        finally:
            self._forwarding = False
        return True


def install_sidebar_key_filter() -> None:
    """アプリケーションへ、サイドバーのスペースフィルタを一度だけ付ける。"""
    global _filter
    app = QApplication.instance()
    if app is None:
        return
    if _filter is None:
        _filter = SidebarKeyFilter(app)
    if _filter._installed:
        return
    app.installEventFilter(_filter)
    _filter._installed = True


def remove_sidebar_key_filter() -> None:
    """テストが他のボタン操作へ影響しないよう、スペースフィルタを外す。"""
    app = QApplication.instance()
    if app is None or _filter is None or not _filter._installed:
        return
    app.removeEventFilter(_filter)
    _filter._installed = False


def _swallow_forwarded_space(watched, event) -> bool:
    """転送中にボタンへ届いたスペースは、もう一度転送せず捨てる。

    Args:
        watched: イベントの対象。
        event: 届いたイベント。

    Returns:
        スペースをボタンへ渡さないとき True。
    """
    if event.type() not in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease):
        return False
    if event.key() != Qt.Key.Key_Space:
        return False
    return isinstance(watched, QAbstractButton) and _is_sidebar_button(watched)


def _drop_sidebar_button_focus(watched) -> None:
    """ドック内のボタンをクリックしてもフォーカスが残らないようにする。

    Args:
        watched: 表示または押下の対象。
    """
    if not isinstance(watched, QAbstractButton):
        return
    if not _is_sidebar_button(watched):
        return
    if watched.focusPolicy() == Qt.FocusPolicy.NoFocus:
        return
    watched.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    if QApplication.focusWidget() is watched:
        window = _main_window(watched)
        if window is not None and window.isVisible():
            window.setFocus(Qt.FocusReason.OtherFocusReason)
        else:
            watched.clearFocus()


def _release_dock_focus(dock: QDockWidget) -> None:
    """閉じたドックの中に残っているフォーカスを、メインウィンドウへ戻す。

    Args:
        dock: 非表示になったドック。
    """
    app = QApplication.instance()
    if app is None or not shiboken6.isValid(dock):
        return
    focus = app.focusWidget()
    if focus is None or not shiboken6.isValid(focus):
        return
    if focus is not dock and not dock.isAncestorOf(focus):
        return
    if _inside_dialog(focus):
        return
    window = _main_window(dock)
    if window is not None and shiboken6.isValid(window) and window.isVisible():
        window.setFocus(Qt.FocusReason.OtherFocusReason)
        return
    focus.clearFocus()


def _is_sidebar_button(widget) -> bool:
    """ドックの中にあり、ダイアログの中には無いボタンかを返す。

    Args:
        widget: 調べるボタン。

    Returns:
        サイドバーのボタンのとき True。
    """
    dock = False
    current = widget.parentWidget()
    while current is not None:
        if isinstance(current, QDialog):
            return False
        if isinstance(current, QDockWidget):
            dock = True
        current = current.parentWidget()
    return dock


def _inside_dialog(widget) -> bool:
    """ダイアログの中かを返す。

    Args:
        widget: 調べるウィジェット。

    Returns:
        親にダイアログがあるとき True。
    """
    current = widget
    while current is not None:
        if isinstance(current, QDialog):
            return True
        current = current.parentWidget()
    return False


def _main_window(widget):
    """ボタンから辿れるメインウィンドウを返す。

    Args:
        widget: 起点。

    Returns:
        親にある QMainWindow。無ければ None。
    """
    current = widget
    while current is not None:
        if isinstance(current, QMainWindow):
            return current
        current = current.parentWidget()
    return None
