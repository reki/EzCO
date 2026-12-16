"""画像とアーカイブの読み込み、キャッシュ、先読みを行う。"""

import os
import py7zr
import rarfile
import tarfile
import gzip
import bz2
import lzma
from pathlib import Path
from typing import List, Optional, Generator, Union, Tuple
from PIL import Image
import io
import logging
import shutil
import time
import threading
import traceback
import tempfile
import re
import weakref
from ez_co.enums.archives import ArchiveInfo, ArchiveType
from ez_co.enums.images import ImageInfo
from ez_co.enums.encodings import EncodingInfo
from ez_co.handlers.image_load_scheduler import ImageLoadScheduler, ImageLoadTask
from ez_co.handlers.virtual_path_handler import VirtualPathHandler
from ez_co.handlers.archive_password import (
    PASSWORD_ARCHIVE_TYPES,
    apply_rar_password,
    apply_zip_password,
    get_session_password,
    open_zip,
    seven_zip_password_arg,
)
from ez_co.handlers.pdf_handler import list_pdf_entries, load_pdf_image
from ez_co.utils.language_manager import get_text, get_log_text
import humanfriendly
logger = logging.getLogger(__name__)
# プラグイン読み取りロック表を守るロック
_PLUGIN_READ_LOCKS_GUARD = threading.Lock()
# プラグインごとの読み取りロック
_PLUGIN_READ_LOCKS = {}


def natural_sort_key(path):
    """自然順序ソート用のキー生成関数（数字を考慮）。

    Args:
        path: ソートするパス。

    Returns:
        ファイル名を小文字化し、数字を整数に分けた部品の列。
    """
    # ファイル名を取得（仮想パスの場合は|以降の部分を取得）
    path_str = str(path)
    if '|' in path_str:
        # 仮想パスの場合（archive://path|filename形式）
        filename = path_str.split('|')[-1]
    else:
        # 通常のパスの場合
        filename = str(path.name)

    # ファイル名から数字と文字を分離してソート
    parts = []
    for part in re.split(r'(\d+)', filename.lower()):
        if part.isdigit():
            parts.append(int(part))
        else:
            parts.append(part)
    return parts


class FileHandler:
    """開いているファイル列、画像キャッシュ、先読みをまとめて扱う。"""
    # 画像拡張子をenumから取得
    SUPPORTED_IMAGE_EXTENSIONS = ImageInfo.get_all_extensions()
    # 対応するアーカイブの拡張子
    SUPPORTED_ARCHIVE_EXTENSIONS = ArchiveInfo.get_all_extensions()

    def __init__(self, config=None, plugin_manager=None):
        """設定とプラグインマネージャを保持し、ワーカーと一時ディレクトリを用意する。

        Args:
            config: 設定。無ければ None。
            plugin_manager: プラグインマネージャ。無ければ後で取得する。
        """
        self.config = config
        self.plugin_manager = plugin_manager
        self.current_files = []
        self._cache_key_to_index = {}
        self.current_index = 0
        self.current_archive = None
        self.current_archive_path = None
        # 新しいファイルハンドル管理設定用
        self.archive_metadata_cache = {}
        self._archive_metadata_lock = threading.RLock()
        self._archive_metadata_source_locks = weakref.WeakValueDictionary()
        self._archive_metadata_epoch = 0
        self._performance_local = threading.local()
        self.image_cache = {}
        self._cache_usage = {}
        self.cache_size = 0
        self._cache_lock = threading.RLock()
        # 設定からキャッシュサイズを読み込み、humanfriendlyでパース
        self.cache_limit = self._parse_cache_size()
        self._on_image_loaded = None
        self._on_error_occurred = None  # エラー発生時のコールバック
        self._archive_password_provider = None
        self._current_loading = None
        self._loading_lock = threading.Lock()
        # 処理停止フラグ
        self._stop_all_loading = threading.Event()
        self._current_session_id = 0
        self._session_lock = threading.Lock()
        self._last_navigation_direction = 1
        self._prefetched_evicted_before_use = 0
        self._scheduler = None
        self._start_workers()
        # 一時ディレクトリの作成
        self.temp_dir = None
        self._create_temp_dir()

    def _start_workers(self):
        """設定のワーカー数で画像読込スケジューラを始める。"""
        worker_count = getattr(self.config, "effective_image_loader_workers", 3)
        self._scheduler = ImageLoadScheduler(
            self._load_scheduled_task,
            self._is_session_active,
            worker_count=worker_count,
        )

    def stop_all_loading(self):
        """現在進行中のすべての読み込み処理を停止する。

        Returns:
            停止後の新しいセッション ID。
        """
        logger.info(get_log_text("file_handler_stopping_all_loading"))

        # 停止フラグを設定
        self._stop_all_loading.set()

        # 新しいセッションIDを生成
        with self._session_lock:
            self._current_session_id += 1
            current_session = self._current_session_id
            logger.info(get_log_text("file_handler_new_session_started", session_id=current_session))

        if self._scheduler is not None:
            self._scheduler.cancel_pending()
        with self._archive_metadata_lock:
            self._archive_metadata_epoch += 1
            self.archive_metadata_cache.clear()
        self._prefetched_evicted_before_use = 0

        # キャッシュをクリア（大きなアーカイブファイルのメモリを解放）
        self._clear_image_cache()

        # 停止フラグをリセット
        self._stop_all_loading.clear()

        logger.info(get_log_text("file_handler_all_loading_stopped", session_id=current_session))

        return current_session

    def _clear_image_cache(self):
        """画像キャッシュを完全にクリア"""
        with self._cache_lock:
            logger.info(get_log_text("file_handler_clearing_image_cache", cache_size=len(self.image_cache), memory_size=self.cache_size))
            self.image_cache.clear()
            self._cache_usage.clear()
            self.cache_size = 0
            logger.info(get_log_text("file_handler_image_cache_cleared"))

    def _cache_key_for_file(self, file) -> Optional[str]:
        """ファイルからキャッシュキーを作る。

        Args:
            file: 対象ファイル。

        Returns:
            仮想パスなら解決したアーカイブパスと内部名。通常パスは解決した文字列。仮想パスを解析できなければ None。
        """
        file_str = str(file)
        if VirtualPathHandler.is_virtual_path(file_str) or file_str.startswith("archive://") or file_str.startswith("archive:\\"):
            result = VirtualPathHandler.parse_virtual_path(file_str)
            if not result:
                return None
            archive_path, filename = result
            return f"{str(Path(archive_path).resolve())}|{filename}"
        try:
            return str(Path(file).resolve())
        except Exception:
            # パスを解決できなければ、解決前の文字列を返す
            return file_str

    def _rebuild_file_index_map(self) -> None:
        """確定した current_files から、キャッシュキーの最初の index を引く表を作る。"""
        mapping = {}
        for index, file in enumerate(self.current_files):
            key = self._cache_key_for_file(file)
            if key:
                mapping.setdefault(key, index)
        self._cache_key_to_index = mapping

    def _is_virtual_file(self, file) -> bool:
        """ファイルが仮想パスかどうかを返す。

        Args:
            file: 対象ファイル。

        Returns:
            仮想パスなら真。
        """
        file_str = str(file)
        return (
            VirtualPathHandler.is_virtual_path(file_str)
            or file_str.startswith("archive://")
            or file_str.startswith("archive:\\")
        )

    def _navigation_snapshot(self) -> tuple[tuple, int]:
        """list/indexを同じ時点の組として取得する。

        Returns:
            ファイル列のタプルと現在の index。
        """
        for _ in range(3):
            files_object = self.current_files
            index = self.current_index
            files = tuple(files_object)
            if files_object is self.current_files and index == self.current_index:
                return files, index
        return tuple(self.current_files), self.current_index

    def _pinned_cache_keys(self) -> set:
        """現在ページとその前後のキャッシュキーを返す。

        Returns:
            退避対象から外すキャッシュキー。
        """
        keys = set()
        files, current_index = self._navigation_snapshot()
        if not files:
            return keys
        for offset in (0, -1, 1):
            index = current_index + offset
            if 0 <= index < len(files):
                key = self._cache_key_for_file(files[index])
                if key:
                    keys.add(key)
        return keys

    def _cache_get(self, cache_key: str, *, mark_used: bool = False) -> Optional[Image.Image]:
        """キャッシュから画像を取り出す。

        Args:
            cache_key: キャッシュキー。
            mark_used: 真なら、見つかった項目を使用済みにする。

        Returns:
            見つかった画像。無ければ None。
        """
        with self._cache_lock:
            image = self.image_cache.get(cache_key)
            if image is not None and mark_used:
                usage = self._cache_usage.get(cache_key)
                if usage is not None:
                    usage["used"] = True
            return image

    def _cache_put(
        self,
        cache_key: str,
        image: Image.Image,
        estimated_size: int,
        *,
        prefetched: bool = False,
    ) -> None:
        """画像をキャッシュへ入れ、上限を超えた分を捨てる。

        Args:
            cache_key: キャッシュキー。
            image: 保存する画像。
            estimated_size: 画像の推定バイト数。
            prefetched: 先読みで入れたとき真。
        """
        with self._cache_lock:
            old = self.image_cache.get(cache_key)
            if old is not None and old is not image:
                self.cache_size -= self._estimate_image_size(old)
            self.image_cache[cache_key] = image
            self._cache_usage[cache_key] = {
                "prefetched": bool(prefetched),
                "used": not prefetched,
            }
            if old is not image:
                self.cache_size += estimated_size
            self._evict_cache_unlocked()

    def _cache_put_if_session_active(
        self,
        cache_key: str,
        image: Image.Image,
        estimated_size: int,
        session_id: int,
        *,
        prefetched: bool,
    ) -> bool:
        """session確認とcache反映をstop_all_loadingに対して不可分にする。

        Args:
            cache_key: キャッシュキー。
            image: 保存する画像。
            estimated_size: 画像の推定バイト数。
            session_id: 読込開始時のセッション。
            prefetched: 先読みで入れたとき真。

        Returns:
            セッションが有効なら格納して真。無効なら偽。
        """
        with self._session_lock:
            if (
                session_id != self._current_session_id
                or self._stop_all_loading.is_set()
            ):
                return False
            self._cache_put(
                cache_key,
                image,
                estimated_size,
                prefetched=prefetched,
            )
            return True

    def _performance_logging_enabled(self) -> bool:
        """性能ログが有効かどうかを返す。

        Returns:
            debug が有効なら真。
        """
        return bool(
            self.config
            and hasattr(self.config, "debug")
            and isinstance(self.config.debug, dict)
            and self.config.debug.get("enabled", False)
        )

    def _log_load_performance(self, **values) -> None:
        """画像読込の性能ログを出す。

        Args:
            values: ログへ並べる項目。
        """
        if not self._performance_logging_enabled():
            return
        scheduler = self._scheduler.snapshot() if self._scheduler is not None else {}
        logger.debug(
            get_log_text(
                "debug_image_load_performance",
                details=", ".join(
                    f"{key}={value}"
                    for key, value in {
                        **values,
                        **scheduler,
                        "cache_size": self.cache_size,
                        "cache_limit": self.cache_limit,
                        "prefetched_evicted_before_use": self._prefetched_evicted_before_use,
                    }.items()
                ),
            )
        )

    def _schedule_on_main_thread(self, func) -> None:
        """関数を GUI スレッドで後から呼ぶ。

        Args:
            func: メインスレッドで呼ぶ関数。
        """
        try:
            from PySide6.QtCore import QTimer
            from PySide6.QtWidgets import QApplication

            app = QApplication.instance()
            if app is None:
                return
            QTimer.singleShot(0, app, func)
        except Exception as e:
            # GUI への予約に失敗したらログして、呼び出しを捨てる
            logger.error(get_log_text("debug_failed_to_call_image_loaded_callback", error=e))

    def _get_current_session_id(self) -> int:
        """現在のセッションIDを取得する。

        Returns:
            現在のセッション ID。
        """
        with self._session_lock:
            return self._current_session_id

    def _is_session_active(self, session_id: int) -> bool:
        """指定されたセッションがアクティブかチェックする。

        Args:
            session_id: 調べるセッション。

        Returns:
            同じセッションで、停止中でなければ真。
        """
        return session_id == self._get_current_session_id() and not self._stop_all_loading.is_set()

    def open_file(self, file_path: Union[str, Path]) -> bool:
        """単一ファイルを開く。

        Args:
            file_path: 開くファイル。

        Returns:
            開けたら真。
        """
        logger.info(get_log_text("file_handler_opening_single_file", file_path=file_path))
        return self.open_files([file_path])

    def is_archive_supported(self, file_path: Union[str, Path]) -> bool:
        """アーカイブファイルがサポートされているかチェックする。

        Args:
            file_path: 調べるファイル。

        Returns:
            設定と解決結果で扱えれば真。
        """
        if not self.config:
            logger.warning(get_log_text("debug_no_config_available_archive_check", file_path=file_path))
            return False
        decision = self._resolve_handler(file_path)
        if decision.is_skipped:
            logger.info(get_log_text("debug_archive_support_disabled_globally", file_path=file_path))
            return False
        if not self.config.archive.get("enabled", True):
            logger.info(get_log_text("debug_archive_support_disabled_globally", file_path=file_path))
            return False
        if decision.is_plugin and decision.is_archive:
            logger.info(get_log_text("debug_plugin_archive_support", file_path=file_path, plugin_id=decision.provider_id))
            return True
        if not decision.is_archive:
            logger.info(get_log_text("debug_archive_type_not_supported", file_path=file_path))
            return False
        # enumからアーカイブタイプを取得
        archive_type = ArchiveInfo.get_archive_type_by_path(str(file_path))
        if archive_type is None:
            logger.info(get_log_text("debug_archive_type_not_supported", file_path=file_path))
            return False
        # 設定キーを取得してサポート状況をチェック
        config_key = ArchiveInfo.get_config_key(archive_type)
        supported = self.config.archive.get(config_key, True)
        logger.info(get_log_text("debug_archive_support", archive_type=ArchiveInfo.get_display_name(archive_type), supported=supported, file_path=file_path))
        return supported

    def _get_plugin_manager(self):
        """プラグインマネージャを返す。

        Returns:
            保持しているマネージャ。無ければ取得して保持する。
        """
        if self.plugin_manager is None:
            from ez_co.plugins.manager import get_plugin_manager
            self.plugin_manager = get_plugin_manager()
        return self.plugin_manager

    def _resolve_handler(self, file_path: Union[str, Path]):
        """パスをどのハンドラで扱うか解決する。

        Args:
            file_path: 調べるファイル。

        Returns:
            プラグイン解決の結果。
        """
        return self._get_plugin_manager().resolve(str(file_path), self.config)

    def _is_handled_archive(self, file_path: Union[str, Path]) -> bool:
        """解決結果がアーカイブかどうかを返す。

        Args:
            file_path: 調べるファイル。

        Returns:
            アーカイブなら真。
        """
        return self._resolve_handler(file_path).is_archive

    def _is_plugin_image(self, file_path: Union[str, Path]) -> bool:
        """プラグインが扱う画像かどうかを返す。

        Args:
            file_path: 調べるファイル。

        Returns:
            プラグインの画像なら真。
        """
        decision = self._resolve_handler(file_path)
        return decision.is_plugin and decision.is_image

    def _is_supported_by_plugins(self, file_path: Union[str, Path]) -> bool:
        """プラグインが扱うファイルかどうかを返す。

        Args:
            file_path: 調べるファイル。

        Returns:
            解決結果に種別があれば真。
        """
        decision = self._resolve_handler(file_path)
        return decision.kind is not None

    def _image_from_bytes(self, data: bytes) -> Optional[Image.Image]:
        """バイト列を画像として読む。

        Args:
            data: 画像のバイト列。

        Returns:
            読み込んだ画像。
        """
        return self._decode_image(io.BytesIO(data))

    def _decode_image(self, source) -> Image.Image:
        """画像を開いてピクセルを読み込む。

        Args:
            source: パスかファイルオブジェクト。

        Returns:
            読み込んだ画像。
        """
        perf_enabled = self._performance_logging_enabled()
        started = time.perf_counter() if perf_enabled else None
        image = Image.open(source)
        image.load()
        if perf_enabled:
            previous = getattr(self._performance_local, "decode_ms", 0.0)
            self._performance_local.decode_ms = (
                previous + (time.perf_counter() - started) * 1000
            )
        return image

    def _reset_thread_performance(self) -> None:
        """このスレッドのデコード時間をリセットする。"""
        if self._performance_logging_enabled():
            self._performance_local.decode_ms = 0.0

    def _thread_decode_ms(self) -> float:
        """このスレッドに積んだデコード時間を返す。

        Returns:
            ミリ秒。未計測なら 0。
        """
        return float(getattr(self._performance_local, "decode_ms", 0.0))

    def _plugin_lock_for(self, plugin) -> threading.RLock:
        """プラグインごとの読込ロックを返す。

        Args:
            plugin: ロックを分けるプラグイン。

        Returns:
            そのプラグイン用の再入ロック。
        """
        plugin_key = id(plugin)
        with _PLUGIN_READ_LOCKS_GUARD:
            return _PLUGIN_READ_LOCKS.setdefault(plugin_key, threading.RLock())

    def _load_plugin_image(self, file_path: Union[str, Path]) -> Optional[Image.Image]:
        """プラグインから単体画像を読む。

        Args:
            file_path: 画像のパス。

        Returns:
            読めた画像。対象外か失敗したら None。
        """
        try:
            decision = self._resolve_handler(file_path)
            if not (decision.plugin and decision.is_image):
                return None
            with self._plugin_lock_for(decision.plugin):
                entry = decision.plugin.read_entry(str(file_path), 0)
            if entry is None:
                return None
            data = entry.data if hasattr(entry, "data") else entry[1]
            return self._image_from_bytes(data)
        except Exception as exc:
            # プラグインの読み取りに失敗したらログして None を返す
            logger.error(get_log_text("debug_plugin_read_failed", file_path=file_path, error=exc))
            return None

    def _expand_plugin_archive(self, archive_path: Path, plugin) -> List[Path]:
        """プラグインアーカイブ内の項目を仮想パスにする。

        Args:
            archive_path: アーカイブのパス。
            plugin: 一覧を出すプラグイン。

        Returns:
            仮想パスのリスト。失敗したら空。
        """
        files = []
        try:
            with self._plugin_lock_for(plugin):
                names = plugin.list_entries(str(archive_path))
        except Exception as exc:
            # プラグインの展開に失敗したらログして、空の一覧を返す
            logger.error(get_log_text("debug_plugin_read_failed", file_path=archive_path, error=exc))
            return files
        for name in names:
            virtual_path = Path(f"archive://{archive_path}|{name}")
            files.append(virtual_path)
            logger.debug(get_log_text("file_handler_found_image_in_archive", decoded_name=name))
        return files

    def _read_plugin_archive_entry(self, archive_path_str: str, filename: str, plugin) -> Optional[Image.Image]:
        """プラグインアーカイブから指定ファイルの画像を読む。

        Args:
            archive_path_str: アーカイブのパス。
            filename: アーカイブ内のファイル名。
            plugin: 読み出すプラグイン。

        Returns:
            読めた画像。見つからないか失敗したら None。
        """
        try:
            with self._plugin_lock_for(plugin):
                names = plugin.list_entries(archive_path_str)
                target_index = None
                normalized = filename.replace("\\", "/")
                for index, name in enumerate(names):
                    if name.replace("\\", "/") == normalized:
                        target_index = index
                        break
                if target_index is None:
                    base = Path(normalized).name
                    for index, name in enumerate(names):
                        if Path(str(name).replace("\\", "/")).name == base:
                            target_index = index
                            break
                if target_index is None:
                    error_msg = get_log_text("debug_file_not_found_in_archive", filename=filename)
                    logger.error(error_msg)
                    self._notify_error("file_not_in_archive", error_msg, archive_path_str)
                    return None
                entry = plugin.read_entry(archive_path_str, target_index)
            if entry is None:
                return None
            data = entry.data if hasattr(entry, "data") else entry[1]
            return self._image_from_bytes(data)
        except Exception as exc:
            # プラグインのエントリ読み取りに失敗したらログして None を返す
            logger.error(get_log_text("debug_plugin_read_failed", file_path=archive_path_str, error=exc))
            return None

    def open_files(self, files: List[Union[str, Path]]) -> bool:
        """複数のファイルを開く。

        Args:
            files: ファイル、ディレクトリ、仮想パスの一覧。

        Returns:
            現在のファイルを開けたら真。有効なファイルが無いときと失敗時は偽。
        """
        try:
            logger.info(get_log_text("file_handler_opening_files", files=files))

            # 既存の読み込み処理をすべて停止
            session_id = self.stop_all_loading()

            # アーカイブ設定の状況をログに出力
            if self.config:
                logger.info(get_log_text("debug_archive_settings", enabled=self.config.archive.get('enabled', True)))
                logger.info(get_log_text("debug_archive_types", archive_types=self.config.archive))
            else:
                logger.warning(get_log_text("debug_no_config_available"))
            # ファイルリストをクリア
            self.current_files = []
            self._rebuild_file_index_map()
            skipped_archives = []
            for file in files:
                logger.info(get_log_text("debug_processing_file", file=file, is_dir=Path(file).is_dir() if hasattr(Path(file), 'is_dir') else 'N/A', exists=Path(file).exists() if hasattr(Path(file), 'exists') else 'N/A'))
                # archive:\... 形式の仮想パスの処理
                if isinstance(file, str) and VirtualPathHandler.is_virtual_path(file):
                    logger.info(get_log_text("debug_processing_virtual_path", file=file))
                    result = VirtualPathHandler.parse_virtual_path(file)
                    if result:
                        archive_path, inner_file = result
                        # アーカイブファイルが存在するかチェック
                        if archive_path.exists():
                            # アーカイブ設定をチェック
                            if not self.is_archive_supported(archive_path):
                                logger.warning(get_log_text("debug_archive_not_supported_by_settings", archive_path=archive_path))
                                skipped_archives.append(str(archive_path))
                                continue
                            # アーカイブ全体を展開してcurrent_filesに追加
                            archive_files = self._expand_archive(archive_path, apply_filter=True)
                            if archive_files:
                                # 指定された画像のインデックスを探す
                                target_index = 0
                                for i, archive_file in enumerate(archive_files):
                                    if str(archive_file).endswith(f"|{inner_file}"):
                                        target_index = i
                                        break
                                # アーカイブ全体を追加
                                self.current_files.extend(archive_files)
                                # 指定された画像のインデックスを設定
                                self.current_index = len(self.current_files) - len(archive_files) + target_index
                                logger.info(get_log_text("debug_added_archive_files", file_count=len(archive_files), current_index=self.current_index))
                            else:
                                logger.warning(get_log_text("debug_no_images_found_in_archive", archive_path=archive_path))
                        else:
                            logger.warning(get_log_text("debug_archive_file_not_found", archive_path=archive_path))
                    else:
                        logger.warning(get_log_text("debug_failed_to_parse_virtual_path", file=file))
                    continue
                # 通常のファイル・ディレクトリの処理
                file_path = Path(file) if isinstance(file, str) else file
                if file_path.is_dir():
                    logger.info(get_log_text("debug_scanning_directory", file_path=file_path))
                    directory_files = self._scan_directory(file_path)
                    self.current_files.extend(directory_files)
                elif file_path.is_file():
                    logger.info(get_log_text("debug_adding_single_file", file_path=file_path))
                    if self._is_handled_archive(file_path):
                        self.current_files.append(file_path)
                    else:
                        self.current_files.extend(self._filter_opened_list([file_path], file_path))
                else:
                    logger.warning(get_log_text("file_handler_file_not_found", file=file))
            self._rebuild_file_index_map()
            logger.info(get_log_text("debug_total_files_found", file_count=len(self.current_files)))
            logger.info(get_log_text("debug_files_list", files_list=self.current_files))
            # スキップされたアーカイブファイルがある場合はログに記録
            if skipped_archives:
                logger.info(get_log_text("debug_skipped_archives_due_to_settings", skipped_archives=skipped_archives))
            if not self.current_files:
                logger.error(get_log_text("file_handler_no_valid_files"))
                return False
            # 新しいファイルを開く時は常に1ページ目から開始
            self.current_index = 0
            logger.info(get_log_text("debug_initial_file_index_set", current_index=self.current_index, current_file=self.current_files[self.current_index]))
            logger.info(get_log_text("debug_about_to_call_open_current_file"))
            success = self._open_current_file()
            if success:
                # 先読みを開始
                self._prefetch_around(self.current_index)
                logger.info(get_log_text("debug_file_opened_successfully", file_count=len(self.current_files), current_index=self.current_index))
            else:
                logger.error(get_log_text("debug_failed_to_open_current_file"))
            return success
        except Exception as e:
            # ファイルを開く処理に失敗したらログして偽を返す
            logger.error(get_log_text("file_handler_failed_to_open_files", error=e))
            return False

    def _scan_directory(self, directory: Path) -> List[Path]:
        """ディレクトリ内の画像ファイルとアーカイブファイルを再帰的に検索する。

        Args:
            directory: 走査するディレクトリ。

        Returns:
            自然順に並べたファイル。アーカイブは中の画像の仮想パス。
        """
        logger.info(get_log_text("debug_scanning_directory", file_path=directory))
        files = []
        skipped_archives = []

        # ディレクトリが存在するかチェック
        if not directory.exists():
            error_msg = get_log_text("file_handler_folder_access_failed", directory=directory, error="Directory does not exist")
            logger.error(error_msg)
            self._notify_error("folder_access_failed", error_msg, str(directory))
            return files

        if not directory.is_dir():
            error_msg = get_log_text("file_handler_folder_access_failed", directory=directory, error="Path is not a directory")
            logger.error(error_msg)
            self._notify_error("folder_access_failed", error_msg, str(directory))
            return files

        # 設定に応じてスキャン方式を決定
        should_keep_handles = self._should_keep_archive_handles()
        logger.info(get_log_text("debug_directory_scan_handle_management",
                                directory=directory, keep_handles=should_keep_handles))

        try:
            if should_keep_handles:
                # 従来方式：Path.rglob()を使用（ディレクトリハンドル保持）
                logger.info(get_log_text("debug_using_rglob_scan", directory=directory))
                for path in directory.rglob('*'):
                    logger.debug(get_log_text("file_handler_checking_path", path=path))
                    if path.is_file():
                        self._process_file_in_scan(path, files, skipped_archives)
            else:
                # 新方式：os.walk()を使用（ディレクトリハンドル即座解放）
                logger.info(get_log_text("debug_using_os_walk_scan", directory=directory))
                import os
                for root, dirs, file_names in os.walk(str(directory)):
                    root_path = Path(root)
                    for file_name in file_names:
                        file_path = root_path / file_name
                        # 拡張子ベースの軽量チェック（is_file()を最小限に）
                        if self._is_supported_file_extension(file_path):
                            self._process_file_in_scan(file_path, files, skipped_archives)
        except PermissionError as e:
            # 権限が無ければログして通知し、集めた分を返す
            error_msg = get_log_text("file_handler_folder_access_failed", directory=directory, error=f"Permission denied: {e}")
            logger.error(error_msg)
            self._notify_error("folder_access_failed", error_msg, str(directory))
        except FileNotFoundError as e:
            # フォルダが無ければログして通知し、集めた分を返す
            error_msg = get_log_text("file_handler_folder_access_failed", directory=directory, error=f"Folder not found: {e}")
            logger.error(error_msg)
            self._notify_error("folder_access_failed", error_msg, str(directory))
        except OSError as e:
            # OS エラーはログして通知し、集めた分を返す
            error_msg = get_log_text("file_handler_folder_access_failed", directory=directory, error=f"OS error: {e}")
            logger.error(error_msg)
            self._notify_error("folder_access_failed", error_msg, str(directory))
        except Exception as e:
            # 想定外の走査エラーはログして、集めた分を返す
            logger.error(get_log_text("file_handler_error_during_directory_scan", error=e))

        # スキップされたアーカイブファイルがある場合はログに記録
        if skipped_archives:
            logger.info(get_log_text("debug_skipped_archives_during_directory_scan", skipped_archives=skipped_archives))
        # 自然順序でソート
        files.sort(key=natural_sort_key)
        files = self._filter_opened_list(files, directory)
        logger.info(get_log_text("debug_directory_scan_completed", file_count=len(files)))
        logger.info(get_log_text("debug_found_files", files_list=files))
        return files

    def _is_supported_file_extension(self, file_path: Path) -> bool:
        """拡張子ベースでサポートファイルかチェックする（軽量版）。

        Args:
            file_path: 調べるファイル。

        Returns:
            画像、アーカイブ、プラグイン対応のいずれかなら真。スキップ対象は偽。
        """
        try:
            if self._resolve_handler(file_path).is_skipped:
                return False
            suffix = file_path.suffix.lower()
            return (suffix in self.SUPPORTED_IMAGE_EXTENSIONS or
                    ArchiveInfo.is_archive_file(str(file_path)) or
                    self._is_supported_by_plugins(file_path))
        except Exception:
            # 拡張子の判定に失敗したら非対応として偽を返す
            return False

    def _process_file_in_scan(self, path: Path, files: List[Path], skipped_archives: List[str]):
        """スキャン中のファイルを処理する。

        Args:
            path: 調べるファイル。
            files: 採用したパスを足すリスト。
            skipped_archives: 設定で飛ばしたアーカイブを足すリスト。
        """
        # ファイルハンドル管理設定に応じてファイル存在チェック
        should_keep_handles = self._should_keep_archive_handles()

        try:
            # ハンドル非保持モードでは軽量チェック
            if not should_keep_handles:
                # 拡張子のみでチェック（is_file()回避）
                if not self._is_supported_file_extension(path):
                    return
            else:
                # 従来通りの完全チェック
                if self._resolve_handler(path).is_skipped or not (
                    path.suffix.lower() in self.SUPPORTED_IMAGE_EXTENSIONS or
                    ArchiveInfo.is_archive_file(str(path)) or
                    self._is_supported_by_plugins(path)
                ):
                    logger.debug(get_log_text("file_handler_skipping_unsupported_file", path=path, suffix=path.suffix.lower()))
                    return

            logger.debug(get_log_text("file_handler_found_supported_file", path=path, suffix=path.suffix.lower()))

            # アーカイブファイルの場合は中身を展開
            if self._is_handled_archive(path):
                # アーカイブ設定をチェック
                if not self.is_archive_supported(path):
                    logger.warning(get_log_text("debug_archive_not_supported_by_settings", archive_path=path))
                    skipped_archives.append(str(path))
                    return
                logger.info(get_log_text("debug_expanding_archive", archive_path=path))
                archive_files = self._expand_archive(path, apply_filter=False)
                logger.info(get_log_text("debug_archive_contains_images", archive_path=path, image_count=len(archive_files)))
                files.extend(archive_files)
            else:
                files.append(path)
        except Exception as e:
            # 1件の処理に失敗したらデバッグログを残して、そのファイルを飛ばす
            logger.debug(get_log_text("debug_file_processing_error", path=path, error=e))

    def _decode_archive_filename(self, name: str, archive_type: str) -> str:
        """アーカイブファイル内のファイル名を適切なエンコーディングでデコードする。

        Args:
            name: アーカイブ内の名前。
            archive_type: アーカイブ種別の内部名。

        Returns:
            デコードできた名前。すべて失敗したら元の名前。
        """
        # 文字列のアーカイブタイプをenumに変換
        archive_type_enum = None
        for at in ArchiveType:
            if ArchiveInfo.get_internal_name(at) == archive_type:
                archive_type_enum = at
                break
        if archive_type_enum is None:
            # 未知のアーカイブタイプの場合はデフォルトエンコーディングを使用
            encodings_to_try = EncodingInfo.get_default_encoding_combinations()
        else:
            # アーカイブタイプに応じたエンコーディング組み合わせを取得
            encodings_to_try = EncodingInfo.get_encoding_combinations_for_archive(archive_type)
        for source_encoding, target_encoding in encodings_to_try:
            try:
                if source_encoding == target_encoding:
                    decoded_name = name
                else:
                    decoded_name = name.encode(source_encoding).decode(target_encoding)
                # デコードされた名前が有効な文字列かチェック
                if decoded_name and not decoded_name.startswith('\x00'):
                    logger.debug(get_log_text("file_handler_successfully_decoded", name=name, source_encoding=source_encoding, target_encoding=target_encoding, decoded_name=decoded_name))
                    return decoded_name
            except (UnicodeEncodeError, UnicodeDecodeError, LookupError):
                # このエンコーディングで解けなければ次の組み合わせを試す
                continue
        # すべてのエンコーディングが失敗した場合は元の名前を使用
        logger.warning(get_log_text("debug_failed_to_decode_filename", name=name, archive_type=archive_type))
        return name

    def _decode_zip_filename(self, name: str) -> str:
        """ZIPファイル内のファイル名を適切なエンコーディングでデコードする（後方互換性のため）。

        Args:
            name: ZIP 内の名前。

        Returns:
            デコードした名前。
        """
        return self._decode_archive_filename(name, ArchiveInfo.get_internal_name(ArchiveType.ZIP))

    def _archive_metadata_enabled(self) -> bool:
        """アーカイブのエントリ一覧を覚えておくかどうかを返す。

        Returns:
            設定が無ければ真。debug の cache_archive_metadata に従う。
        """
        if not self.config or not hasattr(self.config, "debug") or not isinstance(self.config.debug, dict):
            return True
        return bool(self.config.debug.get("cache_archive_metadata", True))

    def _archive_metadata_key(self, archive_path) -> str:
        """アーカイブメタデータのキーを返す。

        Args:
            archive_path: アーカイブのパス。

        Returns:
            解決したパスの文字列。
        """
        return str(Path(archive_path).resolve())

    def _archive_fingerprint(self, archive_path) -> Optional[tuple]:
        """アーカイブの更新時刻とサイズを返す。

        Args:
            archive_path: アーカイブのパス。

        Returns:
            更新時刻とサイズ。読めなければ None。
        """
        try:
            stat = Path(archive_path).stat()
        except OSError:
            # 更新時刻を読めなければ指紋は無しとして None を返す
            return None
        return (stat.st_mtime_ns, stat.st_size)

    def _store_archive_entries(
        self,
        archive_path,
        entries,
        *,
        fingerprint=None,
        epoch=None,
    ) -> None:
        """アーカイブのエントリ一覧を保存する。

        Args:
            archive_path: アーカイブのパス。
            entries: 保存するエントリ名。
            fingerprint: 保存時の指紋。無ければその場で取る。
            epoch: 保存時の世代。指定があり現在と違えば保存しない。
        """
        if not self._archive_metadata_enabled():
            return
        fingerprint = fingerprint or self._archive_fingerprint(archive_path)
        if fingerprint is None:
            return
        with self._archive_metadata_lock:
            if epoch is not None and epoch != self._archive_metadata_epoch:
                return
            self.archive_metadata_cache[self._archive_metadata_key(archive_path)] = {
                "fingerprint": fingerprint,
                "entries": list(entries),
            }

    def _cached_archive_entries(self, archive_path) -> Optional[list]:
        """指紋が一致する保存済みエントリを返す。

        Args:
            archive_path: アーカイブのパス。

        Returns:
            エントリ名のコピー。無効、不一致、未保存なら None。
        """
        if not self._archive_metadata_enabled():
            return None
        fingerprint = self._archive_fingerprint(archive_path)
        if fingerprint is None:
            return None
        with self._archive_metadata_lock:
            cached = self.archive_metadata_cache.get(self._archive_metadata_key(archive_path))
        if not cached or cached.get("fingerprint") != fingerprint:
            return None
        entries = cached.get("entries")
        if not isinstance(entries, list):
            return None
        return list(entries)

    def _archive_metadata_source_lock(self, archive_path) -> threading.RLock:
        """アーカイブごとのエントリ読込ロックを返す。

        Args:
            archive_path: アーカイブのパス。

        Returns:
            そのアーカイブ用の再入ロック。
        """
        key = self._archive_metadata_key(archive_path)
        with self._archive_metadata_lock:
            return self._archive_metadata_source_locks.setdefault(key, threading.RLock())

    def _archive_entries(self, archive_path, loader) -> list:
        """アーカイブのエントリ名を、キャッシュがあればそれから返す。

        Args:
            archive_path: アーカイブのパス。
            loader: 一覧を読み直す関数。

        Returns:
            エントリ名のリスト。
        """
        if not self._archive_metadata_enabled():
            return list(loader())
        cached = self._cached_archive_entries(archive_path)
        if cached is not None:
            return cached
        with self._archive_metadata_source_lock(archive_path):
            cached = self._cached_archive_entries(archive_path)
            if cached is not None:
                return cached
            with self._archive_metadata_lock:
                epoch = self._archive_metadata_epoch
            fingerprint = self._archive_fingerprint(archive_path)
            entries = list(loader())
            if (
                fingerprint is not None
                and fingerprint == self._archive_fingerprint(archive_path)
            ):
                self._store_archive_entries(
                    archive_path,
                    entries,
                    fingerprint=fingerprint,
                    epoch=epoch,
                )
            return entries

    def _filter_opened_list(self, files: list, root: Path) -> list:
        """開いたルートに対し、登録済みの一覧フィルタがあれば1回掛ける。

        Args:
            files: フィルタ前のパス。
            root: EzCo が開いたフォルダまたはファイル。

        Returns:
            残すパス。フィルタが無ければ files そのもの。
        """
        manager = self._get_plugin_manager()
        host = getattr(manager, "host", None)
        if host is None or not host.has_file_filters():
            return files
        from ez_co.plugins.host import FileListEntry

        root_text = Path(root).as_posix()
        entries = [self._file_list_entry(item, root_text) for item in files]
        kept = host.filter_file_list(entries)
        return [entry.source for entry in kept]

    def _file_list_entry(self, item, root_text: str):
        """パスを一覧フィルタの1件にする。

        Args:
            item: ファイルパス、または仮想パス。
            root_text: 開いたルート。区切りは /。

        Returns:
            FileListEntry。
        """
        from ez_co.plugins.host import FileListEntry

        text = str(item)
        if VirtualPathHandler.is_virtual_path(text):
            parsed = VirtualPathHandler.parse_virtual_path(text)
            if parsed is not None:
                archive_path, inner = parsed
                inner_text = str(inner).replace("\\", "/")
                return FileListEntry(
                    "archive",
                    Path(archive_path).as_posix(),
                    Path(inner_text).name,
                    inner_text,
                    root_text,
                    item,
                )
        path = Path(text)
        return FileListEntry("file", path.as_posix(), path.name, "", root_text, item)

    def _expand_archive(self, archive_path: Path, *, apply_filter: bool = True) -> List[Path]:
        """アーカイブファイル内の画像ファイルを展開する。

        Args:
            archive_path: アーカイブのパス。
            apply_filter: True なら、この書庫を開いたルートとして一覧フィルタを掛ける。

        Returns:
            画像の仮想パス。失敗時やパスワードを得られないときは空のことがある。
        """
        logger.info(get_log_text("debug_expanding_archive", archive_path=archive_path))
        files = []

        def finish(found):
            """開いた書庫をルートにして、必要なら一覧フィルタを掛ける。

            Args:
                found: 展開したパス。

            Returns:
                残すパス。
            """
            if apply_filter:
                return self._filter_opened_list(found, archive_path)
            return found

        try:
            decision = self._resolve_handler(archive_path)
            if decision.plugin and decision.is_archive:
                files = self._expand_plugin_archive(archive_path, decision.plugin)
                files.sort(key=natural_sort_key)
                logger.info(get_log_text("debug_expanded_images_from_archive", archive_path=archive_path, image_count=len(files)))
                return finish(files)
            archive_type = ArchiveInfo.get_archive_type_by_path(str(archive_path))
            if archive_type is None:
                logger.error(get_log_text("debug_unknown_archive_type", archive_path=archive_path))
                return finish(files)
            internal_name = ArchiveInfo.get_internal_name(archive_type)
            if archive_type in PASSWORD_ARCHIVE_TYPES:
                if not self._ensure_archive_unlocked(str(archive_path)):
                    logger.warning(get_log_text("debug_archive_password_cancelled", file_path=archive_path))
                    return finish(files)
            if archive_type in (ArchiveType.ZIP, ArchiveType.CBZ):
                with open_zip(archive_path) as archive:
                    apply_zip_password(archive, str(archive_path))
                    archive_names = self._archive_entries(archive_path, archive.namelist)
                    for name in archive_names:
                        # 文字エンコーディングの修正
                        decoded_name = self._decode_zip_filename(name)
                        logger.debug(get_log_text("file_handler_original_name_decoded", name=name, decoded_name=decoded_name))
                        if Path(decoded_name).suffix.lower() in self.SUPPORTED_IMAGE_EXTENSIONS:
                            # アーカイブ内の画像ファイルを仮想的なPathとして作成
                            virtual_path = Path(f"archive://{archive_path}|{decoded_name}")
                            files.append(virtual_path)
                            logger.debug(get_log_text("file_handler_found_image_in_archive", decoded_name=decoded_name))
            elif archive_type == ArchiveType.SEVEN_ZIP:
                with py7zr.SevenZipFile(archive_path, 'r', password=seven_zip_password_arg(str(archive_path))) as archive:
                    archive_names = self._archive_entries(archive_path, archive.getnames)
                    for name in archive_names:
                        # 文字エンコーディングの修正
                        decoded_name = self._decode_archive_filename(name, internal_name)
                        logger.debug(get_log_text("file_handler_original_name_decoded", name=name, decoded_name=decoded_name))
                        if Path(decoded_name).suffix.lower() in self.SUPPORTED_IMAGE_EXTENSIONS:
                            virtual_path = Path(f"archive://{archive_path}|{decoded_name}")
                            files.append(virtual_path)
                            logger.debug(get_log_text("file_handler_found_image_in_archive", decoded_name=decoded_name))
            elif archive_type in (ArchiveType.RAR, ArchiveType.CBR):
                with rarfile.RarFile(archive_path, 'r') as archive:
                    apply_rar_password(archive, str(archive_path))
                    archive_names = self._archive_entries(archive_path, archive.namelist)
                    for name in archive_names:
                        # 文字エンコーディングの修正
                        decoded_name = self._decode_archive_filename(name, internal_name)
                        # パス区切り文字を正規化（バックスラッシュをスラッシュに変換）
                        normalized_name = decoded_name.replace('\\', '/')
                        logger.debug(get_log_text("file_handler_original_name_decoded_normalized", name=name, decoded_name=decoded_name, normalized_name=normalized_name))
                        if Path(normalized_name).suffix.lower() in self.SUPPORTED_IMAGE_EXTENSIONS:
                            virtual_path = Path(f"archive://{archive_path}|{normalized_name}")
                            files.append(virtual_path)
                            logger.debug(get_log_text("file_handler_found_image_in_rar", normalized_name=normalized_name))
            elif archive_type in [ArchiveType.TAR, ArchiveType.TAR_GZ, ArchiveType.TAR_BZ2, ArchiveType.TAR_XZ]:
                with tarfile.open(archive_path) as archive:
                    archive_names = self._archive_entries(archive_path, archive.getnames)
                    for name in archive_names:
                        # 文字エンコーディングの修正
                        decoded_name = self._decode_archive_filename(name, internal_name)
                        logger.debug(get_log_text("file_handler_original_name_decoded", name=name, decoded_name=decoded_name))
                        if Path(decoded_name).suffix.lower() in self.SUPPORTED_IMAGE_EXTENSIONS:
                            virtual_path = Path(f"archive://{archive_path}|{decoded_name}")
                            files.append(virtual_path)
                            logger.debug(get_log_text("file_handler_found_image_in_tar", decoded_name=decoded_name))
            elif archive_type in [ArchiveType.GZ, ArchiveType.BZ2, ArchiveType.XZ]:
                # 単一ファイル圧縮形式の場合
                if archive_path.stem.suffix.lower() in self.SUPPORTED_IMAGE_EXTENSIONS:
                    virtual_path = Path(f"archive://{archive_path}|{archive_path.stem}")
                    files.append(virtual_path)
                    logger.debug(get_log_text("file_handler_found_compressed_image", archive_type=ArchiveInfo.get_display_name(archive_type), filename=archive_path.stem))
            elif archive_type == ArchiveType.PDF:
                for name in list_pdf_entries(str(archive_path)):
                    virtual_path = Path(f"archive://{archive_path}|{name}")
                    files.append(virtual_path)
                    logger.debug(get_log_text("file_handler_found_page_in_pdf", name=name))
        except Exception as e:
            # 展開に失敗したらログして、ここまで集めた画像を返す
            logger.error(get_log_text("debug_error_expanding_archive", archive_path=archive_path, error=e))
        # 自然順序でソート
        files.sort(key=natural_sort_key)
        logger.info(get_log_text("debug_expanded_images_from_archive", archive_path=archive_path, image_count=len(files)))
        return finish(files)

    def _open_current_file(self) -> bool:
        """現在のファイルを開く（画像の読み込みはget_current_image()で行う）。

        Returns:
            画像、仮想パス、対応アーカイブとして開けたら真。
        """
        logger.info(get_log_text("debug_open_current_file_called", current_index=self.current_index, total_files=len(self.current_files)))
        if not self.current_files:
            logger.warning(get_log_text("debug_no_files_to_open"))
            return False
        file = self.current_files[self.current_index]
        logger.info(get_log_text("file_handler_opening_file", file=file))
        logger.info(get_log_text("debug_open_current_file_target", file=file, index=self.current_index))
        logger.info(get_log_text("file_handler_current_archive_info", current_archive=self.current_archive))

        # 仮想パスの処理（画像読み込みはget_current_image()で行う）
        file_str = str(file)
        if VirtualPathHandler.is_virtual_path(file_str) or file_str.startswith("archive://") or file_str.startswith("archive:\\"):
            logger.info(get_log_text("debug_processing_virtual_archive_path", file=file))
            # 仮想パスの場合はTrueを返す（画像読み込みはget_current_image()で行う）
            return True

        # str型ならPathに変換
        file_path = Path(file) if isinstance(file, str) else file
        logger.info(get_log_text("file_handler_file_path_info", file_path=file_path, suffix=file_path.suffix))

        if self._resolve_handler(file_path).is_skipped:
            logger.warning(get_log_text("file_handler_unsupported_file_type", suffix=file_path.suffix))
            return False

        # 圧縮ファイルの処理
        if self._is_handled_archive(file_path):
            # アーカイブ設定をチェック
            if not self.is_archive_supported(file_path):
                logger.warning(get_log_text("debug_archive_not_supported_by_settings_in_open_current_file", file_path=file_path))
                return False
            logger.info(get_log_text("file_handler_opening_as_archive", file_path=file_path))
            return self._open_archive(file_path)

        # 画像ファイルの処理（仮想的なPathは除外）
        elif ((file_path.suffix.lower() in self.SUPPORTED_IMAGE_EXTENSIONS or self._is_plugin_image(file_path)) and
              not str(file_path).startswith("archive://") and
              not str(file_path).startswith("archive:\\")):
            logger.info(get_log_text("file_handler_opening_as_image", file_path=file_path))
            # 画像ファイルの場合はTrueを返す（画像読み込みはget_current_image()で行う）
            return True

        logger.warning(get_log_text("file_handler_unsupported_file_type", suffix=file_path.suffix))
        return False

    def _open_archive(self, file: Path) -> bool:
        """アーカイブファイルを開く。

        Args:
            file: 開くアーカイブ。

        Returns:
            中の画像を現在のファイル列にできたら真。失敗したら偽。
        """
        try:
            decision = self._resolve_handler(file)
            if decision.plugin and decision.is_archive:
                archive_files = self._filter_opened_list(
                    self._expand_archive(file, apply_filter=False),
                    file,
                )
                self.current_archive_path = file
                self.current_files = archive_files
                self.current_index = 0
                self._rebuild_file_index_map()
                return True

            archive_type = ArchiveInfo.get_archive_type_by_path(str(file))
            if archive_type is None:
                logger.error(get_log_text("debug_unknown_archive_type", archive_path=file))
                return False

            internal_name = ArchiveInfo.get_internal_name(archive_type)
            archive_files = []

            # 設定に応じてファイルハンドルの管理方法を決定
            should_keep_handles = self._should_keep_archive_handles()
            logger.info(get_log_text("debug_archive_handle_management",
                                   archive_path=file, keep_handles=should_keep_handles))

            if archive_type in PASSWORD_ARCHIVE_TYPES:
                if not self._ensure_archive_unlocked(str(file)):
                    return False

            if should_keep_handles:
                # 従来通りファイルハンドルを保持
                if archive_type in (ArchiveType.ZIP, ArchiveType.CBZ):
                    self.current_archive = open_zip(file)
                    apply_zip_password(self.current_archive, str(file))
                    archive_names = self._archive_entries(file, self.current_archive.namelist)
                    for name in archive_names:
                        decoded_name = self._decode_zip_filename(name)
                        if Path(decoded_name).suffix.lower() in self.SUPPORTED_IMAGE_EXTENSIONS:
                            virtual_path = f"archive://{file}|{decoded_name}"
                            archive_files.append(virtual_path)
                    logger.info(get_log_text("file_handler_opened_zip_archive", file=file, count=len(archive_files)))
                elif archive_type in [ArchiveType.TAR, ArchiveType.TAR_GZ, ArchiveType.TAR_BZ2, ArchiveType.TAR_XZ]:
                    self.current_archive = tarfile.open(file)
                    archive_names = self._archive_entries(file, self.current_archive.getnames)
                    for name in archive_names:
                        decoded_name = self._decode_archive_filename(name, internal_name)
                        if Path(decoded_name).suffix.lower() in self.SUPPORTED_IMAGE_EXTENSIONS:
                            virtual_path = f"archive://{file}|{decoded_name}"
                            archive_files.append(virtual_path)
                    logger.info(get_log_text("file_handler_opened_tar_archive", file=file, count=len(archive_files)))
                elif archive_type == ArchiveType.GZ:
                    self.current_archive = gzip.open(file)
                    if file.stem.suffix.lower() in self.SUPPORTED_IMAGE_EXTENSIONS:
                        virtual_path = f"archive://{file}|{file.stem}"
                        archive_files = [virtual_path]
                        logger.info(get_log_text("file_handler_opened_gzip_archive", file=file))
                    else:
                        archive_files = []
                elif archive_type == ArchiveType.BZ2:
                    self.current_archive = bz2.open(file)
                    if file.stem.suffix.lower() in self.SUPPORTED_IMAGE_EXTENSIONS:
                        virtual_path = f"archive://{file}|{file.stem}"
                        archive_files = [virtual_path]
                        logger.info(get_log_text("file_handler_opened_bzip2_archive", file=file))
                    else:
                        archive_files = []
                elif archive_type == ArchiveType.XZ:
                    self.current_archive = lzma.open(file)
                    if file.stem.suffix.lower() in self.SUPPORTED_IMAGE_EXTENSIONS:
                        virtual_path = f"archive://{file}|{file.stem}"
                        archive_files = [virtual_path]
                        logger.info(get_log_text("file_handler_opened_xz_archive", file=file))
                    else:
                        archive_files = []
                elif archive_type == ArchiveType.PDF:
                    archive_files = self._expand_archive(file, apply_filter=False)
                    logger.info(get_log_text("file_handler_opened_pdf_archive", file=file, count=len(archive_files)))
                else:
                    # 7zやRARは都度開閉のため、ここでは処理しない
                    archive_files = self._expand_archive(file, apply_filter=False)
            else:
                # 新しい方式：ファイルハンドルを保持せず、必要時に開く
                logger.info(get_log_text("debug_archive_no_handle_mode", archive_path=file))
                # current_archiveは使用せず、expand_archiveでリストのみ取得
                archive_files = self._expand_archive(file, apply_filter=False)

            archive_files = self._filter_opened_list(archive_files, file)
            self.current_archive_path = file
            self.current_files = archive_files
            self.current_index = 0
            self._rebuild_file_index_map()
            return True
        except Exception as e:
            # アーカイブを開けなければログして偽を返す
            logger.error(get_log_text("file_handler_failed_to_open_archive", error=e))
            return False

    def get_current_image(self) -> Optional[Image.Image]:
        """現在の画像を取得する（同期的に読み込む）。

        Returns:
            現在位置の画像。無ければ None。
        """
        return self.get_image_at(self.current_index)

    def get_image_at(self, index: int) -> Optional[Image.Image]:
        """指定インデックスの画像を取得する（同期的に読み込む）。

        Args:
            index: 0 始まりの位置。

        Returns:
            その位置の画像。範囲外か読めなければ None。
        """
        perf_enabled = self._performance_logging_enabled()
        start_time = time.perf_counter() if perf_enabled else None
        logger.debug(get_log_text("debug_get_current_image_called", current_index=index, total_files=len(self.current_files)))

        if not self.current_files:
            logger.warning(get_log_text("debug_no_files_loaded"))
            return None
        if index < 0 or index >= len(self.current_files):
            logger.warning(get_log_text("debug_no_files_loaded"))
            return None

        file = self.current_files[index]
        file_str = str(file)
        logger.debug(get_log_text("debug_get_current_image_target", file=file, index=index))

        is_virtual_path = self._is_virtual_file(file)
        if is_virtual_path:
            logger.info(get_log_text("debug_processing_virtual_archive_path_get_current", file=file))
            result = VirtualPathHandler.parse_virtual_path(file_str)
            if result:
                archive_path, filename = result
                logger.info(get_log_text("file_handler_archive_path_filename", archive_path=archive_path, filename=filename))
            else:
                logger.error(get_log_text("debug_invalid_virtual_archive_path_format", file=file))
                return None

        cache_key = self._cache_key_for_file(file)
        if not cache_key:
            logger.error(get_log_text("debug_failed_to_generate_cache_key", file=file))
            return None

        logger.info(get_log_text("file_handler_current_image_info", file=file, cache_key=cache_key))
        logger.debug(get_log_text("debug_get_current_image_checking_cache", cache_key=cache_key, cache_size=len(self.image_cache)))

        cached = self._cache_get(cache_key, mark_used=True)
        if cached is not None:
            logger.debug(get_log_text("debug_image_found_in_cache", cache_key=cache_key))
            logger.debug(get_log_text("debug_get_current_image_cache_hit", cache_key=cache_key))
            if perf_enabled:
                elapsed_ms = (time.perf_counter() - start_time) * 1000
                self._log_load_performance(
                    path="foreground",
                    cache="hit",
                    index=index,
                    total_ms=round(elapsed_ms, 3),
                )
            return cached

        session_id = self._get_current_session_id()
        claim, event, owner_token = (
            self._scheduler.claim_foreground(cache_key, session_id)
            if self._scheduler is not None
            else ("owner", threading.Event(), 0)
        )
        if claim == "owner":
            raced = self._cache_get(cache_key, mark_used=True)
            if raced is not None:
                if self._scheduler is not None:
                    self._scheduler.finish_foreground(cache_key, owner_token)
                return raced
        if claim == "wait":
            wait_started = time.perf_counter() if perf_enabled else None
            event.wait()
            waited = self._cache_get(cache_key, mark_used=True)
            if waited is not None:
                if perf_enabled:
                    self._log_load_performance(
                        path="foreground",
                        cache="waited",
                        index=index,
                        queue_wait_ms=round((time.perf_counter() - wait_started) * 1000, 3),
                        total_ms=round((time.perf_counter() - start_time) * 1000, 3),
                    )
                return waited
            if not self._is_session_active(session_id):
                return None
            claim, event, owner_token = self._scheduler.claim_foreground(cache_key, session_id)
            if claim == "wait":
                event.wait()
                return self._cache_get(cache_key, mark_used=True)

        # キャッシュにない場合は同期的に読み込む
        logger.info(get_log_text("file_handler_getting_image_directly", file=file))
        logger.debug(get_log_text("debug_get_current_image_cache_miss_loading_sync", cache_key=cache_key))

        try:
            source_started = time.perf_counter() if perf_enabled else None
            self._reset_thread_performance()
            if is_virtual_path:
                # 仮想パスから画像を読み込む（セッションチェックをスキップ）
                image = self._get_image_from_archive_sync(file_str)
            elif self._is_plugin_image(file):
                image = self._load_plugin_image(file)
            else:
                # 通常のファイルから画像を読み込む
                image = self._decode_image(Path(file))
            source_total_ms = (time.perf_counter() - source_started) * 1000 if perf_enabled else 0
            decode_ms = self._thread_decode_ms() if perf_enabled else 0
            source_ms = max(0.0, source_total_ms - decode_ms)

            if not image:
                logger.error(get_log_text("debug_failed_to_load_image", file=file))
                return None

            # 画像の最適化（大きな画像の場合）
            optimize_started = time.perf_counter() if perf_enabled else None
            image = self._optimize_image(image)
            optimize_ms = (time.perf_counter() - optimize_started) * 1000 if perf_enabled else 0

            # キャッシュに保存
            cache_started = time.perf_counter() if perf_enabled else None
            estimated_size = self._estimate_image_size(image)
            if estimated_size <= self.cache_limit:
                if not self._cache_put_if_session_active(
                    cache_key,
                    image,
                    estimated_size,
                    session_id,
                    prefetched=False,
                ):
                    image.close()
                    return None
                logger.info(get_log_text("debug_image_loaded_and_cached", cache_key=cache_key))
            else:
                logger.warning(get_log_text("file_handler_cache_too_large", size=estimated_size))
                # キャッシュに保存できない場合でも画像は返す

            if perf_enabled:
                cache_put_ms = (time.perf_counter() - cache_started) * 1000
                total_ms = (time.perf_counter() - start_time) * 1000
                self._log_load_performance(
                    path="foreground",
                    cache="miss",
                    index=index,
                    source_read_ms=round(source_ms, 3),
                    decode_ms=round(decode_ms, 3),
                    optimize_ms=round(optimize_ms, 3),
                    cache_put_ms=round(cache_put_ms, 3),
                    total_ms=round(total_ms, 3),
                )
                logger.debug(get_log_text("debug_get_current_image_completed", cache_key=cache_key, elapsed_ms=total_ms))
            return image

        except Exception as e:
            # 画像の読み込みに失敗したらログして None を返す
            logger.error(get_log_text("debug_failed_to_load_image", file=file, error=str(e)))
            return None
        finally:
            if self._scheduler is not None and claim == "owner":
                self._scheduler.finish_foreground(cache_key, owner_token)

    def _load_scheduled_task(self, task: ImageLoadTask) -> bool:
        """スケジューラのタスクを先読みとして読み込む。

        Args:
            task: 読込タスク。

        Returns:
            キャッシュできたら真。
        """
        return self._load_image(
            task.file,
            task.cache_key,
            is_current=False,
            session_id=task.session_id,
            scheduler_owned=True,
            page_index=task.page_index,
        )

    def _load_image(
        self,
        file: str,
        cache_key: str,
        is_current: bool = False,
        session_id: int = None,
        *,
        scheduler_owned: bool = False,
        page_index: int = -1,
    ) -> bool:
        """画像を非同期で読み込み、キャッシュに保存する。

        Args:
            file: 読み込むファイル。
            cache_key: キャッシュキー。
            is_current: 表示中ページとして扱うとき真。
            session_id: 読込開始時のセッション。無ければ現在のセッション。
            scheduler_owned: スケジューラが所有権を持っているとき真。
            page_index: 性能ログに出すページ位置。

        Returns:
            キャッシュできたら真。セッションが無効か失敗したら偽。
        """
        direct_claimed = False
        direct_token = 0
        perf_enabled = self._performance_logging_enabled()
        started = time.perf_counter() if perf_enabled else None
        try:
            # セッションIDが指定されていない場合は現在のセッションIDを取得
            if session_id is None:
                session_id = self._get_current_session_id()

            # セッションが無効になっていないかチェック
            if not self._is_session_active(session_id):
                logger.info(get_log_text("debug_load_image_session_cancelled", file=file, session_id=session_id))
                return False

            logger.info(get_log_text("debug_load_image_started", file=file, cache_key=cache_key, is_current=is_current, session_id=session_id))
            if is_current:
                with self._loading_lock:
                    logger.info(get_log_text("file_handler_setting_current_loading", cache_key=cache_key))
                    self._current_loading = cache_key
            elif not scheduler_owned and self._scheduler is not None:
                claim, event, direct_token = self._scheduler.claim_foreground(cache_key, session_id)
                if claim == "wait":
                    event.wait()
                    return self._cache_get(cache_key) is not None
                direct_claimed = True

            # 画像読み込み前にもう一度セッションチェック
            if not self._is_session_active(session_id):
                logger.info(get_log_text("debug_load_image_session_cancelled_before_load", file=file, session_id=session_id))
                return False

            # キュー投入後に別経路でキャッシュされた場合はZIP読み込み・デコードをスキップ
            if self._cache_get(cache_key) is not None:
                logger.info(get_log_text("file_handler_skipping_cached", file=file, session_id=session_id))
                return True

            # 仮想的なパスの処理
            source_started = time.perf_counter() if perf_enabled else None
            self._reset_thread_performance()
            if VirtualPathHandler.is_virtual_path(file):
                logger.info(get_log_text("file_handler_loading_from_archive", file=file))
                image = self._get_image_from_archive(file, session_id)
            elif self._is_plugin_image(file):
                logger.info(get_log_text("file_handler_loading_from_plugin", file=file))
                image = self._load_plugin_image(file)
            else:
                logger.info(get_log_text("file_handler_loading_from_local", file=file))
                image = self._decode_image(Path(file))
            source_total_ms = (time.perf_counter() - source_started) * 1000 if perf_enabled else 0
            decode_ms = self._thread_decode_ms() if perf_enabled else 0
            source_ms = max(0.0, source_total_ms - decode_ms)

            # 画像読み込み後にセッションチェック
            if not self._is_session_active(session_id):
                logger.info(get_log_text("debug_load_image_session_cancelled_after_load", file=file, session_id=session_id))
                if image:
                    image.close()
                return False

            if image:
                # 画像の最適化（大きな画像の場合）
                optimize_started = time.perf_counter() if perf_enabled else None
                image = self._optimize_image(image)
                optimize_ms = (time.perf_counter() - optimize_started) * 1000 if perf_enabled else 0

                # 画像のメモリ使用量を推定
                cache_started = time.perf_counter() if perf_enabled else None
                estimated_size = self._estimate_image_size(image)
                # キャッシュサイズをチェック
                if estimated_size > self.cache_limit:
                    logger.warning(get_log_text("file_handler_cache_too_large", size=estimated_size))
                    image.close()
                    return False
                if not self._cache_put_if_session_active(
                    cache_key,
                    image,
                    estimated_size,
                    session_id,
                    prefetched=not is_current,
                ):
                    image.close()
                    return False
                logger.info(get_log_text("debug_image_loaded_and_cached", cache_key=cache_key, estimated_size=estimated_size, session_id=session_id))
                if perf_enabled:
                    self._log_load_performance(
                        path="background" if not is_current else "current_worker",
                        cache="miss",
                        index=page_index,
                        source_read_ms=round(source_ms, 3),
                        decode_ms=round(decode_ms, 3),
                        optimize_ms=round(optimize_ms, 3),
                        cache_put_ms=round((time.perf_counter() - cache_started) * 1000, 3),
                        total_ms=round((time.perf_counter() - started) * 1000, 3),
                    )
                # 表示中ページだけ GUI スレッドへ通知する（先読み分で set_image しない）
                if is_current and self._on_image_loaded and self._is_session_active(session_id):
                    loaded_cb = self._on_image_loaded
                    loaded_file, loaded_image = file, image
                    def _notify(cb=loaded_cb, path=loaded_file, img=loaded_image):
                        """画像読込完了のコールバックを呼ぶ。

                        Args:
                            cb: 呼ぶ関数。
                            path: 読み込んだファイル。
                            img: 読み込んだ画像。
                        """
                        try:
                            cb(path, img)
                        except Exception as callback_error:
                            # 読込完了の通知に失敗したらログして、その呼び出しを捨てる
                            logger.error(get_log_text("debug_failed_to_call_image_loaded_callback", error=callback_error))
                    self._schedule_on_main_thread(_notify)
                return True
            else:
                logger.error(get_log_text("debug_failed_to_load_image", file=file))
                return False
        except Exception as e:
            # 画像の読み込みに失敗したらログして偽を返す
            logger.error(get_log_text("debug_failed_to_load_image_with_error", file=file, error=e))
            return False
        finally:
            with self._loading_lock:
                if is_current:
                    logger.info(get_log_text("file_handler_clearing_current_loading", cache_key=cache_key))
                    self._current_loading = None
            if direct_claimed and self._scheduler is not None:
                self._scheduler.finish_foreground(cache_key, direct_token)

    def _prefetch_around(self, index, session_id=None, direction=None):
        """現在位置の前後を先読みキューへ積む。

        Args:
            index: 中心にする位置。
            session_id: 先読みのセッション。無ければ現在のセッション。
            direction: 進行方向。-1 か 1 のときだけ記憶する。
        """
        # セッションIDが指定されていない場合は現在のセッションIDを取得
        if session_id is None:
            session_id = self._get_current_session_id()

        # セッションが無効になっていないかチェック
        if not self._is_session_active(session_id):
            logger.info(get_log_text("debug_prefetch_around_session_cancelled", index=index, session_id=session_id))
            return
        if self._scheduler is None:
            return

        # プリフェッチは常に動作させる（ファイルハンドル非保持モードでも都度開閉で対応）
        should_keep_handles = self._should_keep_archive_handles()
        logger.info(get_log_text("debug_prefetch_around_started_handle_mode",
                                index=index, keep_handles=should_keep_handles, session_id=session_id))

        logger.info(get_log_text("debug_prefetch_around_started", index=index, session_id=session_id))
        n = 3
        if self.config and hasattr(self.config, 'cache') and isinstance(self.config.cache, dict):
            n = int(self.config.cache.get("prefetch_pages", 3))
        generation = self._scheduler.advance_generation()
        if direction in (-1, 1):
            self._last_navigation_direction = direction
        preferred_direction = self._last_navigation_direction
        prefetch_indices = []
        for distance in range(1, n + 1):
            preferred = index + (distance * preferred_direction)
            opposite = index - (distance * preferred_direction)
            if 0 <= preferred < len(self.current_files):
                prefetch_indices.append((preferred, distance))
            if 0 <= opposite < len(self.current_files):
                prefetch_indices.append((opposite, n + distance))
        prefetch_indices.sort(key=lambda x: x[1])
        logger.info(get_log_text("file_handler_prefetch_indices", prefetch_indices=prefetch_indices, session_id=session_id))
        # 各ページを非同期で先読み
        for idx, priority in prefetch_indices:
            # セッションチェック（処理中にキャンセルされた場合）
            if not self._is_session_active(session_id):
                logger.info(get_log_text("debug_prefetch_around_cancelled_during_processing", index=index, session_id=session_id))
                return

            file = self.current_files[idx]
            # 仮想的なパスの処理
            if VirtualPathHandler.is_virtual_path(file):
                result = VirtualPathHandler.parse_virtual_path(file)
                if result:
                    archive_path, filename = result
                    # パスを正規化してキャッシュキーとして使用
                    normalized_archive_path = str(Path(archive_path).resolve())
                    cache_key = f"{normalized_archive_path}|{filename}"
                else:
                    logger.error(get_log_text("debug_invalid_virtual_archive_path_format", file=file))
                    continue
            else:
                # 通常ファイルも正規化
                cache_key = str(Path(file).resolve())
            if self._cache_get(cache_key) is not None:
                logger.info(get_log_text("file_handler_skipping_cached", file=file, session_id=session_id))
            elif self._scheduler.enqueue(
                file=str(file),
                cache_key=cache_key,
                page_index=idx,
                session_id=session_id,
                generation=generation,
                priority=priority,
            ):
                logger.info(get_log_text("file_handler_adding_prefetch_queue", file=file, priority=priority, session_id=session_id))

    def _estimate_image_size(self, image: Image.Image) -> int:
        """画像のメモリ使用量を推定する。

        Args:
            image: 対象の画像。

        Returns:
            推定バイト数。
        """
        # PIL.Imageのメモリ使用量を推定
        if hasattr(image, 'nbytes'):
            return image.nbytes
        mode_to_bpp = {"1": 1, "L": 8, "P": 8, "RGB": 24, "RGBA": 32, "CMYK": 32}
        bpp = mode_to_bpp.get(image.mode, 24)
        return image.width * image.height * bpp // 8

    def _optimize_image(self, image: Image.Image) -> Image.Image:
        """大きな画像を最適化（リサイズ）してメモリ使用量を削減する。

        Args:
            image: 対象の画像。

        Returns:
            そのまま、または縮小した画像。縮小したときは元の画像を閉じる。
        """
        if not self.config:
            return image

        # 最適化が無効な場合はそのまま返す
        if not self.config.cache.get("optimize_large_images", True):
            return image

        # 閾値を取得
        optimize_threshold_str = self.config.cache.get("optimize_threshold", "50MB")
        try:
            optimize_threshold = humanfriendly.parse_size(optimize_threshold_str)
        except Exception:
            # パースに失敗した場合はデフォルト値（50MB）
            optimize_threshold = 50 * 1024 * 1024

        # 現在の画像サイズを推定
        current_size = self._estimate_image_size(image)

        # 閾値を超えていない場合はそのまま返す
        if current_size <= optimize_threshold:
            return image

        # 最大解像度を取得
        max_resolution = self.config.cache.get("optimize_max_resolution", 4000)

        # 現在の解像度を取得
        width, height = image.size

        # 最大解像度を超えている場合のみリサイズ
        if width <= max_resolution and height <= max_resolution:
            return image

        # 閾値の2倍以下の場合は最適化をスキップ（表示速度を優先）
        # 大きな画像のみ最適化することで、通常の画像の読み込み速度を向上
        if current_size <= optimize_threshold * 2:
            logger.info(get_log_text("debug_optimization_skipped_for_speed",
                                    current_size=current_size, threshold=optimize_threshold))
            return image

        # アスペクト比を保持してリサイズ
        if width > height:
            new_width = max_resolution
            new_height = int(height * (max_resolution / width))
        else:
            new_height = max_resolution
            new_width = int(width * (max_resolution / height))

        logger.info(get_log_text("debug_optimizing_image",
                                original_size=f"{width}x{height}",
                                new_size=f"{new_width}x{new_height}",
                                original_memory=current_size,
                                threshold=optimize_threshold))

        # リサイズ実行（BICUBICを使用：LANCZOSより高速で品質も良好）
        optimized_image = image.resize((new_width, new_height), Image.Resampling.BICUBIC)

        # 元の画像を閉じる
        image.close()

        # 最適化後のサイズをログ出力
        optimized_size = self._estimate_image_size(optimized_image)
        logger.info(get_log_text("debug_image_optimized",
                                original_memory=current_size,
                                optimized_memory=optimized_size,
                                reduction_percent=((current_size - optimized_size) / current_size * 100) if current_size > 0 else 0))

        return optimized_image

    def _evict_cache(self):
        """ロックして、上限を超えたキャッシュを捨てる。"""
        with self._cache_lock:
            self._evict_cache_unlocked()

    def _evict_cache_unlocked(self):
        """ロックを取らず、上限を超えたキャッシュを現在ページから遠い順に捨てる。"""
        # キャッシュサイズが上限を超えたら現在ページからの距離を考慮して削除
        initial_cache_size = self.cache_size
        evicted_count = 0
        pinned = self._pinned_cache_keys()

        while self.cache_size > self.cache_limit and self.image_cache:
            # 現在ページからの距離を考慮して最も遠いエントリを見つける
            farthest_key = self._find_farthest_cache_key(exclude=pinned)
            if farthest_key is None:
                break

            farthest_image = self.image_cache.pop(farthest_key)
            usage = self._cache_usage.pop(farthest_key, None)
            if usage and usage.get("prefetched") and not usage.get("used"):
                self._prefetched_evicted_before_use += 1
            # 画像のメモリ使用量を推定して減算。表示中の参照は閉じない
            estimated_size = self._estimate_image_size(farthest_image)
            self.cache_size -= estimated_size
            evicted_count += 1
            logger.info(get_log_text("debug_cache_evicted_by_distance",
                                   cache_key=farthest_key,
                                   estimated_size=estimated_size,
                                   remaining_cache_size=self.cache_size))

        if evicted_count > 0:
            logger.warning(get_log_text("debug_cache_eviction_summary",
                                      evicted_count=evicted_count,
                                      initial_size=initial_cache_size,
                                      final_size=self.cache_size,
                                      cache_limit=self.cache_limit))

    def _find_farthest_cache_key(self, exclude=None) -> Optional[str]:
        """現在ページから最も遠いキャッシュキーを見つける。

        Args:
            exclude: 対象から外すキー。無ければ外さない。

        Returns:
            最も遠いキー。キャッシュが空なら None。
        """
        files, current_index = self._navigation_snapshot()
        if not files or current_index < 0:
            return None

        skip = exclude or set()
        max_distance = -1
        farthest_key = None

        for cache_key in list(self.image_cache.keys()):
            if cache_key in skip:
                continue
            distance = self._calculate_page_distance(
                cache_key,
                files=files,
                current_index=current_index,
            )
            if distance > max_distance:
                max_distance = distance
                farthest_key = cache_key
                logger.debug(get_log_text("debug_cache_distance_calculation",
                                        cache_key=cache_key,
                                        distance=distance,
                                        current_index=current_index))

        if farthest_key:
            logger.info(get_log_text("debug_cache_farthest_found",
                                   cache_key=farthest_key,
                                   distance=max_distance,
                                   current_index=current_index))

        return farthest_key

    def _calculate_page_distance(
        self,
        cache_key: str,
        *,
        files=None,
        current_index=None,
    ) -> int:
        """キャッシュキーから現在ページまでの距離を計算する。

        Args:
            cache_key: 距離を測るキー。
            files: 距離の基準にするファイル列。無ければその場で取る。
            current_index: 基準の現在位置。files と組で渡す。

        Returns:
            ページ差。見つからないか失敗したときは 999999。
        """
        try:
            if files is None or current_index is None:
                files, current_index = self._navigation_snapshot()
            # 確定済みの表を使う。表に無いキーだけ先頭からの探索に落とす
            target_index = self._cache_key_to_index.get(cache_key)
            if target_index is None:
                target_index = self._find_file_index_by_cache_key(cache_key, files=files)
            if target_index is None:
                return 999999  # 見つからない場合は非常に大きな距離

            # 現在ページからの距離を計算
            distance = abs(target_index - current_index)
            return distance

        except Exception as e:
            # 距離計算に失敗したらデバッグログを残し、遠い距離を返す
            logger.debug(get_log_text("debug_cache_distance_calculation_error",
                                    cache_key=cache_key, error=e))
            return 999999  # エラーの場合は非常に大きな距離

    def _find_file_index_by_cache_key(self, cache_key: str, *, files=None) -> Optional[int]:
        """キャッシュキーに対応するファイルのインデックスを検索する。

        Args:
            cache_key: 探すキー。
            files: 探すファイル列。無ければその場で取る。

        Returns:
            見つかった位置。無ければ None。
        """
        try:
            if files is None:
                files, _current_index = self._navigation_snapshot()
            # アーカイブファイルの場合（cache_key形式: "path|filename"）
            if '|' in cache_key:
                archive_path, filename = cache_key.split('|', 1)
                archive_path = archive_path.replace('\\', '/')

                # current_filesから対応する仮想パスを探す
                for i, file_path in enumerate(files):
                    if VirtualPathHandler.is_virtual_path(str(file_path)):
                        result = VirtualPathHandler.parse_virtual_path(str(file_path))
                        if result:
                            file_archive_path, file_filename = result
                            file_archive_path = str(file_archive_path).replace('\\', '/')
                            # パスを正規化して比較
                            normalized_file_archive = str(Path(file_archive_path).resolve()).replace('\\', '/')
                            normalized_cache_archive = str(Path(archive_path).resolve()).replace('\\', '/')

                            if (normalized_file_archive == normalized_cache_archive and
                                file_filename == filename):
                                return i
            else:
                # 通常ファイルの場合
                normalized_cache_path = str(Path(cache_key).resolve())

                for i, file_path in enumerate(files):
                    if not VirtualPathHandler.is_virtual_path(str(file_path)):
                        normalized_file_path = str(Path(file_path).resolve())
                        if normalized_file_path == normalized_cache_path:
                            return i

            return None

        except Exception as e:
            # 位置の検索に失敗したらデバッグログを残して None を返す
            logger.debug(get_log_text("debug_find_file_index_error",
                                    cache_key=cache_key, error=e))
            return None

    def _get_image_from_archive_sync(self, file: str) -> Optional[Image.Image]:
        """アーカイブから画像を同期的に取得する（セッションチェックなし）。

        Args:
            file: 仮想パス。

        Returns:
            読めた画像。仮想パスでないか失敗したら None。
        """
        try:
            # 仮想的なパスの処理
            if not VirtualPathHandler.is_virtual_path(file):
                logger.error(get_log_text("debug_invalid_virtual_archive_path_format", file=file))
                return None

            result = VirtualPathHandler.parse_virtual_path(file)
            if not result:
                logger.error(get_log_text("debug_invalid_virtual_archive_path_format", file=file))
                return None

            archive_path, filename = result
            # Pathオブジェクトを文字列に変換し、スラッシュに統一
            archive_path_str = str(archive_path).replace('\\', '/')
            logger.info(get_log_text("file_handler_archive_path_filename", archive_path=archive_path, filename=filename))
            logger.debug(get_log_text("file_handler_get_image_debug", file=file, archive_path=archive_path, archive_path_str=archive_path_str))

            # アーカイブファイルの存在チェック
            if not Path(archive_path_str).exists():
                error_msg = get_log_text("debug_archive_file_not_found", archive_path=archive_path_str)
                logger.error(error_msg)
                self._notify_error("file_not_found", error_msg, archive_path_str)
                return None

            # アーカイブの種類に応じて処理
            decision = self._resolve_handler(archive_path_str)
            if decision.plugin and decision.is_archive:
                return self._read_plugin_archive_entry(archive_path_str, filename, decision.plugin)

            archive_type = ArchiveInfo.get_archive_type_by_path(archive_path_str)
            if archive_type is None:
                error_msg = get_log_text("debug_unknown_archive_type", archive_path=archive_path_str)
                logger.error(error_msg)
                self._notify_error("unknown_format", error_msg, archive_path_str)
                return None

            internal_name = ArchiveInfo.get_internal_name(archive_type)

            # 各アーカイブタイプの処理（セッションチェックをスキップ）
            try:
                if archive_type in (ArchiveType.ZIP, ArchiveType.CBZ):
                    return self._process_zip_archive_sync(archive_path_str, filename)
                elif archive_type == ArchiveType.SEVEN_ZIP:
                    return self._process_7z_archive_sync(archive_path_str, filename, internal_name)
                elif archive_type in (ArchiveType.RAR, ArchiveType.CBR):
                    return self._process_rar_archive_sync(archive_path_str, filename, internal_name)
                elif archive_type in [ArchiveType.TAR, ArchiveType.TAR_GZ, ArchiveType.TAR_BZ2, ArchiveType.TAR_XZ]:
                    return self._process_tar_archive_sync(archive_path_str, filename, internal_name)
                elif archive_type == ArchiveType.PDF:
                    return load_pdf_image(archive_path_str, filename)
                else:
                    error_msg = get_log_text("file_handler_unsupported_archive_format", archive_type=archive_type)
                    logger.error(error_msg)
                    self._notify_error("unsupported_format", error_msg, archive_path_str)
                    return None
            except FileNotFoundError:
                # アーカイブが無ければログして通知し、None を返す
                error_msg = get_log_text("debug_archive_file_moved_or_deleted", archive_path=archive_path_str)
                logger.error(error_msg)
                self._notify_error("file_moved", error_msg, archive_path_str)
                return None
            except PermissionError:
                # 権限が無ければログして通知し、None を返す
                error_msg = get_log_text("debug_archive_permission_denied", archive_path=archive_path_str)
                logger.error(error_msg)
                self._notify_error("permission_denied", error_msg, archive_path_str)
                return None
            except Exception as archive_error:
                # アーカイブ処理に失敗したらログして通知し、None を返す
                error_msg = get_log_text("debug_archive_processing_failed", error=archive_error, archive_path=archive_path_str)
                logger.error(error_msg)
                self._notify_error("processing_failed", error_msg, archive_path_str)
                return None
        except Exception as e:
            # 想定外はログして通知し、None を返す
            error_msg = get_log_text("debug_failed_to_get_image_from_archive", error=e)
            logger.error(error_msg)
            self._notify_error("unknown_error", error_msg, "")
            return None

    def _get_image_from_archive(self, file: str, session_id: int = None) -> Optional[Image.Image]:
        """アーカイブから画像を取得する（非同期用、セッションチェックあり）。

        Args:
            file: 仮想パス、または開いているアーカイブ内の名前。
            session_id: 読込開始時のセッション。無ければ現在のセッション。

        Returns:
            読めた画像。セッションが無効か失敗したら None。
        """
        try:
            # セッションIDが指定されていない場合は現在のセッションIDを取得
            if session_id is None:
                session_id = self._get_current_session_id()

            # セッションが無効になっていないかチェック
            if not self._is_session_active(session_id):
                logger.info(get_log_text("debug_get_image_from_archive_session_cancelled", file=file, session_id=session_id))
                return None

            # 仮想的なパスの処理
            if VirtualPathHandler.is_virtual_path(file):
                result = VirtualPathHandler.parse_virtual_path(file)
                if result:
                    archive_path, filename = result
                    # Pathオブジェクトを文字列に変換し、スラッシュに統一
                    archive_path_str = str(archive_path).replace('\\', '/')
                    logger.info(get_log_text("file_handler_archive_path_filename", archive_path=archive_path, filename=filename))
                    logger.debug(get_log_text("file_handler_get_image_debug", file=file, archive_path=archive_path, archive_path_str=archive_path_str))

                    # セッションチェック
                    if not self._is_session_active(session_id):
                        logger.info(get_log_text("debug_get_image_from_archive_session_cancelled_before_check", file=file, session_id=session_id))
                        return None

                    # アーカイブファイルの存在チェック
                    if not Path(archive_path_str).exists():
                        error_msg = get_log_text("debug_archive_file_not_found", archive_path=archive_path_str)
                        logger.error(error_msg)
                        self._notify_error("file_not_found", error_msg, archive_path_str)
                        return None

                    # アーカイブの種類に応じて処理
                    decision = self._resolve_handler(archive_path_str)
                    if decision.plugin and decision.is_archive:
                        return self._read_plugin_archive_entry(archive_path_str, filename, decision.plugin)

                    archive_type = ArchiveInfo.get_archive_type_by_path(archive_path_str)
                    if archive_type is None:
                        error_msg = get_log_text("debug_unknown_archive_type", archive_path=archive_path_str)
                        logger.error(error_msg)
                        self._notify_error("unknown_format", error_msg, archive_path_str)
                        return None

                    internal_name = ArchiveInfo.get_internal_name(archive_type)

                    # 各アーカイブタイプの処理（セッションIDを渡す）
                    try:
                        if archive_type in (ArchiveType.ZIP, ArchiveType.CBZ):
                            return self._process_zip_archive(archive_path_str, filename, session_id)
                        elif archive_type == ArchiveType.SEVEN_ZIP:
                            return self._process_7z_archive(archive_path_str, filename, internal_name, session_id)
                        elif archive_type in (ArchiveType.RAR, ArchiveType.CBR):
                            return self._process_rar_archive(archive_path_str, filename, internal_name, session_id)
                        elif archive_type in [ArchiveType.TAR, ArchiveType.TAR_GZ, ArchiveType.TAR_BZ2, ArchiveType.TAR_XZ]:
                            return self._process_tar_archive(archive_path_str, filename, internal_name, session_id)
                        elif archive_type == ArchiveType.PDF:
                            return load_pdf_image(archive_path_str, filename)
                        else:
                            error_msg = get_log_text("file_handler_unsupported_archive_format", archive_type=archive_type)
                            logger.error(error_msg)
                            self._notify_error("unsupported_format", error_msg, archive_path_str)
                            return None
                    except FileNotFoundError:
                        # アーカイブが無ければログして通知し、None を返す
                        error_msg = get_log_text("debug_archive_file_moved_or_deleted", archive_path=archive_path_str)
                        logger.error(error_msg)
                        self._notify_error("file_moved", error_msg, archive_path_str)
                        return None
                    except PermissionError:
                        # 権限が無ければログして通知し、None を返す
                        error_msg = get_log_text("debug_archive_permission_denied", archive_path=archive_path_str)
                        logger.error(error_msg)
                        self._notify_error("permission_denied", error_msg, archive_path_str)
                        return None
                    except Exception as archive_error:
                        # アーカイブ処理に失敗したらログして通知し、None を返す
                        error_msg = get_log_text("debug_archive_processing_failed", error=archive_error, archive_path=archive_path_str)
                        logger.error(error_msg)
                        self._notify_error("processing_failed", error_msg, archive_path_str)
                        return None
                else:
                    error_msg = get_log_text("debug_invalid_virtual_archive_path_format", file=file)
                    logger.error(error_msg)
                    self._notify_error("invalid_path", error_msg, "")
                    return None
            else:
                # 従来のアーカイブ処理（ファイルハンドル保持時のみ）
                if not self._should_keep_archive_handles():
                    logger.warning(get_log_text("debug_legacy_archive_mode_disabled"))
                    return None

                if not self.current_archive:
                    logger.error(get_log_text("file_handler_no_archive_currently_open"))
                    return None
                with self.current_archive.open(file) as image_file:
                    return self._decode_image(image_file)
        except Exception as e:
            # 想定外はログして通知し、None を返す
            error_msg = get_log_text("debug_failed_to_get_image_from_archive", error=e)
            logger.error(error_msg)
            self._notify_error("unknown_error", error_msg, "")
            return None

    def next_file(self, step: int = 1) -> bool:
        """次のファイルに移動する。

        Args:
            step: 進める件数。

        Returns:
            移動できたら真。端を超えるかアクセスできなければ偽。
        """
        logger.info(get_log_text("debug_next_file_called", current_index=self.current_index, total_files=len(self.current_files)))
        target_index = self.current_index + step
        if target_index < len(self.current_files):
            logger.info(get_log_text("debug_next_file_target_index", target_index=target_index, target_file=self.current_files[target_index] if target_index < len(self.current_files) else "N/A"))
            # ファイルアクセス可能性をチェック
            accessible = self._check_file_accessibility(target_index)
            logger.info(get_log_text("debug_next_file_accessibility_check", target_index=target_index, accessible=accessible))
            if not accessible:
                logger.warning(get_log_text("debug_next_file_not_accessible", target_index=target_index))
                return False
            logger.info(get_log_text("debug_next_file_updating_index", old_index=self.current_index, new_index=target_index))
            logger.info(get_log_text("debug_next_file_calling_open_current_file", target_index=target_index))
            result = self._move_to_index(target_index)
            logger.info(get_log_text("debug_next_file_open_result", result=result, target_index=target_index))
            return result
        logger.info(get_log_text("debug_next_file_at_end", current_index=self.current_index, total_files=len(self.current_files)))
        return False

    def prev_file(self, step: int = 1) -> bool:
        """前のファイルに移動する。

        Args:
            step: 戻す件数。

        Returns:
            移動できたら真。先頭にいるかアクセスできなければ偽。
        """
        if self.current_index > 0:
            target_index = max(0, self.current_index - step)
            # ファイルアクセス可能性をチェック
            accessible = self._check_file_accessibility(target_index)
            logger.info(get_log_text("debug_prev_file_accessibility_check", target_index=target_index, accessible=accessible))
            if not accessible:
                return False
            return self._move_to_index(target_index)
        return False

    def get_current_archive_path(self) -> Optional[Path]:
        """現在開いているアーカイブファイルのパスを取得する。

        Returns:
            現在のアーカイブパス。開いていなければ None。
        """
        return self.current_archive_path

    def _is_likely_directory(self, path: Path) -> bool:
        """ディレクトリかどうかを軽量チェックする（is_dir()回避）。

        Args:
            path: 調べるパス。

        Returns:
            拡張子が空なら真。判定できなければ偽。
        """
        try:
            # 拡張子がない場合はディレクトリの可能性が高い
            return path.suffix == ""
        except Exception:
            # 判定できなければディレクトリではないとして偽を返す
            return False

    def get_comic_files_in_directory(self, directory: Path) -> List[Path]:
        """指定されたディレクトリ内のコミックファイル（ファイルとフォルダ）を自然順序でソートして取得する。

        Args:
            directory: 調べるディレクトリ。

        Returns:
            自然順のコミックファイルとフォルダ。
        """
        comic_files = []

        # 設定に応じてディレクトリアクセス方式を決定
        should_keep_handles = self._should_keep_archive_handles()
        logger.debug(get_log_text("debug_comic_scan_handle_management",
                                 directory=directory, keep_handles=should_keep_handles))

        try:
            if should_keep_handles:
                # 従来方式：Path.glob()を使用（ディレクトリハンドル保持）
                for file_path in directory.glob('*'):
                    if file_path.is_file():
                        # 画像ファイルまたはアーカイブファイル（コミック）をフィルタリング
                        if (file_path.suffix.lower() in self.SUPPORTED_IMAGE_EXTENSIONS or
                            ArchiveInfo.is_archive_file(str(file_path))):
                            # アーカイブファイルの場合、サポートされているかチェック
                            if ArchiveInfo.is_archive_file(str(file_path)):
                                if self.is_archive_supported(file_path):
                                    comic_files.append(file_path)
                            else:
                                comic_files.append(file_path)
                    elif file_path.is_dir():
                        # フォルダは無条件でコミック単位として扱う
                        comic_files.append(file_path)
            else:
                # 新方式：os.listdir()を使用（ディレクトリハンドル即座解放）
                import os
                try:
                    for name in os.listdir(str(directory)):
                        file_path = directory / name
                        # 軽量チェック
                        if (file_path.suffix.lower() in self.SUPPORTED_IMAGE_EXTENSIONS or
                            ArchiveInfo.is_archive_file(str(file_path))):
                            # アーカイブファイルの場合、サポートされているかチェック
                            if ArchiveInfo.is_archive_file(str(file_path)):
                                if self.is_archive_supported(file_path):
                                    comic_files.append(file_path)
                            else:
                                comic_files.append(file_path)
                        elif self._is_likely_directory(file_path):
                            # フォルダは無条件でコミック単位として扱う
                            comic_files.append(file_path)
                except OSError as e:
                    # 一覧の取得に失敗したら警告を残して、集めた分へ進む
                    logger.warning(get_log_text("debug_comic_scan_failed", directory=directory, error=e))
        except Exception as e:
            # 走査に失敗したらログして、集めた分を返す
            logger.error(get_log_text("file_handler_error_scanning_directory", directory=directory, error=e))

        # 自然順序でソート
        comic_files.sort(key=natural_sort_key)
        return comic_files

    def get_next_comic_file(self, current_path: Path) -> Optional[Path]:
        """現在のファイルの次のコミックファイルを取得する。

        Args:
            current_path: 現在のファイル。仮想パスならアーカイブを基準にする。

        Returns:
            次のコミック。一覧が空、1件だけ、失敗のときは None。一覧に無ければ最初のファイル。
        """
        try:
            # 現在のファイルが存在するディレクトリを取得
            if VirtualPathHandler.is_virtual_path(str(current_path)):
                current_dir = VirtualPathHandler.get_archive_parent_dir(str(current_path))
                if not current_dir:
                    return None
                # アーカイブファイルのパスを取得
                result = VirtualPathHandler.parse_virtual_path(str(current_path))
                if result:
                    archive_path, _ = result
                    current_path = archive_path
                else:
                    return None
            else:
                current_dir = current_path.parent

            # ディレクトリ内のコミックファイル一覧を取得
            comic_files = self.get_comic_files_in_directory(current_dir)

            if not comic_files:
                return None

            # 現在のファイルのインデックスを見つける
            try:
                current_index = comic_files.index(current_path)
                # 次のファイルのインデックス
                next_index = (current_index + 1) % len(comic_files)
                return comic_files[next_index] if next_index != current_index else None
            except ValueError:
                # 現在のファイルがリストにない場合、最初のファイルを返す
                return comic_files[0] if comic_files else None

        except Exception as e:
            # 次のコミック取得に失敗したらログして None を返す
            logger.error(get_log_text("file_handler_error_getting_next_comic", current_path=current_path, error=e))
            return None

    def get_prev_comic_file(self, current_path: Path) -> Optional[Path]:
        """現在のファイルの前のコミックファイルを取得する。

        Args:
            current_path: 現在のファイル。仮想パスならアーカイブを基準にする。

        Returns:
            前のコミック。一覧が空、1件だけ、失敗のときは None。一覧に無ければ最後のファイル。
        """
        try:
            # 現在のファイルが存在するディレクトリを取得
            if VirtualPathHandler.is_virtual_path(str(current_path)):
                current_dir = VirtualPathHandler.get_archive_parent_dir(str(current_path))
                if not current_dir:
                    return None
                # アーカイブファイルのパスを取得
                result = VirtualPathHandler.parse_virtual_path(str(current_path))
                if result:
                    archive_path, _ = result
                    current_path = archive_path
                else:
                    return None
            else:
                current_dir = current_path.parent

            # ディレクトリ内のコミックファイル一覧を取得
            comic_files = self.get_comic_files_in_directory(current_dir)

            if not comic_files:
                return None

            # 現在のファイルのインデックスを見つける
            try:
                current_index = comic_files.index(current_path)
                # 前のファイルのインデックス
                prev_index = (current_index - 1) % len(comic_files)
                return comic_files[prev_index] if prev_index != current_index else None
            except ValueError:
                # 現在のファイルがリストにない場合、最後のファイルを返す
                return comic_files[-1] if comic_files else None

        except Exception as e:
            # 前のコミック取得に失敗したらログして None を返す
            logger.error(get_log_text("file_handler_error_getting_prev_comic", current_path=current_path, error=e))
            return None

    def close(self):
        """リソースを解放"""
        if self._scheduler is not None:
            self.stop_all_loading()
            self._scheduler.shutdown(wait=True)
        if self.current_archive:
            try:
                self.current_archive.close()
                logger.info(get_log_text("debug_archive_handle_closed", archive_path=self.current_archive_path))
            except Exception as e:
                # 閉じるのに失敗したら警告を残し、あとの後始末へ進む
                logger.warning(get_log_text("debug_archive_handle_close_failed", error=e))
            finally:
                self.current_archive = None

        # アーカイブメタデータキャッシュをクリア
        if hasattr(self, 'archive_metadata_cache'):
            with self._archive_metadata_lock:
                self.archive_metadata_cache.clear()
                self._archive_metadata_source_locks.clear()

        # 一時ディレクトリのクリーンアップ
        if self.temp_dir and self.temp_dir.exists():
            shutil.rmtree(self.temp_dir)
            self.temp_dir = None

    def __del__(self):
        """スケジューラがあれば待たずに止める。"""
        scheduler = getattr(self, "_scheduler", None)
        if scheduler is not None:
            scheduler.shutdown(wait=False)

    def set_on_error_occurred(self, callback):
        """エラー発生時に呼ばれるコールバックを登録する。

        Args:
            callback: error_type、error_message、archive_path を受け取る関数。
        """
        self._on_error_occurred = callback

    def set_on_image_loaded(self, callback):
        """画像取得完了時に呼ばれるコールバックを登録する。

        Args:
            callback: ファイルと画像を受け取る関数。
        """
        self._on_image_loaded = callback

    def set_archive_password_provider(self, callback):
        """暗号化ファイルのパスワードをUIから取得するコールバック。

        Args:
            callback: file_path を受け取り、解除できれば真を返す関数。
        """
        self._archive_password_provider = callback

    def _ensure_archive_unlocked(self, file_path: str) -> bool:
        """暗号化アーカイブを開いてよいか確認する。

        Args:
            file_path: 対象ファイルのパス。

        Returns:
            セッションにパスワードがあるか、提供者か空パスワードで続行できるとき真。
        """
        if get_session_password(file_path) is not None:
            return True
        if self._archive_password_provider:
            return bool(self._archive_password_provider(file_path))
        from ez_co.handlers.archive_password import is_encrypted, set_session_password, try_unlock
        if not is_encrypted(file_path):
            set_session_password(file_path, "")
            return True
        if try_unlock(file_path, ""):
            set_session_password(file_path, "")
            return True
        return False

    def get_total_pages(self) -> int:
        """総ページ数を取得する。

        Returns:
            現在のファイル数。ファイルが無ければ 0。
        """
        return len(self.current_files) if self.current_files else 0

    def _move_to_index(self, index: int) -> bool:
        """index を更新して開き、現在位置を中心に先読みする。

        Args:
            index: 移動先。

        Returns:
            現在のファイルを開けたら真。成功したときだけ先読みする。
        """
        old_index = self.current_index
        self.current_index = index
        result = self._open_current_file()
        if result:
            direction = 1 if index >= old_index else -1
            self._prefetch_around(self.current_index, direction=direction)
            logger.info(get_log_text("debug_go_to_page_prefetch_started", page_index=self.current_index))
        return result

    def go_to_page(self, page_index: int) -> bool:
        """指定されたページに移動する（0ベースのインデックス）。

        Args:
            page_index: 移動先。

        Returns:
            範囲内なら移動の成否。ファイルが無いときと範囲外は偽。
        """
        if not self.current_files:
            return False
        if 0 <= page_index < len(self.current_files):
            return self._move_to_index(page_index)
        return False

    def _create_temp_dir(self):
        """一時ディレクトリを作成"""
        # ファイルハンドル非保持モードでは一時ディレクトリを作成しない
        if not self._should_keep_archive_handles():
            logger.info(get_log_text("file_handler_temp_dir_skipped_no_handle_mode"))
            self.temp_dir = None
            return

        try:
            self.temp_dir = Path(tempfile.mkdtemp(prefix="creader_"))
            logger.info(get_log_text("file_handler_temp_dir_created", temp_dir=self.temp_dir))
        except Exception as e:
            # 一時ディレクトリを作れなければログして、無しにする
            logger.error(get_log_text("file_handler_temp_dir_failed", error=e))
            self.temp_dir = None

    def _should_keep_archive_handles(self) -> bool:
        """アーカイブファイルハンドルを保持するかどうかを判定する。

        Returns:
            debug の keep_archive_handles。設定が無ければ偽。
        """
        if not self.config:
            return False  # 設定がない場合はデフォルトで保持しない
        return self.config.debug.get("keep_archive_handles", False)

    def _parse_cache_size(self) -> int:
        """設定からキャッシュサイズを解析してバイト数で返す。

        Returns:
            バイト数。設定が無いときと解析失敗時は 256MB。
        """
        try:
            if not self.config or not hasattr(self.config, 'cache'):
                # 設定がない場合はデフォルト値（256MB）
                default_size = "256MB"
                logger.info(get_log_text("debug_cache_size_no_config", default_size=default_size))
                return humanfriendly.parse_size(default_size)

            cache_config = self.config.cache
            memory_limit = cache_config.get("memory_limit", "256MB")

            # 文字列形式をhumanfriendlyでパース
            if isinstance(memory_limit, str):
                cache_bytes = humanfriendly.parse_size(memory_limit)
                logger.info(get_log_text("debug_cache_size_parsed", memory_limit=memory_limit, cache_bytes=cache_bytes))
                return cache_bytes
            else:
                # 従来の数値形式（MB）の場合
                cache_mb = int(memory_limit)
                cache_bytes = cache_mb * 1024 * 1024
                logger.info(get_log_text("debug_cache_size_legacy", cache_mb=cache_mb, cache_bytes=cache_bytes))
                return cache_bytes

        except Exception as e:
            # パースに失敗した場合はデフォルト値（256MB）
            default_bytes = 256 * 1024 * 1024
            logger.error(get_log_text("debug_cache_size_parse_error", error=e, default_bytes=default_bytes))
            return default_bytes

    def _check_file_accessibility(self, target_index: int) -> bool:
        """指定されたインデックスのファイルがアクセス可能かチェックする。

        Args:
            target_index: 調べる位置。

        Returns:
            キャッシュにあるか、実体にアクセスできるなら真。
        """
        if target_index < 0 or target_index >= len(self.current_files):
            logger.warning(get_log_text("debug_check_file_accessibility", index=target_index, file="OUT_OF_RANGE"))
            return False

        file = self.current_files[target_index]
        logger.info(get_log_text("debug_check_file_accessibility", index=target_index, file=file))

        logger.debug(get_log_text("debug_current_files_list", current_files=self.current_files))
        with self._cache_lock:
            cache_keys = list(self.image_cache.keys())
        logger.debug(get_log_text("debug_cache_keys_list", cache_keys=cache_keys))

        # キャッシュにある場合はアクセス可能とみなす
        if VirtualPathHandler.is_virtual_path(file):
            result = VirtualPathHandler.parse_virtual_path(file)
            if result:
                archive_path, filename = result
                # パスを正規化してキャッシュキーとして使用
                normalized_archive_path = str(Path(archive_path).resolve())
                cache_key = f"{normalized_archive_path}|{filename}"
                logger.debug(get_log_text("debug_file_accessibility_cache_miss", cache_key=cache_key))

                if self._cache_get(cache_key) is not None:
                    logger.debug(get_log_text("debug_file_accessibility_cache_hit", cache_key=cache_key))
                    logger.debug(get_log_text("debug_file_accessibility_result", result=True))
                    return True

                logger.debug(get_log_text("debug_file_accessibility_cache_miss", cache_key=cache_key))
                # アーカイブファイルの存在チェック
                archive_exists = Path(archive_path).exists()
                logger.debug(get_log_text("debug_file_accessibility_file_exists", exists=archive_exists, path=archive_path))

                if not archive_exists:
                    archive_name = Path(archive_path).name
                    error_msg = get_log_text("file_handler_folder_access_failed",
                                           directory=archive_path, error="Archive file not found")
                    logger.error(error_msg)
                    self._notify_error("archive_no_longer_accessible", error_msg, str(archive_path))
                    logger.debug(get_log_text("debug_file_accessibility_result", result=False))
                    return False

                logger.debug(get_log_text("debug_file_accessibility_result", result=True))
                return True

            logger.debug(get_log_text("debug_file_accessibility_result", result=False))
            return False
        else:
            # 通常のファイル - パスを正規化
            cache_key = str(Path(file).resolve())

            if self._cache_get(cache_key) is not None:
                logger.debug(get_log_text("debug_file_accessibility_cache_hit", cache_key=cache_key))
                logger.debug(get_log_text("debug_file_accessibility_result", result=True))
                return True

            logger.debug(get_log_text("debug_file_accessibility_cache_miss", cache_key=cache_key))

            # ファイルまたはフォルダの存在チェック
            file_path = Path(file)
            file_exists = file_path.exists()
            logger.debug(get_log_text("debug_file_accessibility_file_exists", exists=file_exists, path=file_path))

            if not file_exists:
                error_msg = get_log_text("file_handler_folder_access_failed",
                                       directory=file_path, error="File or folder not found")
                logger.error(error_msg)
                self._notify_error("file_no_longer_accessible", error_msg, str(file_path))
                logger.debug(get_log_text("debug_file_accessibility_result", result=False))
                return False

            # フォルダの場合、アクセス権限をチェック
            if file_path.is_dir():
                try:
                    # フォルダ内の読み取りテスト
                    import os
                    os.listdir(str(file_path))
                except (PermissionError, OSError) as e:
                    # フォルダを読めなければログして通知し、偽を返す
                    error_msg = get_log_text("file_handler_folder_access_failed",
                                           directory=file_path, error=f"Cannot access folder: {e}")
                    logger.error(error_msg)
                    self._notify_error("folder_access_failed", error_msg, str(file_path))
                    logger.debug(get_log_text("debug_file_accessibility_result", result=False))
                    return False

            logger.debug(get_log_text("debug_file_accessibility_result", result=True))
            return True

    def _notify_error(self, error_type: str, error_message: str, archive_path: str):
        """エラーをメインスレッドに通知する。

        Args:
            error_type: エラー種別。
            error_message: エラーメッセージ。
            archive_path: 対象のパス。
        """
        if not self._on_error_occurred:
            return
        callback = self._on_error_occurred
        def _notify(cb=callback, et=error_type, em=error_message, ap=archive_path):
            """登録されたエラーコールバックを呼ぶ。

            Args:
                cb: 呼ぶ関数。
                et: エラー種別。
                em: エラーメッセージ。
                ap: 対象パス。
            """
            try:
                cb(et, em, ap)
            except Exception as e:
                # エラー通知に失敗したらログして、その呼び出しを捨てる
                logger.error(get_log_text("debug_failed_to_call_error_callback", error=e))
        self._schedule_on_main_thread(_notify)

    def _process_zip_archive_sync(self, archive_path_str: str, filename: str) -> Optional[Image.Image]:
        """ZIPアーカイブの処理（同期的、セッションチェックなし）。

        Args:
            archive_path_str: ZIP のパス。
            filename: 取り出すファイル名。

        Returns:
            読めた画像。見つからなければ None。
        """
        with open_zip(archive_path_str, 'r') as archive:
            apply_zip_password(archive, archive_path_str)
            archive_names = self._archive_entries(archive_path_str, archive.namelist)
            target_filename = None
            logger.debug(get_log_text("file_handler_looking_for_file", filename=filename))
            logger.debug(get_log_text("file_handler_archive_contains_files", file_count=len(archive_names)))

            # ファイル名のパス区切り文字を正規化（バックスラッシュをスラッシュに変換）
            normalized_filename = filename.replace('\\', '/')

            # ファイル名の検索ロジック（既存のロジックを使用）
            # 注意: filenameはVirtualPathHandler.parse_virtual_pathで既に正規化されている
            decoded_filename = self._decode_zip_filename(normalized_filename)
            for archive_name in archive_names:
                decoded_archive_name = self._decode_zip_filename(archive_name)
                if decoded_archive_name == decoded_filename:
                    target_filename = archive_name
                    logger.debug(get_log_text("file_handler_found_exact_match", archive_name=archive_name, decoded_name=decoded_archive_name))
                    break

            if not target_filename and filename in archive_names:
                target_filename = filename
                logger.debug(get_log_text("file_handler_found_original_match", filename=filename))

            if not target_filename:
                for archive_name in archive_names:
                    decoded_archive_name = self._decode_zip_filename(archive_name)
                    if decoded_archive_name == filename:
                        target_filename = archive_name
                        logger.debug(get_log_text("file_handler_found_decoded_match", archive_name=archive_name, decoded_name=decoded_archive_name))
                        break

            if not target_filename:
                filename_ext = Path(filename).suffix.lower()
                filename_stem = Path(filename).stem
                # ファイル名に英字が含まれている場合は数値マッチングをスキップ（完全一致が必要）
                has_letters = any(c.isalpha() for c in filename_stem)
                if not has_letters:
                    # 英字が含まれていない場合のみ数値マッチングを試行
                    for archive_name in archive_names:
                        if Path(archive_name).suffix.lower() == filename_ext:
                            try:
                                filename_num = int(''.join(filter(str.isdigit, filename_stem)))
                                archive_stem = Path(archive_name).stem
                                archive_num = int(''.join(filter(str.isdigit, archive_stem)))
                                # アーカイブファイル名にも英字が含まれていない場合のみマッチ
                                archive_has_letters = any(c.isalpha() for c in archive_stem)
                                if filename_num == archive_num and not archive_has_letters:
                                    target_filename = archive_name
                                    logger.debug(get_log_text("file_handler_found_numeric_match", archive_name=archive_name, archive_num=archive_num))
                                    break
                            except (ValueError, AttributeError):
                                # 数値として比べられなければ、その名前は飛ばして探す
                                pass

            if target_filename:
                logger.debug(get_log_text("file_handler_opening_file", file=target_filename))
                with archive.open(target_filename) as image_file:
                    return self._decode_image(image_file)
            else:
                error_msg = get_log_text("debug_file_not_found_in_archive", filename=filename)
                logger.error(error_msg)
                logger.error(get_log_text("file_handler_available_files", files=archive_names[:10]))
                self._notify_error("file_not_in_archive", error_msg, archive_path_str)
                return None

    def _process_zip_archive(self, archive_path_str: str, filename: str, session_id: int = None) -> Optional[Image.Image]:
        """ZIPアーカイブの処理（非同期用、セッションチェックあり）。

        Args:
            archive_path_str: ZIP のパス。
            filename: 取り出すファイル名。
            session_id: 読込開始時のセッション。無ければ現在のセッション。

        Returns:
            読めた画像。セッションが無効なら None。
        """
        if session_id is None:
            session_id = self._get_current_session_id()
        if not self._is_session_active(session_id):
            logger.info(get_log_text("debug_process_zip_archive_session_cancelled", archive_path=archive_path_str, session_id=session_id))
            return None
        return self._process_zip_archive_sync(archive_path_str, filename)

    def _process_7z_archive_sync(self, archive_path_str: str, filename: str, internal_name: str) -> Optional[Image.Image]:
        """7ZIPアーカイブの処理（同期的、セッションチェックなし）。

        Args:
            archive_path_str: 7z のパス。
            filename: 取り出すファイル名。
            internal_name: ファイル名デコードに使う種別の内部名。

        Returns:
            読めた画像。見つからないか失敗したら None。
        """
        with py7zr.SevenZipFile(archive_path_str, 'r', password=seven_zip_password_arg(archive_path_str)) as archive:
            try:
                archive_names = self._archive_entries(archive_path_str, archive.getnames)
                target_filename = None
                logger.debug(get_log_text("file_handler_looking_for_file", filename=filename))
                logger.debug(get_log_text("file_handler_archive_contains_files", file_count=len(archive_names)))

                decoded_filename = self._decode_archive_filename(filename, internal_name)
                for archive_name in archive_names:
                    decoded_archive_name = self._decode_archive_filename(archive_name, internal_name)
                    if decoded_archive_name == decoded_filename:
                        target_filename = archive_name
                        logger.debug(get_log_text("file_handler_found_exact_match", archive_name=archive_name, decoded_name=decoded_archive_name))
                        break

                if not target_filename and filename in archive_names:
                    target_filename = filename
                    logger.debug(get_log_text("file_handler_found_original_match", filename=filename))

                if target_filename:
                    logger.debug(get_log_text("file_handler_opening_file", file=target_filename))
                    extracted_files = archive.read([target_filename])
                    if target_filename in extracted_files:
                        extracted_file = extracted_files[target_filename].read()
                        return self._image_from_bytes(extracted_file)

                    error_msg = get_log_text("debug_file_not_found_in_7z_archive", filename=target_filename)
                    logger.error(error_msg)
                    self._notify_error("file_not_in_archive", error_msg, archive_path_str)
                    return None
                else:
                    error_msg = get_log_text("debug_file_not_found_in_7z_archive", filename=filename)
                    logger.error(error_msg)
                    logger.error(get_log_text("file_handler_available_files", files=archive_names[:10]))
                    self._notify_error("file_not_in_archive", error_msg, archive_path_str)
                    return None
            except Exception as e:
                # 7z の読み取りに失敗したらログして通知し、None を返す
                error_msg = get_log_text("debug_failed_to_read_from_7z_archive", error=e)
                logger.error(error_msg)
                self._notify_error("processing_failed", error_msg, archive_path_str)
                return None

    def _process_7z_archive(self, archive_path_str: str, filename: str, internal_name: str, session_id: int = None) -> Optional[Image.Image]:
        """7ZIPアーカイブの処理（非同期用、セッションチェックあり）。

        Args:
            archive_path_str: 7z のパス。
            filename: 取り出すファイル名。
            internal_name: ファイル名デコードに使う種別の内部名。
            session_id: 読込開始時のセッション。無ければ現在のセッション。

        Returns:
            読めた画像。セッションが無効なら None。
        """
        if session_id is None:
            session_id = self._get_current_session_id()
        if not self._is_session_active(session_id):
            logger.info(get_log_text("debug_process_7z_archive_session_cancelled", archive_path=archive_path_str, session_id=session_id))
            return None
        return self._process_7z_archive_sync(archive_path_str, filename, internal_name)

    def _process_rar_archive(self, archive_path_str: str, filename: str, internal_name: str, session_id: int = None) -> Optional[Image.Image]:
        """RARアーカイブの処理（非同期用、セッションチェックあり）。

        Args:
            archive_path_str: RAR のパス。
            filename: 取り出すファイル名。
            internal_name: ファイル名デコードに使う種別の内部名。
            session_id: 読込開始時のセッション。無ければ現在のセッション。

        Returns:
            読めた画像。セッションが無効なら None。
        """
        if session_id is None:
            session_id = self._get_current_session_id()
        if not self._is_session_active(session_id):
            logger.info(get_log_text("debug_process_rar_archive_session_cancelled", archive_path=archive_path_str, session_id=session_id))
            return None
        return self._process_rar_archive_sync(archive_path_str, filename, internal_name)

    def _process_rar_archive_sync(self, archive_path_str: str, filename: str, internal_name: str) -> Optional[Image.Image]:
        """RARアーカイブの処理（同期的、セッションチェックなし）。

        Args:
            archive_path_str: RAR のパス。
            filename: 取り出すファイル名。
            internal_name: ファイル名デコードに使う種別の内部名。

        Returns:
            読めた画像。見つからなければ None。
        """
        with rarfile.RarFile(archive_path_str, 'r') as archive:
            apply_rar_password(archive, archive_path_str)
            archive_names = self._archive_entries(archive_path_str, archive.namelist)
            target_filename = None
            logger.debug(get_log_text("file_handler_looking_for_file", filename=filename))
            logger.debug(get_log_text("file_handler_archive_contains_files", file_count=len(archive_names)))

            normalized_filename = filename.replace('\\', '/')
            decoded_filename = self._decode_archive_filename(normalized_filename, internal_name)

            for archive_name in archive_names:
                normalized_archive_name = archive_name.replace('\\', '/')
                decoded_archive_name = self._decode_archive_filename(normalized_archive_name, internal_name)
                if decoded_archive_name == decoded_filename:
                    target_filename = archive_name
                    logger.debug(get_log_text("file_handler_found_exact_match", archive_name=archive_name, decoded_name=decoded_archive_name))
                    break

            if not target_filename:
                for archive_name in archive_names:
                    normalized_archive_name = archive_name.replace('\\', '/')
                    if normalized_archive_name == normalized_filename:
                        target_filename = archive_name
                        logger.debug(get_log_text("file_handler_found_normalized_match", archive_name=archive_name))
                        break

            if not target_filename and filename in archive_names:
                target_filename = filename
                logger.debug(get_log_text("file_handler_found_original_match", filename=filename))

            if not target_filename:
                filename_only = Path(normalized_filename).name
                for archive_name in archive_names:
                    normalized_archive_name = archive_name.replace('\\', '/')
                    archive_filename_only = Path(normalized_archive_name).name
                    if archive_filename_only == filename_only:
                        target_filename = archive_name
                        logger.debug(get_log_text("file_handler_found_filename_only_match", archive_name=archive_name))
                        break

            if target_filename:
                logger.debug(get_log_text("file_handler_opening_file", file=target_filename))
                with archive.open(target_filename) as image_file:
                    return self._decode_image(image_file)
            else:
                error_msg = get_log_text("debug_file_not_found_in_rar_archive", filename=filename)
                logger.error(error_msg)
                logger.error(get_log_text("file_handler_available_files", files=archive_names[:10]))
                self._notify_error("file_not_in_archive", error_msg, archive_path_str)
                return None

    def _process_tar_archive_sync(self, archive_path_str: str, filename: str, internal_name: str) -> Optional[Image.Image]:
        """TARアーカイブの処理（同期的、セッションチェックなし）。

        Args:
            archive_path_str: TAR のパス。
            filename: 取り出すファイル名。
            internal_name: ファイル名デコードに使う種別の内部名。

        Returns:
            読めた画像。見つからなければ None。
        """
        with tarfile.open(archive_path_str, 'r') as archive:
            archive_names = self._archive_entries(archive_path_str, archive.getnames)
            target_filename = None
            logger.debug(get_log_text("file_handler_looking_for_file", filename=filename))
            logger.debug(get_log_text("file_handler_archive_contains_files", file_count=len(archive_names)))

            decoded_filename = self._decode_archive_filename(filename, internal_name)
            for archive_name in archive_names:
                decoded_archive_name = self._decode_archive_filename(archive_name, internal_name)
                if decoded_archive_name == decoded_filename:
                    target_filename = archive_name
                    logger.debug(get_log_text("file_handler_found_exact_match", archive_name=archive_name, decoded_name=decoded_archive_name))
                    break

            if not target_filename and filename in archive_names:
                target_filename = filename
                logger.debug(get_log_text("file_handler_found_original_match", filename=filename))

            if target_filename:
                logger.debug(get_log_text("file_handler_opening_file", file=target_filename))
                with archive.extractfile(target_filename) as image_file:
                    return self._decode_image(image_file)
            else:
                error_msg = get_log_text("debug_file_not_found_in_tar_archive", filename=filename)
                logger.error(error_msg)
                logger.error(get_log_text("file_handler_available_files", files=archive_names[:10]))
                self._notify_error("file_not_in_archive", error_msg, archive_path_str)
                return None

    def _process_tar_archive(self, archive_path_str: str, filename: str, internal_name: str, session_id: int = None) -> Optional[Image.Image]:
        """TARアーカイブの処理（非同期用、セッションチェックあり）。

        Args:
            archive_path_str: TAR のパス。
            filename: 取り出すファイル名。
            internal_name: ファイル名デコードに使う種別の内部名。
            session_id: 読込開始時のセッション。無ければ現在のセッション。

        Returns:
            読めた画像。セッションが無効なら None。
        """
        if session_id is None:
            session_id = self._get_current_session_id()
        if not self._is_session_active(session_id):
            logger.info(get_log_text("debug_process_tar_archive_session_cancelled", archive_path=archive_path_str, session_id=session_id))
            return None
        return self._process_tar_archive_sync(archive_path_str, filename, internal_name)
