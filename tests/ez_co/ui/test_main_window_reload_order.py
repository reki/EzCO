"""対象: ez_co.ui.main_window — タブを読み直す順。"""
from ez_co.ui.main_window import open_tab_reload_order


def test_reload_order_starts_at_the_current_tab():
    """今のタブが先頭以外でも、読み直しが先頭のタブから始まる。"""
    assert open_tab_reload_order(4, 2) == [2, 0, 1, 3]


def test_reload_order_is_empty_without_tabs():
    """タブが無いのに、読み直す番号が残る。"""
    assert open_tab_reload_order(0, 0) == []


def test_reload_order_uses_the_first_tab_when_current_is_out_of_range():
    """範囲外の今のタブでも、その番号のまま並ぶ。"""
    assert open_tab_reload_order(3, -1) == [0, 1, 2]
    assert open_tab_reload_order(3, 9) == [0, 1, 2]
