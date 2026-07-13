"""sop-generator generate_sop.py 的单元测试。

覆盖：
- render_template：占位符替换
- load_template：模板读取
- build_arg_parser：命令行参数默认值与必填校验
"""

import importlib.util
from pathlib import Path

import pytest

MODULE_PATH = Path(__file__).resolve().parents[1] / "scripts" / "generate_sop.py"


def _load_module():
    spec = importlib.util.spec_from_file_location("generate_sop_under_test", MODULE_PATH)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


generate_sop = _load_module()


# --- render_template --------------------------------------------------------

def test_render_template_replaces_placeholders():
    template = "标题：{{title}}，版本：{{version}}"
    out = generate_sop.render_template(template, {"title": "巡检", "version": "v2.0"})
    assert out == "标题：巡检，版本：v2.0"


def test_render_template_replaces_all_occurrences():
    template = "{{k}} 和 {{k}}"
    assert generate_sop.render_template(template, {"k": "X"}) == "X 和 X"


def test_render_template_ignores_unknown_placeholders():
    template = "{{title}} - {{unknown}}"
    out = generate_sop.render_template(template, {"title": "T"})
    assert out == "T - {{unknown}}"


def test_render_template_empty_values_returns_template():
    template = "no placeholders"
    assert generate_sop.render_template(template, {}) == "no placeholders"


# --- load_template ----------------------------------------------------------

def test_load_template_reads_file(tmp_path):
    p = tmp_path / "tpl.md"
    p.write_text("你好 {{name}}", encoding="utf-8")
    assert generate_sop.load_template(p) == "你好 {{name}}"


# --- build_arg_parser -------------------------------------------------------

def test_arg_parser_requires_title():
    parser = generate_sop.build_arg_parser()
    with pytest.raises(SystemExit):
        parser.parse_args([])


def test_arg_parser_defaults():
    parser = generate_sop.build_arg_parser()
    args = parser.parse_args(["--title", "巡检 SOP"])
    assert args.title == "巡检 SOP"
    assert args.doc_id == "SOP-000"
    assert args.version == "v1.0"
    assert args.date is None
    assert args.owner == "未指定"
    assert args.reviewer == "未指定"
    assert args.approver == "未指定"
    assert args.mvp is False
    assert args.output == "-"


def test_arg_parser_mvp_flag_and_overrides():
    parser = generate_sop.build_arg_parser()
    args = parser.parse_args(
        [
            "--title", "T",
            "--doc-id", "SOP-123",
            "--version", "v3",
            "--owner", "张三",
            "--mvp",
            "--output", "out.md",
        ]
    )
    assert args.doc_id == "SOP-123"
    assert args.version == "v3"
    assert args.owner == "张三"
    assert args.mvp is True
    assert args.output == "out.md"
