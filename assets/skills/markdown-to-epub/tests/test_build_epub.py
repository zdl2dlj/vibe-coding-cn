"""markdown-to-epub build_epub.py 的单元测试。

覆盖不依赖外部 Calibre (ebook-convert) 的纯逻辑函数：
- detect_extension：图片签名识别
- decode_reference：URL 解码
- resolve_source_file：图片引用定位与 fallback
- rewrite_markdown_and_copy_assets：Markdown 图片改写与资产复制
- inspect_epub：EPUB 内容检查
- load_fallback_map：fallback 映射加载
- parse_args：命令行参数解析
"""

import importlib.util
import json
import sys
import zipfile
from pathlib import Path

import pytest

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "build_epub.py"


def _load_module():
    name = "build_epub_under_test"
    spec = importlib.util.spec_from_file_location(name, MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    # dataclass + `from __future__ import annotations` 需要模块已注册到 sys.modules
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


build_epub = _load_module()


# --- detect_extension -------------------------------------------------------

@pytest.mark.parametrize(
    "name, data, expected",
    [
        ("logo.dat", b"\x89PNG\r\n\x1a\n" + b"rest", ".png"),
        ("logo.dat", b"\xff\xd8\xff\xe0stuff", ".jpg"),
        ("logo.dat", b"GIF87a....", ".gif"),
        ("logo.dat", b"GIF89a....", ".gif"),
        ("logo.dat", b"RIFF" + b"\x00\x00\x00\x00" + b"WEBP", ".webp"),
        ("logo.dat", b"BMxxxx", ".bmp"),
    ],
)
def test_detect_extension_by_signature(name, data, expected):
    assert build_epub.detect_extension(Path(name), data) == expected


def test_detect_extension_svg_by_name_takes_priority():
    # 即使内容不是 XML，.svg 后缀也优先返回 .svg
    assert build_epub.detect_extension(Path("icon.SVG"), b"not-really-svg") == ".svg"


def test_detect_extension_falls_back_to_valid_suffix():
    assert build_epub.detect_extension(Path("pic.jpeg"), b"unknown-bytes") == ".jpeg"


def test_detect_extension_unknown_returns_bin():
    assert build_epub.detect_extension(Path("mystery.xyz"), b"unknown-bytes") == ".bin"


# --- decode_reference -------------------------------------------------------

def test_decode_reference_unquotes_and_strips():
    assert build_epub.decode_reference("  images/my%20file.png  ") == "images/my file.png"


def test_decode_reference_plain_passthrough():
    assert build_epub.decode_reference("assets/a.png") == "assets/a.png"


# --- resolve_source_file ----------------------------------------------------

def test_resolve_source_file_relative_path(tmp_path):
    img_dir = tmp_path / "images"
    img_dir.mkdir()
    target = img_dir / "a.png"
    target.write_bytes(b"data")

    found, basename = build_epub.resolve_source_file(tmp_path, "images/a.png", {})
    assert found == target.resolve()
    assert basename == "a.png"


def test_resolve_source_file_basename_fallback(tmp_path):
    # 引用里带了子目录，但文件实际就在根目录，应通过 basename 命中
    (tmp_path / "a.png").write_bytes(b"data")
    found, basename = build_epub.resolve_source_file(tmp_path, "missing_folder/a.png", {})
    assert found == (tmp_path / "a.png").resolve()
    assert basename == "a.png"


def test_resolve_source_file_backslash_normalized(tmp_path):
    (tmp_path / "a.png").write_bytes(b"data")
    found, _ = build_epub.resolve_source_file(tmp_path, "sub\\a.png", {})
    assert found == (tmp_path / "a.png").resolve()


def test_resolve_source_file_uses_fallback_map(tmp_path):
    (tmp_path / "real.png").write_bytes(b"data")
    found, basename = build_epub.resolve_source_file(
        tmp_path, "ghost.png", {"ghost.png": "real.png"}
    )
    assert found == (tmp_path / "real.png").resolve()
    assert basename == "ghost.png"


def test_resolve_source_file_missing_returns_none(tmp_path):
    found, basename = build_epub.resolve_source_file(tmp_path, "nope.png", {})
    assert found is None
    assert basename == "nope.png"


# --- rewrite_markdown_and_copy_assets ---------------------------------------

def _png_bytes(marker: bytes = b"a") -> bytes:
    return b"\x89PNG\r\n\x1a\n" + marker


def test_rewrite_copies_asset_and_rewrites_reference(tmp_path):
    source_root = tmp_path / "src"
    source_root.mkdir()
    (source_root / "pic.png").write_bytes(_png_bytes())
    md = source_root / "book.md"
    md.write_text("# T\n\n![alt](pic.png)\n", encoding="utf-8")
    build_dir = tmp_path / "build"

    result = build_epub.rewrite_markdown_and_copy_assets(
        input_md=md,
        source_root=source_root,
        build_dir=build_dir,
        input_encoding="utf-8",
        fallback_map={},
        strict_missing=True,
    )

    assert result.total_refs == 1
    assert result.rewritten_refs == 1
    assert result.copied_assets == 1
    assert result.missing_images == []
    assert (build_dir / "assets" / "pic.png").exists()
    normalized = result.normalized_markdown.read_text(encoding="utf-8")
    assert "![alt](assets/pic.png)" in normalized


def test_rewrite_preserves_remote_references(tmp_path):
    source_root = tmp_path / "src"
    source_root.mkdir()
    md = source_root / "book.md"
    md.write_text("![x](https://example.com/x.png)\n", encoding="utf-8")
    build_dir = tmp_path / "build"

    result = build_epub.rewrite_markdown_and_copy_assets(
        input_md=md,
        source_root=source_root,
        build_dir=build_dir,
        input_encoding="utf-8",
        fallback_map={},
        strict_missing=True,
    )

    assert result.total_refs == 1
    assert result.rewritten_refs == 0
    assert result.copied_assets == 0
    normalized = result.normalized_markdown.read_text(encoding="utf-8")
    assert "https://example.com/x.png" in normalized


def test_rewrite_deduplicates_same_source(tmp_path):
    source_root = tmp_path / "src"
    source_root.mkdir()
    (source_root / "pic.png").write_bytes(_png_bytes())
    md = source_root / "book.md"
    md.write_text("![a](pic.png)\n![b](pic.png)\n", encoding="utf-8")
    build_dir = tmp_path / "build"

    result = build_epub.rewrite_markdown_and_copy_assets(
        input_md=md,
        source_root=source_root,
        build_dir=build_dir,
        input_encoding="utf-8",
        fallback_map={},
        strict_missing=True,
    )

    assert result.total_refs == 2
    assert result.rewritten_refs == 2
    assert result.copied_assets == 1


def test_rewrite_detects_extension_from_content(tmp_path):
    source_root = tmp_path / "src"
    source_root.mkdir()
    # 后缀是 .img，但内容是 PNG 签名 -> 目标资产应为 .png
    (source_root / "logo.img").write_bytes(_png_bytes())
    md = source_root / "book.md"
    md.write_text("![l](logo.img)\n", encoding="utf-8")
    build_dir = tmp_path / "build"

    result = build_epub.rewrite_markdown_and_copy_assets(
        input_md=md,
        source_root=source_root,
        build_dir=build_dir,
        input_encoding="utf-8",
        fallback_map={},
        strict_missing=True,
    )

    assert (build_dir / "assets" / "logo.png").exists()
    assert "![l](assets/logo.png)" in result.normalized_markdown.read_text(encoding="utf-8")


def test_rewrite_hashes_name_on_conflict(tmp_path):
    source_root = tmp_path / "src"
    source_root.mkdir()
    (source_root / "a.png").write_bytes(_png_bytes(b"one"))
    md = source_root / "book.md"
    md.write_text("![a](a.png)\n", encoding="utf-8")
    build_dir = tmp_path / "build"
    assets_dir = build_dir / "assets"
    assets_dir.mkdir(parents=True)
    # 预置一个同名但内容不同的资产，触发 hash 后缀
    (assets_dir / "a.png").write_bytes(_png_bytes(b"different"))

    result = build_epub.rewrite_markdown_and_copy_assets(
        input_md=md,
        source_root=source_root,
        build_dir=build_dir,
        input_encoding="utf-8",
        fallback_map={},
        strict_missing=True,
    )

    normalized = result.normalized_markdown.read_text(encoding="utf-8")
    assert result.copied_assets == 1
    # 原始 a.png 保持不变，新资产带 hash 后缀
    assert (assets_dir / "a.png").read_bytes() == _png_bytes(b"different")
    assert "assets/a-" in normalized


def test_rewrite_strict_missing_raises(tmp_path):
    source_root = tmp_path / "src"
    source_root.mkdir()
    md = source_root / "book.md"
    md.write_text("![m](missing.png)\n", encoding="utf-8")
    build_dir = tmp_path / "build"

    with pytest.raises(FileNotFoundError):
        build_epub.rewrite_markdown_and_copy_assets(
            input_md=md,
            source_root=source_root,
            build_dir=build_dir,
            input_encoding="utf-8",
            fallback_map={},
            strict_missing=True,
        )


def test_rewrite_non_strict_records_missing(tmp_path):
    source_root = tmp_path / "src"
    source_root.mkdir()
    md = source_root / "book.md"
    md.write_text("![m](missing.png)\n", encoding="utf-8")
    build_dir = tmp_path / "build"

    result = build_epub.rewrite_markdown_and_copy_assets(
        input_md=md,
        source_root=source_root,
        build_dir=build_dir,
        input_encoding="utf-8",
        fallback_map={},
        strict_missing=False,
    )

    assert result.missing_images == ["missing.png"]
    assert result.rewritten_refs == 0


# --- load_fallback_map ------------------------------------------------------

def test_load_fallback_map_none_returns_empty():
    assert build_epub.load_fallback_map(None) == {}


def test_load_fallback_map_reads_json(tmp_path):
    p = tmp_path / "map.json"
    p.write_text(json.dumps({"a.png": "b.png", "n": 1}), encoding="utf-8")
    # 非字符串值被过滤
    assert build_epub.load_fallback_map(p) == {"a.png": "b.png"}


def test_load_fallback_map_rejects_non_object(tmp_path):
    p = tmp_path / "map.json"
    p.write_text(json.dumps([1, 2, 3]), encoding="utf-8")
    with pytest.raises(ValueError):
        build_epub.load_fallback_map(p)


# --- inspect_epub -----------------------------------------------------------

def test_inspect_epub_missing_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        build_epub.inspect_epub(tmp_path / "nope.epub")


def test_inspect_epub_reads_structure(tmp_path):
    epub = tmp_path / "book.epub"
    ncx = (
        '<?xml version="1.0"?><ncx><navMap>'
        "<navPoint></navPoint><navPoint></navPoint>"
        "</navMap></ncx>"
    )
    with zipfile.ZipFile(epub, "w") as zf:
        zf.writestr("content.opf", "<package/>")
        zf.writestr("toc.ncx", ncx)
        zf.writestr("images/pic.png", b"\x89PNG\r\n\x1a\n")
        zf.writestr("text/chapter.html", "<html></html>")

    info = build_epub.inspect_epub(epub)
    assert info["has_opf"] is True
    assert info["has_ncx_or_nav"] is True
    assert info["image_files"] == 1
    assert info["ncx_nav_points"] == 2
    assert info["total_files"] == 4
    assert info["file_size"] > 0


# --- parse_args -------------------------------------------------------------

def test_parse_args_defaults(monkeypatch):
    monkeypatch.setattr("sys.argv", ["build_epub.py", "--input-md", "book.md"])
    args = build_epub.parse_args()
    assert args.input_md == Path("book.md")
    assert args.language == "zh-CN"
    assert args.strict_missing is True
    assert args.ebook_convert_bin == "ebook-convert"


def test_parse_args_no_strict_missing(monkeypatch):
    monkeypatch.setattr(
        "sys.argv",
        ["build_epub.py", "--input-md", "book.md", "--no-strict-missing"],
    )
    args = build_epub.parse_args()
    assert args.strict_missing is False
