"""除外リストの照合。ホストも ez_co も import しない。"""
import logging
import re
from fnmatch import fnmatch

logger = logging.getLogger(__name__)

# コンテナ側で選べる比較対象。
_CONTAINER_TARGETS = frozenset({"all", "name", "path"})
# 画像側で選べる比較対象。
_IMAGE_TARGETS = frozenset({"name", "parent", "relative", "path"})
# 照合方法。
_METHODS = frozenset({"exact", "partial", "wildcard", "regex"})
# 行のモード。
_MODES = frozenset({"exclude", "include"})


def _slash(value) -> str:
    """区切りを / に揃える。

    Args:
        value: パス。

    Returns:
        / 区切りの文字列。
    """
    return str(value or "").replace("\\", "/")


def _name(value) -> str:
    """パスの末尾の名前を返す。

    Args:
        value: パス。

    Returns:
        末尾。空なら空文字。
    """
    text = _slash(value).rstrip("/")
    if not text:
        return ""
    return text.rsplit("/", 1)[-1]


def _parent_name(value) -> str:
    """直近の親の名前を返す。直下なら空。

    Args:
        value: パス。

    Returns:
        親の名前。無ければ空文字。
    """
    text = _slash(value).rstrip("/")
    if "/" not in text:
        return ""
    parent = text.rsplit("/", 1)[0]
    return parent.rsplit("/", 1)[-1]


def _blank(value) -> bool:
    """空、または空白だけなら True。

    Args:
        value: パターン。

    Returns:
        使えないとき True。
    """
    return str(value or "").strip() == ""


def rule_rows(stored) -> list:
    """map からルール配列を取り出す。壊れていれば空。

    Args:
        stored: get_config の値。

    Returns:
        ルールの配列。無ければ空。
    """
    if stored is None:
        return []
    try:
        rows = stored.get("rules")
    except AttributeError:
        # dict でない保存値はルール無しとして扱う。
        return []
    if not isinstance(rows, list):
        return []
    return rows


def _image_relative(entry) -> str:
    """開いたルートからの相対パスを返す。

    Args:
        entry: kind / path / name / entry / root を持つ要素。

    Returns:
        相対パス。単一画像はファイル名。
    """
    root = _slash(entry.root).rstrip("/")
    if entry.kind == "archive":
        inner = _slash(entry.entry).lstrip("/")
        archive = _slash(entry.path).rstrip("/")
        if not root or archive == root:
            return inner or _name(archive)
        rel_archive = archive[len(root) + 1:] if archive.startswith(root + "/") else _name(archive)
        if rel_archive and inner:
            return f"{rel_archive}/{inner}"
        return inner or rel_archive
    path = _slash(entry.path)
    if not root or path == root:
        return _name(path)
    if path.startswith(root + "/"):
        return path[len(root) + 1:]
    return _name(path)


def _image_subject(entry, target: str):
    """画像側の比較文字列を返す。未知の対象なら None。

    Args:
        entry: 一覧の1件。
        target: 比較対象。

    Returns:
        比較文字列。未知なら None。
    """
    if target == "name":
        return str(entry.name or "")
    if target == "parent":
        if entry.kind == "archive":
            return _parent_name(entry.entry)
        return _parent_name(entry.path)
    if target == "relative":
        return _image_relative(entry)
    if target == "path":
        if entry.kind == "archive":
            root = _slash(entry.root).rstrip("/")
            archive = _slash(entry.path).rstrip("/")
            if not root or archive == root:
                return _slash(entry.entry).lstrip("/")
            return _image_relative(entry)
        return _slash(entry.path)
    return None


def _container_subject(entry, target: str):
    """ファイルマッチの比較文字列を返す。未知なら None。

    Args:
        entry: 一覧の1件。
        target: 比較対象。

    Returns:
        比較文字列。すべてなら空。未知なら None。
    """
    if target == "all":
        return ""
    if target == "name":
        return _name(entry.root)
    if target == "path":
        return _slash(entry.root)
    return None


def _compile_method(method: str, pattern: str):
    """照合を、文字列かコンパイル済み正規表現にする。

    Args:
        method: 照合方法。
        pattern: パターン。空白は削らない。

    Returns:
        照合に使う値。正規表現が壊れていれば None。
    """
    if method == "regex":
        try:
            return re.compile(pattern)
        except re.error:
            # 壊れた正規表現の行は使わず、呼び出し側でその行を飛ばす。
            return None
    return pattern


def _matches(method: str, prepared, subject: str) -> bool:
    """1件の照合結果を返す。

    Args:
        method: 照合方法。
        prepared: パターン、またはコンパイル済み正規表現。
        subject: 比較文字列。

    Returns:
        一致すれば True。
    """
    if method == "exact":
        return subject.casefold() == str(prepared).casefold()
    if method == "partial":
        return str(prepared).casefold() in subject.casefold()
    if method == "wildcard":
        return fnmatch(subject.casefold(), str(prepared).casefold())
    if method == "regex":
        return prepared.search(subject) is not None
    return False


def compile_rules(stored) -> list:
    """有効な行だけを、一覧1回分の照合用に整える。

    Args:
        stored: map の値。

    Returns:
        照合できる行。壊れた行は含まない。
    """
    compiled = []
    for index, row in enumerate(rule_rows(stored)):
        if not isinstance(row, dict):
            logger.warning("exclude list rule %s is not an object", index)
            continue
        mode = row.get("mode")
        container_target = row.get("container_target")
        image_target = row.get("image_target")
        image_method = row.get("image_method")
        if mode not in _MODES or container_target not in _CONTAINER_TARGETS or image_target not in _IMAGE_TARGETS:
            logger.warning("exclude list rule %s has an unknown field", index)
            continue
        if image_method not in _METHODS or _blank(row.get("image_pattern")):
            logger.warning("exclude list rule %s has an unusable image pattern", index)
            continue
        container_method = row.get("container_method")
        container_pattern = row.get("container_pattern")
        container_prepared = None
        if container_target != "all":
            if container_method not in _METHODS or _blank(container_pattern):
                logger.warning("exclude list rule %s has an unusable file pattern", index)
                continue
            container_prepared = _compile_method(container_method, str(container_pattern))
            if container_prepared is None:
                logger.warning("exclude list rule %s has an invalid file regex", index)
                continue
        image_prepared = _compile_method(image_method, str(row.get("image_pattern")))
        if image_prepared is None:
            logger.warning("exclude list rule %s has an invalid image regex", index)
            continue
        compiled.append(
            {
                "index": index,
                "mode": mode,
                "container_target": container_target,
                "container_method": container_method,
                "container_prepared": container_prepared,
                "image_target": image_target,
                "image_method": image_method,
                "image_prepared": image_prepared,
                "row": row,
            }
        )
    return compiled


def _container_matches(rule: dict, entry) -> bool:
    """開いたルートがファイルマッチに当たれば True。

    Args:
        rule: コンパイル済みの行。
        entry: 一覧の1件。

    Returns:
        当たれば True。
    """
    if rule["container_target"] == "all":
        return True
    subject = _container_subject(entry, rule["container_target"])
    if subject is None:
        return False
    return _matches(rule["container_method"], rule["container_prepared"], subject)


def _image_matches(rule: dict, entry) -> bool:
    """画像側が当たれば True。

    Args:
        rule: コンパイル済みの行。
        entry: 一覧の1件。

    Returns:
        当たれば True。
    """
    subject = _image_subject(entry, rule["image_target"])
    if subject is None:
        return False
    return _matches(rule["image_method"], rule["image_prepared"], subject)


def keep_entry(compiled: list, entry) -> bool:
    """コンパイル済みの行で、この1件を残すか決める。

    Args:
        compiled: compile_rules の結果。
        entry: 一覧の1件。

    Returns:
        残すとき True。
    """
    applicable = [rule for rule in compiled if _container_matches(rule, entry)]
    excludes = [rule for rule in applicable if rule["mode"] == "exclude"]
    includes = [rule for rule in applicable if rule["mode"] == "include"]
    excluded = any(_image_matches(rule, entry) for rule in excludes)
    included = any(_image_matches(rule, entry) for rule in includes)
    return (not excluded) and (not includes or included)



def rule_key(row: dict) -> tuple:
    """行のオンオフを見分ける内容を返す。並び順は含まない。

    Args:
        row: 保存されている1行。

    Returns:
        モードと、ファイル側・画像側の対象、方法、パターン。
    """
    return (
        str(row.get("mode") or ""),
        str(row.get("container_target") or ""),
        str(row.get("container_method") or ""),
        str(row.get("container_pattern") or ""),
        str(row.get("image_target") or ""),
        str(row.get("image_method") or ""),
        str(row.get("image_pattern") or ""),
    )


def keep_entries(stored, entries: list, disabled=None) -> list:
    """ルールを1回コンパイルし、残す要素を入力順で返す。

    Args:
        stored: map の値。
        entries: 一覧。
        disabled: 使わない行の rule_key。None なら全部使う。

    Returns:
        残す要素。使う行が無ければ entries と同じ並び。
    """
    compiled = compile_rules(stored)
    if disabled:
        compiled = [rule for rule in compiled if rule_key(rule["row"]) not in disabled]
    if not compiled:
        return list(entries)
    return [entry for entry in entries if keep_entry(compiled, entry)]


def matching_rules(stored, entry) -> list:
    """コンテナ側も画像側も当たった行を返す。

    Args:
        stored: map の値。
        entry: 今のページ。

    Returns:
        当たったコンパイル済みの行。
    """
    return [
        rule
        for rule in compile_rules(stored)
        if _container_matches(rule, entry) and _image_matches(rule, entry)
    ]



class PageEntry:
    """今のページを、一覧の1件と同じ属性で持つ。"""

    def __init__(self, kind: str, path: str, name: str, entry: str, root: str):
        """ページの比較に使う値を保持する。

        Args:
            kind: file または archive。
            path: ファイル、または書庫のパス。
            name: 末尾の名前。
            entry: 書庫内パス。通常ファイルは空。
            root: 開いた document。
        """
        self.kind = kind
        self.path = path
        self.name = name
        self.entry = entry
        self.root = root


def page_entry(document: str, page_path) -> PageEntry:
    """開いた document と今のページから、照合用の1件を作る。

    Args:
        document: 開いたファイルまたはフォルダ。
        page_path: 今のページ。archive:// なら書庫内として読む。

    Returns:
        PageEntry。ページが無ければ kind は file で path は空。
    """
    root = _slash(document)
    text = str(page_path or "")
    if text.startswith("archive://") or text.startswith("archive:\\"):
        body = text[9:]
        if body.startswith("/") and len(body) > 2 and body[2] == ":":
            body = body[1:]
        archive_path, _sep, inner = body.partition("|")
        inner_text = _slash(inner).lstrip("/")
        return PageEntry(
            "archive",
            _slash(archive_path),
            _name(inner_text),
            inner_text,
            root,
        )
    path = _slash(text)
    return PageEntry("file", path, _name(path), "", root)


def file_entry(document: str) -> PageEntry:
    """開いた document を、ファイルマッチだけの照合に使う。

    Args:
        document: 開いたファイルまたはフォルダ。

    Returns:
        root が document の PageEntry。画像の中身は空。
    """
    root = _slash(document)
    return PageEntry("file", root, _name(root), "", root)



def matching_file_rules(stored, document: str) -> list:
    """開いたファイルのファイルマッチに当たった行を返す。画像側は見ない。

    Args:
        stored: map の値。
        document: 開いたファイルまたはフォルダ。

    Returns:
        当たったコンパイル済みの行。document が空なら空。
    """
    if _blank(document):
        return []
    entry = file_entry(document)
    return [rule for rule in compile_rules(stored) if _container_matches(rule, entry)]



def root_key(value) -> str:
    """一覧のルートとタブの document を、同じ比較キーにする。

    Args:
        value: パス。

    Returns:
        / 区切りで末尾の / を除き、大文字小文字を畳んだ文字列。
    """
    return _slash(value).rstrip("/").casefold()



def rule_hits_image(rule: dict, entries: list) -> bool:
    """この行が、一覧のどれかの画像に当たれば True。

    Args:
        rule: コンパイル済みの行。
        entries: フィルタ前の一覧。

    Returns:
        当たる画像があれば True。空の一覧なら False。
    """
    return any(_container_matches(rule, entry) and _image_matches(rule, entry) for entry in entries)
