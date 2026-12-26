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


def test_inline_mapping_with_shxyj_pinyin_bibliography(tmp_path: Path) -> None:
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
        "正文~~[@wang; @chen; @shan]~~。\n\n%% 参考文献标题 参考文献\n",
        encoding="utf-8",
    )
    preset = resolve_preset_path("zh-academic")
    assert preset is not None
    (tmp_path / "format.txt").write_text(
        preset.read_text(encoding="utf-8") + "\n删除线：颜色#FF0000 高亮黄色\n",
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
