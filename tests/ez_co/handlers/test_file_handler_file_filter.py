"""対象: ez_co.handlers.file_handler — 一覧フィルタは書庫キャッシュの生エントリを変えない。"""
import io
import zipfile
from pathlib import Path
from types import SimpleNamespace

from PIL import Image

from ez_co.handlers.file_handler import FileHandler
from ez_co.plugins.api import BUILTIN_PROVIDER_ID, FileKind
from ez_co.plugins.manager import HandlerDecision


class _FilterHost:
    """テストが渡す一覧と、残す名前を覚える。"""

    def __init__(self):
        """フィルタを有効にし、呼び出しを空にする。"""
        self.enabled = True
        self.calls = 0
        self.roots = []
        self.drop_names = set()

    def has_file_filters(self) -> bool:
        """フィルタを掛けるなら True。

        Returns:
            有効なら True。
        """
        return self.enabled

    def filter_file_list(self, entries):
        """名前が落ちる対象の要素を除いて返す。

        Args:
            entries: ホストが渡した一覧。

        Returns:
            残す要素。無効ならここまで来ない。
        """
        self.calls += 1
        self.roots.extend(entry.root for entry in entries)
        if not self.drop_names:
            return list(entries)
        return [entry for entry in entries if entry.name not in self.drop_names]


def _handler(monkeypatch):
    """書庫を組み込みアーカイブとして扱う FileHandler を返す。

    Returns:
        フィルタホストを付けた FileHandler と、そのホスト。
    """
    monkeypatch.setattr(FileHandler, "_start_workers", lambda self: None)
    monkeypatch.setattr(FileHandler, "_is_plugin_image", lambda self, file: False)

    def resolve(self, file_path):
        """zip は書庫、それ以外は画像として返す。

        Args:
            file_path: 調べるファイル。

        Returns:
            組み込みの決定。
        """
        kind = FileKind.ARCHIVE if Path(file_path).suffix.lower() == ".zip" else FileKind.IMAGE
        return HandlerDecision(BUILTIN_PROVIDER_ID, kind)

    monkeypatch.setattr(FileHandler, "_resolve_handler", resolve)
    config = SimpleNamespace(
        cache={"memory_limit": "8MB", "prefetch_pages": 1, "optimize_large_images": False},
        debug={"keep_archive_handles": False, "cache_archive_metadata": True},
        plugins={},
        archive={"enabled": True},
    )
    handler = FileHandler(config)
    host = _FilterHost()
    handler.plugin_manager = SimpleNamespace(host=host)
    return handler, host


def _png(path: Path) -> None:
    """小さな PNG を書く。

    Args:
        path: 書く場所。
    """
    Image.new("RGB", (2, 2), (0, 0, 0)).save(path, format="PNG")


def _zip(path: Path, names) -> None:
    """名前だけの PNG を入れた ZIP を書く。

    Args:
        path: ZIP のパス。
        names: 書庫内の名前。
    """
    with zipfile.ZipFile(path, "w") as archive:
        for name in names:
            buffer = io.BytesIO()
            Image.new("RGB", (2, 2), (1, 1, 1)).save(buffer, format="PNG")
            archive.writestr(name, buffer.getvalue())


def test_archive_filter_keeps_raw_cache_entries(tmp_path, monkeypatch):
    """一覧から落とすと書庫キャッシュの生エントリも消え、無効化のあと戻らない。"""
    handler, host = _handler(monkeypatch)
    archive = tmp_path / "book.zip"
    _zip(archive, ["keep.png", "skip.png"])
    host.drop_names = {"skip.png"}
    found = handler._expand_archive(archive)
    names = {str(item).rsplit("|", 1)[-1] for item in found}
    assert names == {"keep.png"}
    cached = handler._cached_archive_entries(archive)
    assert cached is not None
    assert set(cached) == {"keep.png", "skip.png"}
    calls = host.calls
    host.enabled = False
    host.drop_names = set()
    restored = handler._expand_archive(archive)
    assert {str(item).rsplit("|", 1)[-1] for item in restored} == {"keep.png", "skip.png"}
    assert host.calls == calls


def test_directory_filter_uses_opened_folder_as_only_root(tmp_path, monkeypatch):
    """フォルダ走査が、中の書庫を別の root にしてフィルタを足す。"""
    handler, host = _handler(monkeypatch)
    folder = tmp_path / "books"
    bonus = folder / "bonus"
    bonus.mkdir(parents=True)
    _png(folder / "loose.png")
    _zip(bonus / "book.zip", ["001.png"])
    found = handler._scan_directory(folder)
    assert host.calls == 1
    assert set(host.roots) == {folder.as_posix()}
    texts = [str(item).replace("\\", "/") for item in found]
    assert any(item.endswith("loose.png") for item in texts)
    assert any("book.zip|001.png" in item for item in texts)


def test_no_file_filter_does_not_call_callback(tmp_path, monkeypatch):
    """フィルタが無い展開で callback が呼ばれる。"""
    handler, host = _handler(monkeypatch)
    host.enabled = False
    archive = tmp_path / "book.zip"
    _zip(archive, ["a.png"])
    found = handler._expand_archive(archive)
    assert len(found) == 1
    assert host.calls == 0


def test_open_files_keeps_empty_filter_result(tmp_path, monkeypatch):
    """1枚を落とした結果が、元のファイルに戻って開く。"""
    handler, host = _handler(monkeypatch)
    image = tmp_path / "a.png"
    _png(image)
    host.drop_names = {"a.png"}
    assert handler.open_files([image]) is False
    assert handler.current_files == []
