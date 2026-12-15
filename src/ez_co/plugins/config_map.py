"""map 型のメモリ上の対応表。保存とイベントはホストの set_config が行う。"""
from __future__ import annotations

import math
from collections.abc import MutableMapping


class _MapJsonError(Exception):
    """JSON にできない map の値。保存側が失敗として扱うために受ける。"""


def clone_map_tree(value):
    """dict と list だけをコピーし、葉はそのまま返す。

    Args:
        value: コピーする値。

    Returns:
        容器を共有しないコピー。
    """
    if isinstance(value, dict):
        return {key: clone_map_tree(item) for key, item in value.items()}
    if isinstance(value, list):
        return [clone_map_tree(item) for item in value]
    return value


def export_json_map(value):
    """map の値を JSON にできる dict にする。

    Args:
        value: MapConfig または dict。

    Returns:
        キーが文字列の dict。対応表でない、または JSON にできないときは None。
    """
    if isinstance(value, MapConfig):
        raw = value._data
    elif isinstance(value, dict):
        raw = value
    else:
        return None
    try:
        return _json_value(raw, mapping=True)
    except _MapJsonError:
        # JSON にできない値は保存しない。呼び出し側が失敗として扱う。
        return None


def normalize_map_default(default) -> dict:
    """登録時の既定を JSON の対応表にする。

    Args:
        default: 登録時の既定。

    Returns:
        保存できる dict。対応表でなければ空。
    """
    exported = export_json_map(default)
    if exported is None:
        return {}
    return exported


def load_map_config(value, default=None) -> MapConfig:
    """保存値か既定から、新しい map を作る。

    Args:
        value: 保存値。対応表でなければ既定を使う。
        default: 保存値が対応表でないときの既定。

    Returns:
        容器を共有しない MapConfig。
    """
    exported = export_json_map(value)
    if exported is None:
        exported = export_json_map(default)
    if exported is None:
        exported = {}
    return MapConfig(exported)


def _json_value(value, mapping: bool):
    """JSON にできる値へコピーする。できなければ失敗にする。

    Args:
        value: 調べる値。
        mapping: True なら最上位は対応表でなければならない。

    Returns:
        コピーした JSON 値。

    Raises:
        _MapJsonError: キーが文字列でない、または JSON の値でないとき。
    """
    if isinstance(value, dict):
        copied = {}
        for key, item in value.items():
            if not isinstance(key, str):
                raise _MapJsonError()
            copied[key] = _json_value(item, mapping=False)
        return copied
    if mapping:
        raise _MapJsonError()
    if isinstance(value, list):
        return [_json_value(item, mapping=False) for item in value]
    if value is None or isinstance(value, str) or isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            raise _MapJsonError()
        return value
    raise _MapJsonError()


class MapConfig(MutableMapping):
    """プラグインがメモリ上で編集する map。DB にもイベントにも触らない。"""

    def __init__(self, data=None):
        """対応表の容器だけをコピーして持つ。

        Args:
            data: 初期値。dict か MapConfig。それ以外は空。
        """
        if isinstance(data, MapConfig):
            source = data._data
        elif isinstance(data, dict):
            source = data
        else:
            source = {}
        self._data = clone_map_tree(source)

    def __getitem__(self, key):
        """キーの値を返す。

        Args:
            key: 対応表のキー。

        Returns:
            そのキーの値。
        """
        return self._data[key]

    def __setitem__(self, key, value):
        """キーの値をメモリ上で置き換える。

        Args:
            key: 対応表のキー。
            value: 置く値。
        """
        self._data[key] = value

    def __delitem__(self, key):
        """キーをメモリ上から消す。

        Args:
            key: 消すキー。
        """
        del self._data[key]

    def __iter__(self):
        """キーを順に返す。

        Returns:
            キーのイテレータ。
        """
        return iter(self._data)

    def __len__(self):
        """キーの数を返す。

        Returns:
            件数。
        """
        return len(self._data)

    def __repr__(self) -> str:
        """中身の dict と同じ表示を返す。

        Returns:
            repr。
        """
        return repr(self._data)

    def __str__(self) -> str:
        """中身の dict と同じ文字列を返す。

        Returns:
            表示用の文字列。
        """
        return str(self._data)
