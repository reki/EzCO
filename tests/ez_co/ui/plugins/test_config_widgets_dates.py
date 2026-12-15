"""対象: ez_co.ui.plugins.config_widgets — 日付入力の変化通知。"""
import pytest

from ez_co.plugins.host import ConfigField
from ez_co.ui.plugins.config_widgets import MultiRows, connect_value_changed, make_single_widget

# このモジュールのテストは QApplication 付きで動かす。
pytestmark = pytest.mark.usefixtures("qapp")


def test_multiple_date_rows_open_and_report_a_change():
    """複数の日付行を作ると valueChanged が無くて落ち、日付を変えても行の変化が来ない。"""
    field = ConfigField(key="day_multi", value_type="date", multiple=True)
    rows = MultiRows(field, [1789344000])
    seen = []
    rows.valueChanged.connect(lambda value: seen.append(value))
    editor = rows._inners[0]
    editor.setDate(editor.date().addDays(1))
    assert seen
    assert seen[-1] != [1789344000]


def test_multiple_datetime_rows_open_and_report_a_change():
    """複数の日時行を作ると valueChanged が無くて落ち、日時を変えても行の変化が来ない。"""
    field = ConfigField(key="moment_multi", value_type="datetime", multiple=True)
    rows = MultiRows(field, [1789387200])
    seen = []
    rows.valueChanged.connect(lambda value: seen.append(value))
    editor = rows._inners[0]
    editor.setDateTime(editor.dateTime().addSecs(60))
    assert seen
    assert seen[-1] != [1789387200]


def test_single_date_change_notifies():
    """単一の日付を変えても、変化の通知が来ない。"""
    field = ConfigField(key="day", value_type="date")
    widget = make_single_widget(field, 1789344000)
    seen = []
    connect_value_changed(widget, lambda: seen.append(True))
    widget.setDate(widget.date().addDays(1))
    assert seen == [True]


def test_single_datetime_change_notifies():
    """単一の日時を変えても、変化の通知が来ない。"""
    field = ConfigField(key="moment", value_type="datetime")
    widget = make_single_widget(field, 1789387200)
    seen = []
    connect_value_changed(widget, lambda: seen.append(True))
    widget.setDateTime(widget.dateTime().addSecs(60))
    assert seen == [True]
