"""配置行内映射后，通过实际导出的 OOXML 检查字符属性和链接。"""

from __future__ import annotations

import zipfile
from pathlib import Path

import pytest
from lxml import etree

from md_to_word.config import resolve_preset_path
from md_to_word.pipeline import ExportOptions, run_export_pipeline
from md_to_word.spec.parser import parse_format
from md_to_word.spec.serializer import serialize_format

NS = {
    "w": "http://schemas.openxmlformats.org/wordprocessingml/2006/main",
    "r": "http://schemas.openxmlformats.org/officeDocument/2006/relationships",
    "rel": "http://schemas.openxmlformats.org/package/2006/relationships",
}
MAPPINGS = """删除线：颜色#FF0000 高亮黄色
Bold: color#0070c0
斜体：高亮绿色 斜体
下划线：加粗 倾斜 下划线
"""


def test_inline_style_config_round_trip() -> None:
    assert parse_format("纸张：A4").inline_styles == {}
    spec = parse_format(MAPPINGS)
    assert spec.inline_styles == {
        "strike": {"color": "FF0000", "highlight": "yellow"},
        "bold": {"color": "0070C0"},
        "italic": {"highlight": "green", "italic": True},
        "underline": {"bold": True, "italic": True, "underline": True},
    }
    assert parse_format(serialize_format(spec)) == spec
    assert parse_format("Strikethrough: highlight darkBlue").inline_styles == {
        "strike": {"highlight": "darkBlue"},
    }


@pytest.mark.parametrize("line", [
    "删除线：颜色#FF00",
    "斜体：高亮紫蓝色",
    "粗体：四号",
    "Underline: color#FF0000 color#0070C0",
    "删除线：高亮黄色\nStrikethrough: color#FF0000",
])
def test_inline_style_config_reports_bad_lines(line: str) -> None:
    lineno = len(line.splitlines()) + 1
    with pytest.raises(ValueError, match=f"第 {lineno} 行"):
        parse_format(f"纸张：A4\n{line}", lang="zh")


def _run_with_text(root, text):
    run, = root.xpath("//w:r[w:t=$text]", namespaces=NS, text=text)
    return run


def _rpr(run) -> dict:
    rpr = run.xpath("w:rPr", namespaces=NS)
    assert len(rpr) <= 1
    if not rpr:
        return {}
    props = {etree.QName(prop).localname: prop.get(f"{{{NS['w']}}}val") for prop in rpr[0]}
    assert len(props) == len(rpr[0])
    return props


@pytest.mark.parametrize("mapped, linked_citations", [(False, True), (True, True), (True, False)])
def test_inline_style_export(tmp_path: Path, mapped: bool, linked_citations: bool) -> None:
    (tmp_path / "refs.bib").write_text(
        "@article{a, author={Adams, Bo}, title={An article}, journal={Journal}, year={2019}}\n",
        encoding="utf-8",
    )
    md = tmp_path / "paper.md"
    md.write_text(
        f"""---
bibliography: refs.bib
csl: nature.csl
link-citations: {str(linked_citations).lower()}
---

%% 文档标题 ~~文档标题标记~~

# ~~章节标题标记~~

未标记的段首。~~正文标记~~。~~**内层粗体** *内层斜体* 外层尾字~~。**~~内层删除线~~**。[下划线标记]{{.underline}}。

~~[外侧标记链接](https://example.test/outer)~~。[~~内侧标记链接~~](https://example.test/inner)。

~~正文引文[@a]~~。脚注见此[^note]。

%% 表格题注 表 1 ~~表格题注标记~~

| ~~表头标记~~ | 内容 |
| --- | --- |
| ~~表格单元标记~~ | 内容 |

[^note]: ~~脚注标记 *脚注斜体* `脚注代码` [脚注链接](https://example.test/note) 脚注引文[@a]~~。

%% 参考文献标题 参考文献
""",
        encoding="utf-8",
    )
    fmt = tmp_path / "format.txt"
    preset = resolve_preset_path("zh-academic")
    assert preset is not None
    fmt.write_text(preset.read_text(encoding="utf-8") + ("\n" + MAPPINGS if mapped else ""), encoding="utf-8")

    out = tmp_path / "paper.docx"
    result = run_export_pipeline(ExportOptions(input_path=md, output_path=out))
    assert result.returncode == 0, result.errors
    with zipfile.ZipFile(out) as package:
        root = etree.fromstring(package.read("word/document.xml"))
        notes = etree.fromstring(package.read("word/footnotes.xml"))
        doc_rels = etree.fromstring(package.read("word/_rels/document.xml.rels"))
        note_rels = etree.fromstring(package.read("word/_rels/footnotes.xml.rels"))

    red_mark = {"color": "FF0000", "highlight": "yellow"} if mapped else {"strike": None}
    for name in (
        "文档标题标记", "章节标题标记", "正文标记", "外层尾字", "表格题注标记",
        "表头标记", "表格单元标记",
    ):
        run = _run_with_text(root, name if name != "外层尾字" else f" {name}")
        assert _rpr(run) == red_mark

    assert _rpr(_run_with_text(root, "未标记的段首。")) == {}
    assert _rpr(_run_with_text(root, "内层粗体")) == (
        {**red_mark, "color": "0070C0"} if mapped else {**red_mark, "b": None}
    )
    assert _rpr(_run_with_text(root, "内层删除线")) == (
        red_mark if mapped else {**red_mark, "b": None}
    )
    italic = {"i": None, **({"highlight": "green"} if mapped else {})}
    assert _rpr(_run_with_text(root, "内层斜体")) == {**red_mark, **italic}
    assert _rpr(_run_with_text(notes, "脚注斜体")) == {**red_mark, **italic}
    assert _rpr(_run_with_text(root, "下划线标记")) == {
        "u": "single", **({"b": None, "i": None} if mapped else {}),
    }
    note_code = _rpr(_run_with_text(notes, "脚注代码"))
    assert note_code.pop("rStyle") == "VerbatimChar"
    assert note_code == red_mark

    for part, rels, text, url in (
        (root, doc_rels, "外侧标记链接", "outer"),
        (root, doc_rels, "内侧标记链接", "inner"),
        (notes, note_rels, "脚注链接", "note"),
    ):
        run = _run_with_text(part, text)
        props = _rpr(run)
        if part is root:
            assert props.pop("rStyle") == "Hyperlink"
        assert props == red_mark
        link, = run.xpath("parent::w:hyperlink", namespaces=NS)
        rid = link.get(f"{{{NS['r']}}}id")
        assert rels.xpath("rel:Relationship[@Id=$rid]/@Target", namespaces=NS, rid=rid) == [
            f"https://example.test/{url}",
        ]

    for part in (root, notes):
        citation, = part.xpath("//w:r[w:rPr/w:vertAlign[@w:val='superscript'] and w:t='1']", namespaces=NS)
        assert _rpr(citation) == {**red_mark, "vertAlign": "superscript"}
        anchors = citation.xpath("parent::w:hyperlink/@w:anchor", namespaces=NS)
        if linked_citations:
            assert len(anchors) == 1
            assert root.xpath("//w:bookmarkStart[@w:name=$name]", namespaces=NS, name=anchors[0])
        else:
            assert anchors == []
    assert root.xpath("//w:p[w:pPr/w:pStyle[@w:val='Bibliography']]//w:t[contains(., 'An article')]", namespaces=NS)


@pytest.mark.parametrize("named", [False, True])
def test_inline_mapping_with_shxyj_pinyin_bibliography(tmp_path: Path, named: bool) -> None:
    """Modified citations and pinyin-sorted bibliography coexist in one Word export."""
    (tmp_path / "refs.bib").write_text(
        """
@article{wang, author={王, 一}, title={王的文献}, journal={测试}, year={2024}, langid={chinese}}
@article{chen, author={陈, 一}, title={陈的文献}, journal={测试}, year={2024}, langid={chinese}}
@article{shan, author={单, 雄信}, title={单的文献}, journal={测试}, year={2024}, langid={chinese}}
""",
        encoding="utf-8",
    )
    md = tmp_path / "paper.md"
    md.write_text(
        "---\nbibliography: refs.bib\ncsl: shxyj.csl\n---\n\n"
        + ("正文[[@wang; @chen; @shan]]{.revision}。" if named else "正文~~[@wang; @chen; @shan]~~。")
        + "\n\n%% 参考文献标题 参考文献\n",
        encoding="utf-8",
    )
    preset = resolve_preset_path("zh-academic")
    assert preset is not None
    (tmp_path / "format.txt").write_text(
        preset.read_text(encoding="utf-8")
        + ("\n行内样式 revision：颜色#FF0000 高亮黄色\n" if named
           else "\n删除线：颜色#FF0000 高亮黄色\n"),
        encoding="utf-8",
    )
    out = tmp_path / "paper.docx"
    result = run_export_pipeline(ExportOptions(input_path=md, output_path=out))
    assert result.returncode == 0, result.errors
    with zipfile.ZipFile(out) as package:
        root = etree.fromstring(package.read("word/document.xml"))
    bib = root.xpath("//w:p[w:pPr/w:pStyle[@w:val='Bibliography']]", namespaces=NS)
    texts = ["".join(p.xpath(".//w:t/text()", namespaces=NS)) for p in bib]
    assert [text[:2] for text in texts] == ["陈一", "单雄", "王一"], texts
    citation_runs = root.xpath("//w:hyperlink[@w:anchor]/w:r[w:t]", namespaces=NS)
    assert citation_runs
    assert "陈一" in "".join(run.xpath("string(w:t)", namespaces=NS) for run in citation_runs)
    for run in citation_runs:
        props = _rpr(run)
        assert props.get("color") == "FF0000"
        assert props.get("highlight") == "yellow"
        assert "strike" not in props


def test_named_span_config_round_trip():
    spec = parse_format(
        "行内样式 revision：颜色#ff0000\n"
        "Inline Style reviewer-2: highlight yellow bold\n"
        "行内样式 clean：无格式\n"
        "Inline Style final: none\n"
        "删除线：颜色#0000FF"
    )
    assert spec.inline_styles == {
        "revision": {"color": "FF0000"},
        "reviewer-2": {"highlight": "yellow", "bold": True},
        "clean": {},
        "final": {},
        "strike": {"color": "0000FF"},
    }
    assert parse_format(serialize_format(spec)) == spec


@pytest.mark.parametrize("line", [
    "行内样式 revision：无格式 加粗",
    "Inline Style revision: none color#FF0000",
    "行内样式 revision：颜色#FF00",
    "行内样式 Revision：颜色#FF0000",
    "行内样式 2rev：加粗",
    "行内样式 bold：加粗",
    "行内样式 underline：无格式",
    "行内样式 unlisted：无格式",
    "行内样式 revision：无格式\nInline Style revision: bold",
])
def test_invalid_named_style_format(line):
    with pytest.raises(ValueError, match=f"第 {len(line.splitlines())} 行"):
        parse_format(line, lang="zh")


@pytest.mark.parametrize("text", [
    "[文字]{.revision}",
    "[含有 **粗体** 和 *斜体*]{.revision}",
    "[结论 [@a]]{.revision}",
    "[[@a]]{.revision}",
    "[[链接](https://example.test)]{.revision}",
    "[[链接]{.revision}](https://example.test)",
    "[内层 [字]{.reviewer}]{.revision}",
    "[`a[`]{.revision}",
    "[公式 $A[i]$]{.revision}",
    "`[示例]{.unknown}`",
    "[下划线]{.underline}",
])
def test_named_span_dialect_allowed(text):
    from md_to_word.utils.skill_utils import dialect_issues

    assert dialect_issues(text, inline_styles={"revision", "reviewer"}) == []


@pytest.mark.parametrize("text", [
    "[字]{.unknown}",
    "[旧]{.underline} [字]{.unknown}",
    "[内层 [字]{.unknown}]{.revision}",
    "[字]{.bold}",
    "[字]{.revision .reviewer}",
    "[字]{#id}",
    "[[[字]]]{.revision}",
    "[]{.revision}",
])
def test_named_span_dialect_rejected(text):
    from md_to_word.utils.skill_utils import dialect_issues

    issues = dialect_issues("\n" + text, inline_styles={"revision", "reviewer", "bold"})
    assert issues and issues[0][0] == 2


def test_named_span_reader_keeps_citation_and_plain_text():
    from md_to_word.model.document import Citation, NamedSpan, Strong, inline_plain_text
    from md_to_word.model.reader import parse_inlines

    span, = parse_inlines("[新增 **结论** [@a]]{.revision}", {"a"})
    assert isinstance(span, NamedSpan)
    assert span.name == "revision"
    assert isinstance(span.children[1], Strong)
    assert isinstance(span.children[-1], Citation)
    assert span.children[-1].items[0].key == "a"
    assert span.children[-1].items[0].prefix == ""
    assert inline_plain_text([span]) == "新增 结论"


@pytest.mark.parametrize("clean", [False, True])
def test_named_span_export(tmp_path: Path, clean: bool):
    (tmp_path / "refs.bib").write_text(
        "@article{a, author={Adams, Bo}, title={An article}, journal={Journal}, year={2019}}\n",
        encoding="utf-8",
    )
    md = tmp_path / "paper.md"
    md.write_text("""---
bibliography: refs.bib
csl: nature.csl
---

%% 文档标题 [题目标记]{.revision}

# [章节标记]{.revision}

正文。[正文标记 **内层粗体** *内层斜体*]{.revision}。[下划线标记]{.underline}。~~旧删除线~~。

[外层 [内层标记]{.reviewer}]{.revision}。

[[外带链接](https://example.test/outer)]{.revision}。[[内带链接]{.revision}](https://example.test/inner)。

[新增结论[@a]]{.revision}。单独标注引文[[@a]]{.revision}。脚注见此[^note]。

| 字段 | 说明 |
| --- | --- |
| [表格标记]{.revision} | 内容 |

[^note]: [脚注标记 **脚注粗体** `脚注代码` [脚注链接](https://example.test/note) [@a]]{.revision}。

%% 参考文献标题 参考文献
""", encoding="utf-8")
    preset = resolve_preset_path("zh-academic")
    assert preset is not None
    desc = "无格式" if clean else "颜色#FF0000 高亮黄色"
    (tmp_path / "format.txt").write_text(
        preset.read_text(encoding="utf-8")
        + f"\n行内样式 revision：{desc}\n行内样式 reviewer：颜色#0000FF\n",
        encoding="utf-8",
    )
    out = tmp_path / "paper.docx"
    result = run_export_pipeline(ExportOptions(input_path=md, output_path=out))
    assert result.returncode == 0, result.errors
    with zipfile.ZipFile(out) as package:
        root = etree.fromstring(package.read("word/document.xml"))
        notes = etree.fromstring(package.read("word/footnotes.xml"))
    mark = {} if clean else {"color": "FF0000", "highlight": "yellow"}
    for name in ("题目标记", "章节标记", "正文标记 ", "表格标记", "新增结论"):
        assert _rpr(_run_with_text(root, name)) == mark
    assert _rpr(_run_with_text(root, "内层粗体")) == {**mark, "b": None}
    assert _rpr(_run_with_text(root, "内层斜体")) == {**mark, "i": None}
    assert _rpr(_run_with_text(root, "下划线标记")) == {"u": "single"}
    assert _rpr(_run_with_text(root, "旧删除线")) == {"strike": None}
    assert _rpr(_run_with_text(root, "内层标记")) == {**mark, "color": "0000FF"}
    assert _rpr(_run_with_text(notes, "脚注标记 ")) == mark
    assert _rpr(_run_with_text(notes, "脚注粗体")) == {**mark, "b": None}
    assert _rpr(_run_with_text(notes, "脚注代码")) == {**mark, "rStyle": "VerbatimChar"}
    for tree, label in ((root, "外带链接"), (root, "内带链接"), (notes, "脚注链接")):
        run = _run_with_text(tree, label)
        props = _rpr(run)
        if tree is root:
            assert props.pop("rStyle") == "Hyperlink"
        assert props == mark
        assert run.xpath("parent::w:hyperlink", namespaces=NS)
    for tree, count in ((root, 2), (notes, 1)):
        citations = tree.xpath("//w:r[w:rPr/w:vertAlign[@w:val='superscript'] and w:t='1']", namespaces=NS)
        assert len(citations) == count
        assert all(_rpr(run) == {**mark, "vertAlign": "superscript"} for run in citations)
        assert ".revision" not in "".join(tree.xpath("//w:t/text()", namespaces=NS))


def test_unknown_named_style_preflight(tmp_path: Path):
    from md_to_word.validator.check import validate_manuscript

    md = tmp_path / "paper.md"
    md.write_text("[下划线]{.underline} [漏写声明]{.revision}\n", encoding="utf-8")
    report = validate_manuscript(md, spec=parse_format("纸张：A4"))
    assert not report.valid
    assert any("revision" in str(issue) for issue in report.errors)


def test_unknown_named_style_fails_even_without_preflight(tmp_path: Path):
    md = tmp_path / "paper.md"
    md.write_text("[未声明]{.revision}\n", encoding="utf-8")
    result = run_export_pipeline(ExportOptions(
        input_path=md, output_path=tmp_path / "paper.docx",
        preset="zh-academic", check_md=False,
    ))
    assert not result.ok
    assert any("revision" in error for error in result.errors)
