"""行内节点、超链接、交叉引用与 run 元素写出。"""

from __future__ import annotations

from typing import Iterable, Optional

from docx.opc.constants import RELATIONSHIP_TYPE as RT
from docx.oxml import parse_xml
from docx.oxml.ns import nsdecls, qn

from md_to_word.csl.string import LINE_BREAK
from md_to_word.i18n import t
from md_to_word.model.document import (
    Citation,
    Code,
    CrossRef,
    FootnoteRef,
    Inline,
    LineBreak,
    Link,
    Math,
    NamedSpan,
)
from md_to_word.template.core import _RPR_ORDER, ensure_ordered_child
from md_to_word.transform.mathml2omml import UnsupportedMath, latex_to_omml
from md_to_word.utils.text_syntax import INLINE_STYLE_RESERVED
from md_to_word.writer._common import (
    UnsupportedFeature,
    _FORMAT_ATTR,
    _FORMAT_CONTAINERS,
    _inline_properties,
    _bookmark_name,
    _snippet,
)


class InlineMixin:
    """行内格式树落到 python-docx run 与 OOXML 超链接。"""

    def inlines(self, paragraph, nodes: Iterable[Inline]) -> None:
        self._verbatim_style = self._style_name("Verbatim Char")
        for node in nodes:
            self.inline(paragraph, node)

    def _render_eq_number(self, chapter: str, index: int, in_appendix: bool = False) -> str:
        """按模板渲染编号。公式旁的编号与正文里的 `@eq-x` 走的是同一个函数——
        两处必须长得一样，否则就是同一个事实的两个真相源。

        附录里的公式用 `附录公式编号格式：` 那一行（没写就沿用正文的），因为
        「（附2-1）」和「（B-1）」是两种前缀，一个全局模板表达不了。
        """
        fmt = self.appendix_eq_number_format if in_appendix else self.eq_number_format
        if "{c}" in fmt:
            if not self.model.meta.chapters:
                raise UnsupportedFeature(t("writer.equation_chapter_without_yaml", self.lang))
            fmt = fmt.replace("{c}", str(chapter))
        return fmt.replace("{n}", str(index))

    def _resolve_crossref(self, target: str) -> str:
        """`@eq-a` → 「式（5-1）」/「Equation (5.1)」：前缀看 YAML 的 crossref，编号按同一份格式。"""
        if target.startswith("eq-"):
            prefix = self._crossref_prefixes.get("eq-prefix", "式")
        else:
            raise UnsupportedFeature(t("writer.crossref_type", self.lang, target=target))
        parts = self._eq_numbers.get(target)
        if parts is None:
            raise UnsupportedFeature(t("writer.crossref_missing", self.lang, target=target))
        return f"{prefix}{self._render_eq_number(*parts)}"

    def _new_paragraph(self, style: str | None = None):
        """按样式名新建段落；赋样式对象可省去 python-docx 的按名查表。

        名单写错是契约错误：抛 `UnsupportedFeature`，不退 Normal（见文件头）。
        None 表示不赋样式（调用方已决定用默认段落），不属回退。
        """
        paragraph = self.docx.add_paragraph()
        if style:
            obj = self._style_object(style)
            if obj is None:
                raise UnsupportedFeature(
                    t("writer.style_missing", self.lang, style=style)
                )
            paragraph.style = obj
        return paragraph

    def _inline_format(self, node: Inline, inherited: dict) -> dict:
        if isinstance(node, NamedSpan):
            if node.name in INLINE_STYLE_RESERVED or node.name not in self.inline_styles:
                raise UnsupportedFeature(t("writer.inline_style_unknown", self.lang, name=node.name))
            return {**inherited, **self.inline_styles[node.name]}
        kind = _FORMAT_ATTR[type(node)]
        return {**inherited, **self.inline_styles.get(kind, {kind: True})}

    def inline(self, paragraph, node: Inline, inherited: Optional[dict] = None) -> None:
        fmt = inherited or {}
        if isinstance(node, Code):
            run = paragraph.add_run(node.value)
            if self._verbatim_style:
                run.style = self._verbatim_style
            self._apply_inline_props(run._r, fmt)
        elif type(node) in _FORMAT_CONTAINERS:
            child_fmt = self._inline_format(node, fmt)
            for child in node.children:
                self.inline(paragraph, child, child_fmt)
        elif isinstance(node, LineBreak):
            paragraph.add_run().add_break()
        elif isinstance(node, Math):
            try:
                nodes = latex_to_omml(node.latex, self.lang)
            except UnsupportedMath as exc:
                snippet = _snippet(node.latex, 30)
                raise UnsupportedFeature(t("writer.inline_equation_failed", self.lang,
                                           snippet=snippet, err=exc)) from exc
            paragraph._p.append(self._omath(nodes))
        elif isinstance(node, Link):
            self._hyperlink(paragraph, node, fmt)
        elif isinstance(node, CrossRef):
            run = paragraph.add_run(self._resolve_crossref(node.target))
            self._apply_inline_props(run._r, fmt)
        elif isinstance(node, Citation):
            first_key, segments = self._citation_segments(node, fmt)
            if self.model.meta.link_citations:
                self._linked_run(paragraph, segments, _bookmark_name(first_key))
            else:
                for text, props in segments:
                    paragraph._p.append(self._run_element(paragraph._p, text, props))
        elif isinstance(node, FootnoteRef):
            self._footnote_reference(paragraph, node.label, fmt)
        else:
            run = paragraph.add_run(getattr(node, "value", str(node)))
            self._apply_inline_props(run._r, fmt)

    def _citation_segments(self, node: Citation, inherited: dict):
        if self.citations is None:
            raise UnsupportedFeature(t("writer.citation_without_bibliography", self.lang))
        keys = [(item.key, item.locator, item.prefix, item.label, item.suppress_author) for item in node.items]
        segments = self.citations.cite(keys, narrative=node.narrative)
        return keys[0][0], [(text, {**props, **inherited}) for text, props in segments]

    def _linked_run(self, paragraph, segments, anchor: str) -> None:
        """引文跳到文末对应条目（Word 内链）。片段里的格式（Nature 的上标编号）要保留。"""
        element = parse_xml(f'<w:hyperlink {nsdecls("w")} w:anchor="{anchor}"/>')
        for text, fmt in segments:
            element.append(self._run_element(element, text, fmt))
        paragraph._p.append(element)

    @classmethod
    def _run_element(cls, parent, text: str, fmt: dict):
        """在给定父元素下造一个带格式的 run；hyperlink / 普通段落共用。"""
        run = parent.makeelement(qn("w:r"), {})
        cls._apply_inline_props(run, fmt)
        # 制表符在 OOXML 里是 `<w:tab/>`，写进 `<w:t>` 会被 Word 当普通空白；
        # `display="block"` 的换行同理，落成 `<w:br/>`。
        for line_index, line in enumerate(text.split(LINE_BREAK)):
            if line_index:
                run.append(run.makeelement(qn("w:br"), {}))
            for index, chunk in enumerate(line.split("\t")):
                if index:
                    run.append(run.makeelement(qn("w:tab"), {}))
                if chunk:
                    t = run.makeelement(qn("w:t"), {})
                    t.text = chunk
                    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")
                    run.append(t)
        return run

    def _hyperlink(self, paragraph, node: Link, inherited: dict) -> None:
        """超链接是关系（r:id）+ `w:hyperlink`，不是普通 run。"""
        from docx.oxml.ns import nsdecls as _nsdecls

        r_id = paragraph.part.relate_to(node.url, RT.HYPERLINK, is_external=True)
        element = parse_xml(
            f'<w:hyperlink {_nsdecls("w", "r")} r:id="{r_id}"/>'
        )
        style = self._style_name("Hyperlink")
        for text, fmt in self._flatten_text(node.children, inherited):
            run = self._run_element(element, text, fmt)
            if style:
                rpr = run.get_or_add_rPr()
                ensure_ordered_child(rpr, "rStyle", _RPR_ORDER).set(qn("w:val"), style.replace(" ", ""))
            element.append(run)
        paragraph._p.append(element)

    def _flatten_text(self, nodes, fmt):
        """把带格式的行内树摊平成 (文本, 格式) 序列，供超链接这类要自己造 run 的地方用。"""
        for node in nodes:
            if isinstance(node, Code):
                yield node.value, fmt
            elif isinstance(node, LineBreak):
                continue  # 链接文字里的换行没有落点，跳过
            elif type(node) in _FORMAT_CONTAINERS:
                yield from self._flatten_text(node.children, self._inline_format(node, fmt))
            else:
                text = getattr(node, "value", None)
                if text is None:
                    raise UnsupportedFeature(t("writer.link_child", self.lang,
                                               type=type(node).__name__))
                yield text, fmt

    @staticmethod
    def _apply_inline_props(run, fmt: dict) -> None:
        props = list(_inline_properties(fmt))
        if not props:
            return
        rpr = run.get_or_add_rPr()
        for tag, value in props:
            prop = ensure_ordered_child(rpr, tag, _RPR_ORDER)
            if value is not None:
                prop.set(qn("w:val"), value)
