"""対象: ez_co.ui.plugins.plugin_dialog — 一覧の初期行順。"""
from pathlib import Path
from types import SimpleNamespace

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QTableWidget

from ez_co.plugins.manager import SkippedPlugin
from ez_co.ui.plugins.plugin_dialog import PLUGIN_COLUMNS, PluginDialog

# このモジュールのテストは QApplication 付きで動かす。
pytestmark = pytest.mark.usefixtures("qapp")


def _plugin(name, plugin_id):
    """名前だけ違う読み込み済み行を返す。

    Args:
        name: 一覧に出す名前。
        plugin_id: プラグイン ID。

    Returns:
        表に足せるプラグイン。
    """
    return SimpleNamespace(
        plugin_id=plugin_id,
        name=name,
        formats=[],
        has_sidebar=False,
        error=None,
        manifest=SimpleNamespace(version="1.0.0", description=""),
        zip_path=Path("."),
    )



def test_filled_rows_stay_in_load_order():
    """読み込み順が名前順でなくても、表が名前の昇順にならない。"""
    dialog = PluginDialog.__new__(PluginDialog)
    dialog.plugin_manager = SimpleNamespace(
        plugins=[_plugin("Zed", "com.example.z"), _plugin("Alpha", "com.example.a")],
        skipped=[
            SkippedPlugin(
                path=Path("Middle"),
                plugin_id="com.example.m",
                name="Middle",
                version="1.0.0",
                reason="not_selected",
            )
        ],
        failed=[],
    )
    dialog._enabled = {}
    dialog.plugin_table = QTableWidget(0, len(PLUGIN_COLUMNS))
    dialog._set_action_cells = lambda index, plugin: None
    dialog._fill_plugin_table()
    names = [
        dialog.plugin_table.item(row, PLUGIN_COLUMNS.index("name")).text()
        for row in range(dialog.plugin_table.rowCount())
    ]
    assert names == ["Alpha", "Middle", "Zed"]
    header = dialog.plugin_table.horizontalHeader()
    assert header.sortIndicatorSection() == PLUGIN_COLUMNS.index("name")
    assert header.sortIndicatorOrder() == Qt.SortOrder.AscendingOrder
