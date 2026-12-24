"""Hanyu Pinyin comparison keys for CSL styles that request Chinese collation."""

import re
from functools import lru_cache


NAME_BOUNDARY = '\x00'
_HAN = r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U000323af]'
_HAN_RE = re.compile(_HAN)
_SHORT_HAN_NAME = re.compile(_HAN + '{2,4}')

# Common compound surnames identify the family boundary in unparsed personal
# names. Structured CSL names supply that boundary directly.
_COMPOUND_SURNAMES = frozenset(
    '欧阳 歐陽 司马 司馬 司徒 司空 上官 诸葛 諸葛 东方 東方 慕容 夏侯 '
    '皇甫 尉迟 尉遲 公孙 公孫 长孙 長孫 令狐 万俟 萬俟 单于 單于 淳于 '
    '闻人 聞人 宇文 钟离 鍾離 南宫 南宮 百里 独孤 獨孤 申屠 壤驷 壤駟 '
    '公羊 漆雕 乐正 樂正 亓官 毌丘 第五'.split()
)

# Surname readings that differ from ordinary text readings. General character
# and phrase conversion stays in pypinyin. Sources for the surname readings:
# https://news.sina.cn/2018-04-07/detail-ifyteqtq5217535.d.html
# https://www.dsedj.gov.mo/cdl/magazinesContents/004/p32.pdf
_SURNAME_READINGS = {
    '仇': 'qiu', '区': 'ou', '區': 'ou', '单': 'shan', '單': 'shan',
    '解': 'xie', '查': 'zha', '曾': 'zeng', '朴': 'piao', '乐': 'yue',
    '樂': 'yue', '盖': 'ge', '蓋': 'ge', '员': 'yun', '員': 'yun',
    '句': 'gou', '繁': 'po', '召': 'shao', '藏': 'zang', '乜': 'nie',
}


@lru_cache(maxsize=4096)
def pinyin_text(text: str) -> str:
    if not _HAN_RE.search(text):
        return text
    from pypinyin import lazy_pinyin

    return ''.join(lazy_pinyin(text))


def pinyin_name(name, *, short: bool = False) -> str | None:
    given, family, _dp, _ndp, suffix = name.parts()
    family, given = str(family or ''), str(given or '')
    if not (_HAN_RE.search(family) or _HAN_RE.search(given)):
        return None
    if 'literal' in name and _SHORT_HAN_NAME.fullmatch(family):
        # BibTeX stores both unparsed personal names and organizations as
        # literals. Limit surname inference to short, all-Han literals.
        split = 2 if family[:2] in _COMPOUND_SURNAMES else 1
        family, given = family[:split], family[split:]
    family_key = _SURNAME_READINGS.get(family) or pinyin_text(family)
    if short and 'literal' not in name:
        return family_key
    return ' '.join(
        part for part in (family_key, pinyin_text(given), str(suffix or '')) if part
    )
