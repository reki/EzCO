"""対象: plugins/exclude_list/src/match.py — 除外と読み込みの当たり方。"""
import importlib.util
from pathlib import Path
from types import SimpleNamespace


def _load():
    """照合モジュールを、プラグインのファイルから読む。

    Returns:
        match モジュール。
    """
    path = Path(__file__).resolve().parents[4] / "plugins" / "exclude_list" / "src" / "match.py"
    spec = importlib.util.spec_from_file_location("exclude_list_match", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


match = _load()


def _entry(kind="file", path="", name="", inner="", root=""):
    """一覧の1件を作る。

    Args:
        kind: file または archive。
        path: ファイル、または書庫のパス。
        name: 末尾の名前。
        inner: 書庫内パス。
        root: 開いた document。

    Returns:
        照合に渡す要素。
    """
    return SimpleNamespace(kind=kind, path=path, name=name, entry=inner, root=root)


def _rule(**kwargs):
    """足りない項目を既定で埋めた1行を返す。

    Args:
        kwargs: 上書きする項目。

    Returns:
        ルールの辞書。
    """
    row = {
        "container_target": "all",
        "container_method": "exact",
        "container_pattern": "",
        "mode": "exclude",
        "image_target": "name",
        "image_method": "exact",
        "image_pattern": "a.jpg",
    }
    row.update(kwargs)
    return row


def _stored(*rows):
    """行を map の形にする。

    Args:
        rows: ルール。

    Returns:
        rules を持つ辞書。
    """
    return {"rules": list(rows)}


def test_targets_and_methods_keep_expected_entries():
    """比較対象や照合方法を変えても、当たる画像が残る。"""
    loose = _entry(path="C:/books/a.jpg", name="a.jpg", root="C:/books/a.jpg")
    nested = _entry(
        kind="archive",
        path="C:/books/bonus/book.zip",
        name="001.jpg",
        inner="001.jpg",
        root="C:/books",
    )
    opened = _entry(
        kind="archive",
        path="C:/book.zip",
        name="001.jpg",
        inner="001.jpg",
        root="C:/book.zip",
    )
    child = _entry(
        kind="archive",
        path="C:/book.zip",
        name="001.jpg",
        inner="ch/001.jpg",
        root="C:/book.zip",
    )
    assert match.keep_entry(match.compile_rules(_stored(_rule(container_target="all", image_pattern="a.jpg"))), loose) is False
    assert match.keep_entry(match.compile_rules(_stored(_rule(container_target="name", container_pattern="books", image_pattern="001.jpg"))), nested) is False
    assert match.keep_entry(match.compile_rules(_stored(_rule(container_target="name", container_pattern="book.zip", image_pattern="001.jpg"))), nested) is True
    assert match.keep_entry(match.compile_rules(_stored(_rule(container_target="path", container_pattern="C:/books", image_pattern="001.jpg"))), nested) is False
    assert match._image_relative(nested) == "bonus/book.zip/001.jpg"
    assert match._image_subject(opened, "path") == "001.jpg"
    assert match._image_subject(opened, "relative") == "001.jpg"
    assert match._image_subject(loose, "path") == "C:/books/a.jpg"
    assert match._image_subject(loose, "relative") == "a.jpg"
    assert match._image_subject(opened, "parent") == ""
    assert match._image_subject(child, "parent") == "ch"
    assert match.keep_entry(match.compile_rules(_stored(_rule(image_target="parent", image_pattern="ch"))), child) is False
    assert match.keep_entry(match.compile_rules(_stored(_rule(image_target="parent", image_pattern="ch"))), opened) is True
    upper = _entry(path="C:/books/a.jpg", name="A.JPG", root="C:/books")
    assert match.keep_entry(match.compile_rules(_stored(_rule(image_method="exact", image_pattern="a.jpg"))), upper) is False
    assert match.keep_entry(match.compile_rules(_stored(_rule(image_method="partial", image_pattern="JPG"))), upper) is False
    assert match.keep_entry(match.compile_rules(_stored(_rule(image_target="relative", image_method="wildcard", image_pattern="bonus/*/001.jpg"))), nested) is False
    assert match.keep_entry(match.compile_rules(_stored(_rule(image_target="relative", image_method="wildcard", image_pattern="*"))), nested) is False
    assert match.keep_entry(match.compile_rules(_stored(_rule(image_method="regex", image_pattern="(?i)^a\\.jpg$"))), upper) is False
    spaced = _entry(path="C:/a", name=" a ", root="C:/books")
    assert match.keep_entry(match.compile_rules(_stored(_rule(image_pattern=" a "))), spaced) is False
    assert match.keep_entry(match.compile_rules(_stored(_rule(image_pattern="a"))), spaced) is True


def test_rules_combine_without_depending_on_order():
    """除外と読み込みの組み合わせが、行の順で結果が変わる。"""
    image = _entry(path="C:/a.jpg", name="a.jpg", root="C:/books")
    other = _entry(path="C:/c.jpg", name="c.jpg", root="C:/books")
    exclude = _rule(mode="exclude", image_pattern="a.jpg")
    include_a = _rule(mode="include", image_pattern="a.jpg")
    include_b = _rule(mode="include", image_pattern="b.jpg")
    first = match.compile_rules(_stored(exclude, include_a, include_b))
    second = match.compile_rules(_stored(include_b, include_a, exclude))
    assert match.keep_entry(first, image) is False
    assert match.keep_entry(second, image) is False
    assert match.keep_entry(match.compile_rules(_stored(include_a, include_b)), image) is True
    assert match.keep_entry(match.compile_rules(_stored(include_a, include_b)), other) is False
    alone = _entry(path="C:/z.jpg", name="z.jpg", root="C:/other")
    assert match.keep_entry(match.compile_rules(_stored(_rule(container_target="name", container_pattern="books"))), alone) is True


def test_broken_rules_are_skipped_without_dropping_everything():
    """壊れた読み込み行が不一致になり、画像が全部落ちる。"""
    image = _entry(path="C:/a.jpg", name="a.jpg", root="C:/books")
    broken_include = _rule(mode="include", image_method="regex", image_pattern="[a-")
    empty_include = _rule(mode="include", image_pattern="   ")
    unknown = _rule(mode="drop", image_pattern="a.jpg")
    stored = _stored(broken_include, empty_include, unknown)
    assert match.compile_rules(stored) == []
    assert match.keep_entries(stored, [image]) == [image]
    still = _stored(broken_include, _rule(mode="exclude", image_pattern="a.jpg"))
    assert match.keep_entries(still, [image]) == []
    blank_container = _rule(container_target="name", container_pattern="  ", image_pattern="a.jpg")
    assert match.compile_rules(_stored(blank_container)) == []
    all_row = _rule(container_target="all", container_method="regex", container_pattern="[", image_pattern="a.jpg")
    assert match.keep_entries(_stored(all_row), [image]) == []


def test_empty_rules_return_the_same_entries():
    """空のルールがコンパイルや絞り込みで一覧を別の並びに変える。"""
    image = _entry(path="C:/a.jpg", name="a.jpg", root="C:/books")
    found = match.keep_entries({"rules": []}, [image])
    assert found == [image]


def test_page_entry_and_matching_rules_use_one_page():
    """今のページ1件が、当たっていない行やフォルダ走査の結果まで返す。"""
    page = match.page_entry("C:/books", "archive://C:/book.zip|ch/001.jpg")
    assert page.kind == "archive"
    assert page.path == "C:/book.zip"
    assert page.name == "001.jpg"
    assert page.entry == "ch/001.jpg"
    assert page.root == "C:/books"
    drive = match.page_entry("C:/book.zip", "archive:\\C:\\book.zip|001.jpg")
    assert drive.path == "C:/book.zip"
    assert drive.entry == "001.jpg"
    stored = _stored(
        _rule(mode="exclude", image_target="name", image_pattern="001.jpg"),
        _rule(mode="include", image_target="name", image_pattern="other.jpg"),
        _rule(container_target="name", container_pattern="missing", image_pattern="001.jpg"),
    )
    hits = match.matching_rules(stored, page)
    assert [hit["mode"] for hit in hits] == ["exclude"]
    assert match.matching_rules({"rules": []}, page) == []


def test_matching_file_rules_ignore_the_image_pattern():
    """画像パターンが違う行が落ち、ファイル名が違う行が残る。"""
    stored = _stored(
        _rule(container_target="name", container_pattern="books", image_pattern="other.jpg"),
        _rule(container_target="name", container_pattern="book.zip", image_pattern="a.jpg"),
    )
    hits = match.matching_file_rules(stored, "C:/books")
    assert [hit["row"]["image_pattern"] for hit in hits] == ["other.jpg"]
    assert match.matching_file_rules(stored, "") == []


def test_disabled_rule_is_not_applied():
    """オフにした行がまだ画像を落とし、別の行まで外れる。"""
    drop_a = _rule(image_pattern="a.jpg")
    drop_c = _rule(image_pattern="c.jpg")
    stored = _stored(drop_a, drop_c)
    image = _entry(path="C:/books/a.jpg", name="a.jpg", root="C:/books")
    other = _entry(path="C:/books/c.jpg", name="c.jpg", root="C:/books")
    found = match.keep_entries(stored, [image, other], {match.rule_key(drop_a)})
    assert found == [image]



def test_rule_hits_image_sees_only_images_in_the_list():
    """一覧に無いパターンが当たり、ある画像の行が外れる。"""
    stored = _stored(
        _rule(image_pattern="a.jpg"),
        _rule(image_pattern="missing.jpg"),
    )
    rules = match.compile_rules(stored)
    image = _entry(path="C:/books/a.jpg", name="a.jpg", root="C:/books")
    assert match.rule_hits_image(rules[0], [image]) is True
    assert match.rule_hits_image(rules[1], [image]) is False
    assert match.rule_hits_image(rules[0], []) is False
    assert match.root_key("C:\\Books\\") == match.root_key("c:/books")
