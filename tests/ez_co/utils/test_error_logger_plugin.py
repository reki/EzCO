"""対象: ez_co.utils.error_logger"""
from pathlib import Path

import pytest

from ez_co.plugins import manager as plugin_manager
from ez_co.utils.error_logger import initialize_error_logger, report_error
from ez_co.utils.language_manager import get_log_text


class _Loaded:
    """表示名の検索に使う、読み込み済みプラグインの代用品。"""

    plugin_id = "com.example.probe"
    name = "Probe"
    zip_path = Path("C:/plugins/probe")



class _Manager:
    """ファイル名でも ID でも Probe を返すマネージャの代用品。"""

    def __init__(self):
        """読み込み済みを1件だけ持つ。"""
        self.plugins = [_Loaded()]
        self.candidates = []

    def get_plugin(self, key: str):
        """ID が一致するプラグインを返す。

        Args:
            key: 検索する ID。

        Returns:
            一致したプラグイン。ファイル名だけでは None。
        """
        if key == _Loaded.plugin_id:
            return self.plugins[0]
        return None



def _plugin_exception() -> RuntimeError:
    """ホスト関数の内側で、プラグイン ID 付きの関数が例外を出す。

    Returns:
        捕捉した例外。プラグイン側とホスト側のフレームを両方持つ。
    """
    code = compile(
        "def plugin_call():\n    raise RuntimeError('inside plugin')\n",
        "C:/plugins/probe/src/plugin.py",
        "exec",
    )
    namespace = {"__ezco_plugin_id__": "com.example.probe"}
    exec(code, namespace)

    def host_call(callback):
        """プラグイン関数を呼ぶホスト側のフレームを積む。

        Args:
            callback: プラグインの関数。
        """
        callback()

    try:
        host_call(namespace["plugin_call"])
    except RuntimeError as exc:
        return exc
    raise AssertionError("plugin exception was not raised")



def _write(tmp_path: Path, exc: BaseException, plugin_id: str | None) -> str:
    """一時ディレクトリのエラーログへ例外を書き、全文を返す。

    Args:
        tmp_path: ログを書くディレクトリ。
        exc: 記録する例外。
        plugin_id: 記録時に渡すプラグイン ID。省略は None。

    Returns:
        ログファイルの全文。
    """
    logger = initialize_error_logger(tmp_path)
    report_error("setup", exc, plugin_id=plugin_id)
    return logger.log_file.read_text(encoding="utf-8")



def test_plugin_error_log_names_the_plugin_and_keeps_its_frames(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """プラグイン名と ID が無く、プラグイン内のフレームにホスト関数が混ざる。"""
    monkeypatch.setattr(plugin_manager, "current_plugin_manager", lambda: _Manager())
    text = _write(tmp_path, _plugin_exception(), "probe")
    label = get_log_text("plugin_error_name", name="Probe", plugin_id="com.example.probe")
    section = text.split(get_log_text("plugin_error_trace"), 1)[1]

    assert label in text
    assert "Probe (com.example.probe) / setup" in text
    assert "plugin_call" in section
    assert "inside plugin" in section
    assert "host_call" not in section
    assert "host_call" in text.split(get_log_text("plugin_error_trace"), 1)[0]



def test_plugin_error_log_keeps_id_when_name_is_unknown(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """表示名が取れないとき、プラグイン ID とプラグイン内のフレームが落ちる。"""
    monkeypatch.setattr(plugin_manager, "current_plugin_manager", lambda: None)
    text = _write(tmp_path, _plugin_exception(), "com.example.probe")
    section = text.split(get_log_text("plugin_error_trace"), 1)[1]

    assert get_log_text("plugin_error_id", plugin_id="com.example.probe") in text
    assert "com.example.probe / setup" in text
    assert "plugin_call" in section
    assert "host_call" not in section



def test_plugin_error_log_infers_plugin_from_the_frame(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """plugin_id を渡さない呼び出しで、フレーム上のプラグイン名と ID が落ちる。"""
    monkeypatch.setattr(plugin_manager, "current_plugin_manager", lambda: _Manager())
    text = _write(tmp_path, _plugin_exception(), None)

    assert get_log_text("plugin_error_name", name="Probe", plugin_id="com.example.probe") in text
    assert "plugin_call" in text.split(get_log_text("plugin_error_trace"), 1)[1]



def test_plugin_error_log_without_plugin_frames_still_names_the_plugin(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
):
    """プラグイン内のフレームが無いとき、名前と ID は残り、空のプラグイントレース見出しは出ない。"""
    monkeypatch.setattr(plugin_manager, "current_plugin_manager", lambda: _Manager())
    try:
        raise RuntimeError("host only")
    except RuntimeError as exc:
        text = _write(tmp_path, exc, "com.example.probe")

    assert get_log_text("plugin_error_name", name="Probe", plugin_id="com.example.probe") in text
    assert get_log_text("plugin_error_trace") not in text
