"""Glyph-geometry reader for the Board of Grievances principle-collection PDFs.

The text layer of the reviewed sample is defective (master prompt, section 5,
TEXT LAYER PROTOCOL): hamza letters are drawn as a zero-width letter glyph
over an alef glyph, the letters seen/sheen/sad/dad are drawn as a head glyph
(unmapped, carrying the letter's identity) plus a shared tail glyph (mapped
to an arbitrary letter), a lam-alef ligature glyph is mapped to a bare lam,
ligature glyphs map to two code points and are followed by a zero-width
continuation glyph, one font is embedded twice with conflicting CMaps, and
glyphs arrive in visual order.

This module reads every glyph with its glyph id, bounding box and font
(PyMuPDF text trace), resolves its text through the ToUnicode CMap of the font
object used on that page, applies the configured glyph repairs, forms lines
from glyph geometry inside each table cell, orders them right to left,
restores digit runs, attaches combining marks, and normalizes to NFC with
Western digits.  It also reads the drawn table rulings so that the index
tables can be segmented into rows and cells.

Volume-specific facts (repairs, thresholds, joiners) come from the volume
configuration; nothing here hard-codes sample values.
"""
from __future__ import annotations

import itertools
import logging
import re
import unicodedata
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import cast

import pymupdf

logging.getLogger("fontTools").setLevel(logging.ERROR)  # embedded subsets carry odd header dates: not our concern

# ----------------------------------------------------------------------------
# Character classes
# ----------------------------------------------------------------------------

ARABIC_INDIC = {ord(c): str(i) for i, c in enumerate("٠١٢٣٤٥٦٧٨٩")}
ARABIC_INDIC.update({ord(c): str(i) for i, c in enumerate("۰۱۲۳۴۵۶۷۸۹")})
COMBINING_MARKS = set(
    "ًٌٍَُِّْٰٕٖٜٟٓٔٗ٘ٙٚٛٝٞ"
)
BELOW_MARKS = set("ٍِٕٖ")
HAMZA_LETTERS = {"أ", "إ", "آ", "ٱ", "ؤ", "ئ"}
# zero-width hamza-letter glyph -> the carrier glyph texts it composes with
HAMZA_CARRIERS = {
    "أ": ("ا", "لا"), "إ": ("ا", "لا"), "آ": ("ا", "لا"), "ٱ": ("ا", "لا"),
    "ؤ": ("و",), "ئ": ("ي", "ى"),
}
LAM_ALEF_WITH_HAMZA = {"أ": "لأ", "إ": "لإ", "آ": "لآ", "ٱ": "لٱ"}
REPLACEMENT = "�"
DIGITS = set("0123456789")
PUA_LO, PUA_HI = 0xE000, 0xF8FF


def western_digits(text: str) -> str:
    return text.translate(ARABIC_INDIC)


def nfkc_presentation_forms(text: str) -> str:
    """Map Arabic presentation forms to base letters, per character."""
    out = []
    for ch in text:
        o = ord(ch)
        if 0xFB50 <= o <= 0xFDFF or 0xFE70 <= o <= 0xFEFC:
            mapped = unicodedata.normalize("NFKC", ch)
            if len(mapped) == 2 and mapped[0] in (" ", "ـ") and mapped[1] in COMBINING_MARKS:
                mapped = mapped[1]
            out.append(mapped)
        else:
            out.append(ch)
    return "".join(out)


PERSIAN_FORMS = {"\u06a9": "\u0643", "\u06cc": "\u064a", "\u06c0": "\u0629", "\u06be": "\u0647", "\u06d5": "\u0629"}


def map_persian_forms(text: str) -> str:
    return "".join(PERSIAN_FORMS.get(c, c) for c in text)


def normalize_text(text: str) -> str:
    return unicodedata.normalize("NFC", western_digits(map_persian_forms(nfkc_presentation_forms(text))))


_ARABIC_LETTER = "[\u0621-\u063a\u0641-\u064a]"
# a run between two letters of one word; a mark (tashkeel) may stand between the first letter and the run (\u00ab\u062b\u064e\u0640\u0645\u00bb)
_TATWEEL_RUN = re.compile(rf"(?<=[\u0621-\u063a\u0641-\u064a\u064b-\u065f\u0670])\u0640+(?={_ARABIC_LETTER})")
# the Hijri abbreviation «هـ» (also a ruling-reference prefix «هـ/»): an «ه» that starts its token, then a kashida run
_ABBREVIATION_KASHIDA = re.compile(r"(?:(?<=[\s/(0-9])|^)\u0647\u0640{2,}")


def strip_decorative_tatweel(text: str) -> tuple[str, int]:
    """Section 4: remove a run of U+0640 only between two Arabic letters, unless the
    run follows a «ه» that is preceded by a digit, a space, a slash, or the line start
    (the Hijri abbreviation «هـ»).  The kashida of that abbreviation is one U+0640 however many tatweel glyphs the
    typesetter drew for it (they abut as one stroke): a longer run is cut to one and counted as a removed run.
    Returns the text and the number of runs removed."""
    removed = 0

    def one_kashida(m):
        nonlocal removed
        removed += 1
        return "\u0647\u0640"

    text = _ABBREVIATION_KASHIDA.sub(one_kashida, text)

    def repl(m):
        nonlocal removed
        start = m.start()
        # revision 07/12/2026 (6): an \u00ab\u0647\u00bb right after a digit, a slash or a parenthesis keeps its kashida (the Hijri
        # abbreviation glued to a number, a reference prefix); an \u00ab\u0647\u00bb after a space or inside a word does not (\u00ab\u0647\u0640\u0648\u00bb)
        if text[start - 1] == "\u0647" and start >= 2 and text[start - 2] in "/(0123456789":
            return m.group(0)
        removed += 1
        return ""

    return _TATWEEL_RUN.sub(repl, text), removed


def is_pua(text: str) -> bool:
    return bool(text) and all(PUA_LO <= ord(c) <= PUA_HI for c in text)


# ----------------------------------------------------------------------------
# ToUnicode CMaps, per font object
# ----------------------------------------------------------------------------

_HEX = re.compile(r"<([0-9A-Fa-f]+)>")
_SECTION = re.compile(r"begin(bfchar|bfrange)(.*?)end\1", re.S)
_RANGE = re.compile(r"<([0-9A-Fa-f]+)>\s*<([0-9A-Fa-f]+)>\s*(\[[^\]]*\]|<[0-9A-Fa-f]+>)", re.S)


def _utf16be_to_str(hexstr: str) -> str:
    if len(hexstr) % 2:
        hexstr = "0" + hexstr
    raw = bytes.fromhex(hexstr)
    if len(raw) % 2:
        raw = b"\x00" + raw
    return raw.decode("utf-16-be", errors="replace")


def parse_tounicode(cmap_text: str) -> dict[int, str]:
    """Parse the bfchar/bfrange sections of a ToUnicode CMap, in file order."""
    mapping: dict[int, str] = {}
    for section in _SECTION.finditer(cmap_text):
        kind, body = section.group(1), section.group(2)
        if kind == "bfchar":
            tokens = _HEX.findall(body)
            for i in range(0, len(tokens) - 1, 2):
                mapping[int(tokens[i], 16)] = _utf16be_to_str(tokens[i + 1])
        else:
            for m in _RANGE.finditer(body):
                lo, hi, dst = int(m.group(1), 16), int(m.group(2), 16), m.group(3)
                if dst.startswith("["):
                    for k, item in enumerate(_HEX.findall(dst)):
                        if lo + k <= hi:
                            mapping[lo + k] = _utf16be_to_str(item)
                else:
                    base = _utf16be_to_str(dst.strip("<>"))
                    for k in range(hi - lo + 1):
                        mapping[lo + k] = base[:-1] + chr(ord(base[-1]) + k) if base else ""
    return mapping


@dataclass
class FontObject:
    xref: int
    base: str  # font name without subset prefix (as the text trace reports it)
    full_name: str
    encoding: str
    cmap: dict[int, str]
    kind: str  # identity | simple | none
    pages: list[int] = field(default_factory=list)


@dataclass
class FontMaps:
    fonts: dict[int, FontObject]
    by_page: dict[int, dict[str, list[int]]]  # page -> base name -> xrefs
    # base name -> glyph id -> text taken from a configured reference font whose outline for that glyph id is
    # byte-identical (fonts[].same_font_as); consulted only after the document's own CMaps
    reference: dict[str, dict[int, str]] = field(default_factory=dict)
    ink: dict[int, dict[int, tuple[float, float]]] = field(default_factory=dict)  # xref -> glyph id -> outline x extent (em)

    def shared(self, base: str) -> list[FontObject]:
        return [f for f in self.fonts.values() if f.base == base]


SUBSET_TAG = re.compile(r"^[A-Z]{6}\+")


def font_base(name: str) -> str:
    """Font name without its PDF subset tag (exactly six capital letters and "+", e.g. "UJLMPZ+AXtManal").
    A re-printed PDF may name fonts "CIDFont+F4": that prefix is part of the name, not a subset tag."""
    return SUBSET_TAG.sub("", name)


def page_font_name(fm: FontMaps, pno: int, trace_name: str) -> str:
    """The page's own font name for a name reported by the text trace, which shortens long names (e.g. to 24
    characters: «GESSTextUltraLight-Ultra» for «GESSTextUltraLight-UltraLight»): the one page font it begins."""
    names = fm.by_page.get(pno, {})
    if trace_name in names:
        return trace_name
    longer = [n for n in names if n.startswith(trace_name)]
    return longer[0] if len(longer) == 1 else trace_name


def load_font_maps(doc: pymupdf.Document, references: dict[str, dict[int, str]] | None = None) -> FontMaps:
    fonts: dict[int, FontObject] = {}
    by_page: dict[int, dict[str, list[int]]] = {}
    for pno in range(1, len(doc) + 1):
        page_fonts: dict[str, list[int]] = {}
        for entry in doc[pno - 1].get_fonts(full=True):
            xref, _ext, _ftype, name, _ref, encoding = entry[:6]
            base = font_base(name)
            if xref not in fonts:
                cmap: dict[int, str] = {}
                kind = "none"
                tu = doc.xref_get_key(xref, "ToUnicode")
                if tu[0] == "xref":
                    tu_xref = int(tu[1].split()[0])
                    try:
                        cmap = parse_tounicode(doc.xref_stream(tu_xref).decode("latin-1", errors="replace"))
                    except Exception:  # pragma: no cover - defensive  # noqa: BLE001
                        cmap = {}
                    kind = "identity" if "Identity" in (encoding or "") else "simple"
                    if kind == "simple":
                        # a simple font's ToUnicode is keyed by character code, while the text trace reports glyph ids
                        cmap = simple_font_glyph_texts(doc, xref, cmap)
                fonts[xref] = FontObject(xref, base, name, encoding or "", cmap, kind)
            fonts[xref].pages.append(pno)
            page_fonts.setdefault(base, [])
            if xref not in page_fonts[base]:
                page_fonts[base].append(xref)
        by_page[pno] = page_fonts
    return FontMaps(fonts, by_page, dict(references or {}))


# ----------------------------------------------------------------------------
# Simple (single-byte) fonts: character codes to glyph ids
# ----------------------------------------------------------------------------

_BASE_ENCODING_CODECS = {"WinAnsiEncoding": "cp1252", "MacRomanEncoding": "mac_roman"}


def _encoding_glyph_names(doc: pymupdf.Document, xref: int) -> dict[int, str]:
    """Glyph name of each character code of a simple font: its base encoding (WinAnsi, MacRoman or Standard) with
    the /Differences of an encoding dictionary applied (PDF 32000-1, 9.6.6)."""
    from fontTools.agl import UV2AGL
    from fontTools.encodings.StandardEncoding import StandardEncoding

    kind, val = doc.xref_get_key(xref, "Encoding")
    base, differences = "StandardEncoding", ""
    if kind == "name":
        base = val.lstrip("/")
    elif kind == "xref":
        enc = int(val.split()[0])
        b = doc.xref_get_key(enc, "BaseEncoding")
        if b[0] == "name":
            base = b[1].lstrip("/")
        differences = doc.xref_get_key(enc, "Differences")[1]
    elif kind == "dict":  # an encoding dictionary written inline in the font dictionary
        m = re.search(r"/BaseEncoding\s*/([^\s/\[\]<>]+)", val)
        if m:
            base = m.group(1)
        m = re.search(r"/Differences\s*\[([^\]]*)\]", val)
        differences = m.group(1) if m else ""
    names: dict[int, str] = {}
    if base in _BASE_ENCODING_CODECS:
        for code in range(256):
            try:
                ch = bytes([code]).decode(_BASE_ENCODING_CODECS[base])
            except UnicodeDecodeError:
                continue
            if ord(ch) in UV2AGL:
                names[code] = UV2AGL[ord(ch)]
    else:
        names = {code: n for code, n in enumerate(StandardEncoding) if n != ".notdef"}
    code = None
    for tok in re.findall(r"/[^\s/\[\]]+|\d+", differences or ""):
        if tok.startswith("/"):
            if code is not None:
                names[code] = tok[1:]
                code += 1
        else:
            code = int(tok)
    return names


def _program_glyph_ids(doc: pymupdf.Document, xref: int) -> dict[str, int]:
    """Glyph id of each glyph name of the embedded program of a simple font (bare CFF charset, or the glyph order of
    an OpenType/TrueType program); empty when no program is embedded or it cannot be read."""
    import io

    try:
        _n, ext, _t, buf = doc.extract_font(xref)
        if not buf:
            return {}
        if ext == "cff":
            from fontTools.cffLib import CFFFontSet

            cff = CFFFontSet()
            cff.decompile(io.BytesIO(buf), None)
            order = list(cff[cff.fontNames[0]].charset)
        else:
            from fontTools.ttLib import TTFont

            order = TTFont(io.BytesIO(buf), lazy=True).getGlyphOrder()
    except Exception:  # pragma: no cover - an unreadable program: no glyph id is proven  # noqa: BLE001
        return {}
    out: dict[str, int] = {}
    for gid, name in enumerate(order):
        out.setdefault(name, gid)
    return out


def simple_font_glyph_texts(doc: pymupdf.Document, xref: int, code_texts: dict[int, str]) -> dict[int, str]:
    """Re-key the ToUnicode texts of a simple font from character codes to glyph ids: code -> glyph name (the
    font's encoding) -> glyph id (its embedded program). A code whose glyph is not in the program is left out, and so
    is a glyph id reached by two codes of different text. Without a readable program (a Type3 font, whose glyphs are
    drawing procedures and whose text trace reports the character code; an unembedded or unreadable program) no
    glyph id can be proven, and the map stays keyed by character code as the ToUnicode CMap gives it."""
    ids = _program_glyph_ids(doc, xref)
    if not ids:
        return dict(code_texts)
    if doc.xref_get_key(xref, "Encoding")[0] == "null":
        # no /Encoding: the program's built-in encoding applies (PDF 32000-1, 9.6.6.2), not StandardEncoding; it is
        # not proven here, so the map stays keyed by character code
        return dict(code_texts)
    names = _encoding_glyph_names(doc, xref)
    out: dict[int, str] = {}
    clash: set[int] = set()
    for code, text in code_texts.items():
        gid = ids.get(names.get(code, ""))
        if gid is None or gid == 0:
            continue
        if gid in out and out[gid] != text:
            clash.add(gid)
        out.setdefault(gid, text)
    for gid in clash:
        out.pop(gid, None)
    return out


# ----------------------------------------------------------------------------
# Reference fonts (a re-printed PDF: same font programs, renamed, without usable ToUnicode maps)
# ----------------------------------------------------------------------------


def outline_hashes(doc: pymupdf.Document, base: str) -> dict[int, str]:
    """SHA-1 of each glyph's outline (contour ends, points, on-curve flags, advance width) per glyph id, over every
    embedded TrueType program of the font `base`. Empty slots of a subset never override a drawn glyph; a glyph id
    drawn differently in two subsets of one font is left out."""
    import hashlib
    import io

    from fontTools.ttLib import TTFont

    out: dict[int, str] = {}
    conflict: set[int] = set()
    seen: set[int] = set()
    for page in doc:
        for entry in page.get_fonts(full=True):
            xref, name = entry[0], entry[3]
            if xref in seen or font_base(name) != base:
                continue
            seen.add(xref)
            _n, ext, _t, buf = doc.extract_font(xref)
            if ext != "ttf" or not buf:
                continue
            tt = TTFont(io.BytesIO(buf), lazy=True)
            glyf, hmtx = tt["glyf"], tt["hmtx"]
            for gid, gname in enumerate(tt.getGlyphOrder()):
                g = glyf[gname]
                if g.numberOfContours == 0:
                    continue  # empty slot (or a space): never proof of identity
                coords, ends, flags = g.getCoordinates(glyf)
                h = hashlib.sha1(repr((tuple(ends), tuple(coords), tuple(f & 1 for f in flags), hmtx[gname][0])).encode()).hexdigest()
                if gid in out and out[gid] != h:
                    conflict.add(gid)
                out.setdefault(gid, h)
    for gid in conflict:
        out.pop(gid, None)
    return out


def glyph_ink_extents(doc: pymupdf.Document, xref: int) -> dict[int, tuple[float, float]]:
    """Horizontal extent of each drawn glyph of the embedded TrueType program `xref`, in em units from the glyph
    origin (xMin/unitsPerEm, xMax/unitsPerEm). A zero-advance mark is drawn away from its origin (the pen position
    between two letters): only its outline shows the letter it stands on. {} for a program that is not TrueType."""
    import io

    from fontTools.ttLib import TTFont

    try:
        _n, ext, _t, buf = doc.extract_font(xref)
        if ext != "ttf" or not buf:
            return {}
        tt = TTFont(io.BytesIO(buf), lazy=True)
        glyf, upm = tt["glyf"], float(tt["head"].unitsPerEm)  # ty: ignore[missing-attribute]  # fontTools table stubs omit head fields
        out: dict[int, tuple[float, float]] = {}
        for gid, gname in enumerate(tt.getGlyphOrder()):
            g = glyf[gname]
            if g.numberOfContours == 0:
                continue
            g.recalcBounds(glyf)
            out[gid] = (g.xMin / upm, g.xMax / upm)
    except Exception:  # pragma: no cover - defensive: an unreadable program gives no evidence  # noqa: BLE001
        return {}
    return out


def _mark_ink(doc: pymupdf.Document, fm: FontMaps, glyphs: list[Glyph], horizontal: set[int]) -> None:
    """Page x extent of the outline of each zero-width mark drawn in a horizontal run, when every embedded program
    of its font on the page draws that glyph id with the same extent."""
    for g in glyphs:
        if not (g.is_mark and g.is_zero_width and g.seq in horizontal):
            continue
        found = set()
        for xref in fm.by_page.get(g.page, {}).get(g.font, []):
            if xref not in fm.ink:
                fm.ink[xref] = glyph_ink_extents(doc, xref)
            if g.gid in fm.ink[xref]:
                found.add(fm.ink[xref][g.gid])
        if len(found) == 1:
            lo, hi = next(iter(found))
            g.ink_x0, g.ink_x1 = g.ox + lo * g.size, g.ox + hi * g.size


def empty_glyph_advances(doc: pymupdf.Document, base: str) -> dict[int, int]:
    """Advance width of each glyph id without an outline (a space, or an unused subset slot) that has a non-zero
    advance in every embedded program of the font `base`; such a glyph can only be matched inside a font already
    proven identical by its outlines."""
    import io

    from fontTools.ttLib import TTFont

    out: dict[int, int] = {}
    drawn: set[int] = set()
    seen: set[int] = set()
    for page in doc:
        for entry in page.get_fonts(full=True):
            xref, name = entry[0], entry[3]
            if xref in seen or font_base(name) != base:
                continue
            seen.add(xref)
            _n, ext, _t, buf = doc.extract_font(xref)
            if ext != "ttf" or not buf:
                continue
            tt = TTFont(io.BytesIO(buf), lazy=True)
            glyf, hmtx = tt["glyf"], tt["hmtx"]
            for gid, gname in enumerate(tt.getGlyphOrder()):
                if glyf[gname].numberOfContours != 0:
                    drawn.add(gid)
                elif hmtx[gname][0] > 0 and out.setdefault(gid, hmtx[gname][0]) != hmtx[gname][0]:
                    drawn.add(gid)  # inconsistent advance: leave it out
    return {g: a for g, a in out.items() if g not in drawn}


def embedded_font_bases(doc: pymupdf.Document) -> list[str]:
    """Base names of the fonts with an embedded TrueType program, in first-use order."""
    out: list[str] = []
    for page in doc:
        for entry in page.get_fonts(full=True):
            b = font_base(entry[3])
            if b not in out and entry[1] == "ttf":
                out.append(b)
    return out


@dataclass
class ReferenceCandidate:
    """A verified source PDF whose fonts may supply text for byte-identical glyphs of another PDF:
    its own CMaps, plus the glyph repairs its volume configuration establishes for them."""

    label: str  # e.g. "<volume_id>/<file name>"
    path: str
    repairs: dict[tuple[str, int], RepairRule] = field(default_factory=dict)


_HASH_CACHE: dict[tuple[str, str], tuple[dict[int, str], dict[int, int]]] = {}


def _candidate_fonts(cand: ReferenceCandidate) -> list[tuple[str, dict[int, str], dict[int, int], dict[int, str]]]:
    """(base, outline hashes, empty-glyph advances, usable CMap texts) for each embedded font of a candidate file."""
    doc = pymupdf.open(cand.path)
    try:
        fm = load_font_maps(doc)
        out = []
        for base in embedded_font_bases(doc):
            key = (cand.path, base)
            if key not in _HASH_CACHE:
                _HASH_CACHE[key] = (outline_hashes(doc, base), empty_glyph_advances(doc, base))
            texts: dict[int, str] = {}
            clash: set[int] = set()
            for f in fm.shared(base):
                for gid, t in f.cmap.items():
                    if not t or is_pua(t) or REPLACEMENT in t:
                        continue
                    if gid in texts and texts[gid] != t:
                        clash.add(gid)
                    texts.setdefault(gid, t)
            for gid in clash:
                texts.pop(gid, None)
            out.append((base, _HASH_CACHE[key][0], _HASH_CACHE[key][1], texts))
        return out
    finally:
        doc.close()


def discover_references(doc: pymupdf.Document, candidates: list[ReferenceCandidate], min_glyphs: int = 10,
                        min_ratio: float = 0.5) -> tuple[dict[str, dict[int, str]], dict[tuple[str, int], RepairRule], list[dict]]:
    """Find, for every embedded font of `doc`, the candidate fonts that are the same font program: at least
    `min_glyphs` glyphs whose outlines (with advance width) are byte-identical, whatever their glyph ids, and at least
    `min_ratio` of the smaller font's glyphs (a renamed, re-subset or renumbered copy: a re-printed extract, or an
    export by another tool). Each glyph with an identical outline takes the candidate glyph's CMap text, or its
    configured glyph repair. A glyph whose candidates disagree is left out.

    Returns (texts per base for FontMaps.reference, inherited repairs keyed like build_repairs, a summary per font).
    Nothing is assumed about font names, glyph numbering, page sizes or the producer: identity rests on the outlines."""
    refs: dict[str, dict[int, str]] = {}
    inherited: dict[tuple[str, int], RepairRule] = {}
    summary: list[dict] = []
    cand_fonts = [(c, base, h, e, t) for c in candidates for base, h, e, t in _candidate_fonts(c)]
    for base in embedded_font_bases(doc):
        own_h = outline_hashes(doc, base)
        if not own_h:
            continue
        own_e = empty_glyph_advances(doc, base)
        texts: dict[int, set[str]] = {}
        rules: dict[int, set[tuple[str, str]]] = {}
        sources: list[str] = []
        for cand, cbase, ch, ce, ct in cand_fonts:
            # identity by outline, whatever the glyph id: subsets made by different tools renumber their glyphs
            by_hash: dict[str, list[int]] = {}
            for cg, h in ch.items():
                by_hash.setdefault(h, []).append(cg)
            matched = {g: by_hash[h] for g, h in own_h.items() if h in by_hash}
            same_gid = sum(1 for g, cgs in matched.items() if g in cgs)
            if len(matched) < min_glyphs or len(matched) < min_ratio * min(len(own_h), len(ch)):
                continue  # not the same font program: too few byte-identical outlines
            sources.append(f"{cand.label}:{cbase} ({len(matched)}/{len(own_h)} identical outlines, {same_gid} at the same glyph id)")
            for g, cgs in matched.items():
                for cg in cgs:
                    rule = cand.repairs.get((cbase, cg))
                    if rule is not None:
                        rules.setdefault(g, set()).add((rule.text, rule.role))
                    elif cg in ct:
                        texts.setdefault(g, set()).add(ct[cg])
            # a space glyph has no outline: inside a font proven identical above, it takes the candidate's whitespace
            # text when one candidate empty glyph of the same advance carries it
            space_by_adv: dict[int, set[str]] = {}
            for cg, adv in ce.items():
                if ct.get(cg, "x").strip() == "":
                    space_by_adv.setdefault(adv, set()).add(ct[cg])
            for g, adv in own_e.items():
                if len(space_by_adv.get(adv, ())) == 1:
                    texts.setdefault(g, set()).add(next(iter(space_by_adv[adv])))
        if not sources:
            continue
        refs[base] = {g: next(iter(v)) for g, v in sorted(texts.items()) if len(v) == 1 and g not in rules}
        for g, v in sorted(rules.items()):
            if len(v) == 1:
                text, role = next(iter(v))
                inherited[(base, g)] = RepairRule(text, role, f"inherited: identical outline in {sources[0].split(' (')[0]}")
        summary.append({"font": base, "same_font_in": sources, "glyph_ids_with_text": len(refs[base]),
                        "inherited_repairs": sum(1 for k in inherited if k[0] == base),
                        "conflicting_glyph_ids": sorted(g for g, v in list(texts.items()) + list(rules.items()) if len(v) > 1)})
    return refs, inherited, summary


# ----------------------------------------------------------------------------
# Glyphs
# ----------------------------------------------------------------------------


@dataclass
class Glyph:
    page: int  # 1-based physical page
    seq: int  # order in the content stream
    font: str
    gid: int
    raw_uni: int  # PyMuPDF's own unicode guess (never published)
    text: str  # resolved text ("" = dropped glyph)
    x0: float
    y0: float
    x1: float
    y1: float
    ox: float  # origin x
    oy: float  # origin y (baseline)
    size: float
    bidi: int
    status: str = "cmap"
    note: str = ""
    cell: tuple[int, int] | None = None  # (row, col) once assigned to a table cell
    ink_x0: float | None = None  # x extent of a zero-width mark's outline (glyph_ink_extents), when known
    ink_x1: float | None = None

    @property
    def width(self) -> float:
        return self.x1 - self.x0

    @property
    def is_mark(self) -> bool:
        return self.text != "" and all(c in COMBINING_MARKS for c in self.text)

    @property
    def is_zero_width(self) -> bool:
        return self.x1 - self.x0 < 0.05

    @property
    def bold(self) -> bool:
        return "bold" in self.font.lower()

    @property
    def dropped(self) -> bool:
        return self.status.startswith("drop")

    @property
    def unresolved(self) -> bool:
        return self.status.startswith("unresolved")


@dataclass
class RepairRule:
    """A configured treatment for one (font, glyph id)."""

    text: str
    role: str  # letter | alef_body | lam_alef | head | tail | mark | punctuation
    basis: str = ""


@dataclass
class ReaderSettings:
    space_gap_ratio: float = 0.3  # gap/size above which a space is inserted when no space glyph is drawn
    baseline_tolerance_ratio: float = 0.25
    digit_run_joiners: tuple[str, ...] = ()  # characters that keep digit groups in one left-to-right run
    hamza_x_tolerance: float = 0.6
    head_tail_tolerance: float = 0.8
    page_overrides: tuple = ()  # ({pages: [..], digit_run_joiners: [..]}, ...)
    drop_overlapping_spaces: bool = True  # two space glyphs drawn over each other are one space (configured correction)

    @classmethod
    def from_config(cls, cfg: dict | None) -> ReaderSettings:
        cfg = cfg or {}
        return cls(
            space_gap_ratio=float(cfg.get("space_gap_ratio", 0.3)),
            baseline_tolerance_ratio=float(cfg.get("baseline_tolerance_ratio", 0.25)),
            digit_run_joiners=tuple(cfg.get("digit_run_joiners", []) or []),
            hamza_x_tolerance=float(cfg.get("hamza_x_tolerance", 0.6)),
            head_tail_tolerance=float(cfg.get("head_tail_tolerance", 0.8)),
            page_overrides=tuple(cfg.get("page_overrides", []) or []),
            drop_overlapping_spaces=bool(cfg.get("drop_overlapping_spaces", True)),
        )

    def for_page(self, pno: int) -> ReaderSettings:
        """Settings with the overrides configured for this physical page applied."""
        out = self
        for ov in self.page_overrides:
            if pno in (ov.get("pages") or []):
                out = ReaderSettings(out.space_gap_ratio, out.baseline_tolerance_ratio,
                                     tuple(ov.get("digit_run_joiners", out.digit_run_joiners)),
                                     out.hamza_x_tolerance, out.head_tail_tolerance, (), out.drop_overlapping_spaces)
        return out


def build_repairs(config_fonts: Iterable[dict]) -> dict[tuple[str, int], RepairRule]:
    repairs: dict[tuple[str, int], RepairRule] = {}
    for font in config_fonts or []:
        for gid, rule in (font.get("glyph_repairs") or {}).items():
            repairs[(font["name"], int(gid))] = RepairRule(
                text=str(rule.get("text", "")), role=str(rule.get("role", "letter")), basis=str(rule.get("basis", ""))
            )
    return repairs


def _traced_agrees(traced: str, text: str) -> bool:
    """The text the PDF engine decoded for a glyph agrees with a CMap text: equal, or, for a ligature glyph whose CMap
    text has several characters, the engine reports its first character only."""
    return bool(traced) and (text == traced or (len(text) > 1 and text[0] == traced))


def resolve_glyph_text(fm: FontMaps, pno: int, font: str, gid: int, traced: str = "") -> tuple[str | None, str]:
    """Return (text, status) for a glyph from the CMaps, without repairs. `traced` is the text the PDF engine decoded
    for the glyph through the font object that drew it; it only chooses among the page's objects, never adds text."""
    xrefs = fm.by_page.get(pno, {}).get(font, [])
    own = [fm.fonts[x] for x in xrefs]
    if len(own) > 1:
        # two objects of one font on a page (e.g. two subsets): resolved when every object that maps the glyph
        # gives the same usable text
        texts = [o.cmap.get(gid) for o in own]
        found = cast("set[str]", set(texts) - {None})
        # an object without an entry for the glyph may be the one that drew it: the only text found is then taken
        # only when the decoded text agrees with it (or none was decoded), never over a different decoded text
        agreeing = [t for t in found if _traced_agrees(traced, t)]
        if (len(found) == 1 and not is_pua(next(iter(found))) and REPLACEMENT not in next(iter(found))
                and (None not in texts or not traced or agreeing)):
            return next(iter(found)), "cmap"
        # objects that disagree: the one whose own map gives the text decoded for this very glyph drew it
        if len(agreeing) == 1 and not is_pua(agreeing[0]) and REPLACEMENT not in agreeing[0]:
            return agreeing[0], "cmap_drawing_object"
        return None, "unresolved:ambiguous_font_object"
    text = own[0].cmap.get(gid) if own else None
    if text is not None and not is_pua(text) and REPLACEMENT not in text:
        return text, "cmap"
    for other in fm.shared(font):
        if own and other.xref == own[0].xref:
            continue
        t = other.cmap.get(gid)
        if t is not None and not is_pua(t) and REPLACEMENT not in t:
            return t, "cmap_shared"
    t = fm.reference.get(font, {}).get(gid)
    if t is not None:
        return t, "cmap_reference"
    if text is not None and is_pua(text) and len(text) == 1 and 0xF030 <= ord(text) <= 0xF039:
        return chr(ord(text) - 0xF000), "symbol_digit"
    if text is None:
        return None, "unresolved:no_cmap_entry"
    return None, "unresolved:cmap_maps_to_fffd" if REPLACEMENT in text else "unresolved:cmap_maps_to_pua"


def page_glyphs(doc: pymupdf.Document, pno: int, fm: FontMaps, repairs: dict[tuple[str, int], RepairRule],
                settings: ReaderSettings | None = None) -> list[Glyph]:
    """Read every glyph of physical page pno (1-based) with its resolved text."""
    settings = settings or ReaderSettings()
    page = doc[pno - 1]
    glyphs: list[Glyph] = []
    seq = 0
    seen: set[tuple] = set()
    visible = page.cropbox
    horizontal: set[int] = set()
    for span in page.get_texttrace():
        font = page_font_name(fm, pno, font_base(span["font"]))
        size = float(span["size"])
        dx, dy = span.get("dir", (1.0, 0.0))
        upright = abs(dx - 1.0) < 1e-3 and abs(dy) < 1e-3
        for ch in span["chars"]:
            uni, gid, origin, bbox = ch
            seq += 1
            if not _on_page(bbox, visible):
                continue  # drawn outside the visible page (an editor leftover): not page content; counted by off_page_glyphs
            key = (font, gid, uni, round(float(bbox[0]), 2), round(float(origin[1]), 2))
            if key in seen:
                continue  # the same glyph drawn twice
            seen.add(key)
            if (font, gid) in repairs:
                rule = repairs[(font, gid)]
                text, status = rule.text, "repair:" + rule.role
            else:
                text, status = resolve_glyph_text(fm, pno, font, gid, chr(uni) if 0 < uni < 0x110000 else "")
                if text is None:
                    text = REPLACEMENT
            if text == " ":
                status = "space"
            glyphs.append(Glyph(pno, seq, font, gid, uni, text, float(bbox[0]), float(bbox[1]), float(bbox[2]),
                                float(bbox[3]), float(origin[0]), float(origin[1]), size, int(span["bidi_lvl"]), status))
            if upright:
                horizontal.add(seq)
    glyphs += _vector_bullets(page, pno, glyphs, seq)
    _mark_ink(doc, fm, glyphs, horizontal)
    _drop_continuations(glyphs)
    if settings.drop_overlapping_spaces:
        _drop_overlapping_spaces(glyphs)
        _drop_covered_spaces(glyphs)
    _compose_hamza(glyphs, settings)
    _drop_tails(glyphs, settings)
    return glyphs


def _on_page(bbox, visible) -> bool:
    """True when the glyph's centre lies inside the visible page box."""
    cx, cy = (float(bbox[0]) + float(bbox[2])) / 2, (float(bbox[1]) + float(bbox[3])) / 2
    return visible.x0 <= cx <= visible.x1 and visible.y0 <= cy <= visible.y1


def off_page_glyphs(page: pymupdf.Page) -> int:
    """Number of glyphs the page draws outside its visible box (never read; recorded as apparatus)."""
    return sum(1 for span in page.get_texttrace() for ch in span["chars"] if not _on_page(ch[3], page.cropbox))


BULLET = "•"


def _vector_bullets(page: pymupdf.Page, pno: int, glyphs: list[Glyph], seq: int) -> list[Glyph]:
    """Bullets drawn as vector shapes (a re-printed or converted PDF may turn a bullet glyph into a small filled
    curve): a dark filled path made only of curves, about round, smaller than the text beside it, standing on the
    text line of a glyph just left of it. Each becomes a "•" glyph (status vector_bullet) on that line; a shape that
    overlaps a bullet glyph already drawn is ignored."""
    out: list[Glyph] = []
    words = [g for g in glyphs if g.text.strip() and g.width > 0.05]
    for dr in page.get_drawings():
        items, fill, r = dr.get("items") or [], dr.get("fill"), dr["rect"]
        if dr.get("type") != "f" or not items or any(i[0] != "c" for i in items) or fill is None:
            continue
        if sum(fill[:3]) / 3 > 0.5 or not (1.0 <= r.width <= 9.0) or abs(r.width - r.height) > 0.3 * max(r.width, r.height):
            continue
        cy = (r.y0 + r.y1) / 2
        line = [g for g in words if g.y0 <= cy <= g.y1 and r.width < 0.6 * g.size]
        right_neighbours = [g for g in line if 0 <= r.x0 - g.x1 <= 2.0 * g.size]
        if not right_neighbours:
            continue  # Arabic runs right to left: the bullet stands right of the line's first glyph
        if any(g.text == BULLET and g.x0 <= r.x1 and r.x0 <= g.x1 for g in glyphs):
            continue
        near = max(right_neighbours, key=lambda g: g.x1)
        seq += 1
        out.append(Glyph(pno, seq, "vector", -1, 0x2022, BULLET, r.x0, r.y0, r.x1, r.y1, r.x0, near.oy, near.size, 1, "vector_bullet"))
    return out


def _drop_overlapping_spaces(glyphs: list[Glyph]) -> None:
    """Two space glyphs drawn over each other on one baseline are one space (a
    typesetting artifact of the sample: the second starts inside the first).
    Spaces are taken left to right and each is compared with the spaces already
    kept on its own baseline, so lines whose baselines differ by less than a
    point (neighbouring table cells) never drop each other's spaces."""
    spaces = sorted((g for g in glyphs if g.text == " "), key=lambda g: (g.x0, g.seq))
    kept: list[Glyph] = []
    for g in spaces:
        prev = next((p for p in reversed(kept) if abs(p.oy - g.oy) <= 1.0 and p.x0 - 0.05 <= g.x0 < p.x1 - 0.05), None)
        if prev is not None:
            g.text = ""
            g.status = "drop:duplicate_space"
            g.note = f"overlaps the space glyph {prev.seq}"
            continue
        kept.append(g)


def _drop_covered_spaces(glyphs: list[Glyph], tol: float = 0.05) -> None:
    """A space glyph drawn wholly inside the box of a drawn glyph on its baseline (the glyph set after it
    was moved back over it) adds no visible gap. When another space glyph that no glyph
    covers touches it, that space alone makes the printed gap, and the covered one is dropped; a covered
    space without such a neighbour is kept, so a printed word gap is never lost. Two spaces drawn side by
    side in the open stay two spaces."""
    ink = [g for g in glyphs if g.text.strip() and not g.dropped and not g.is_zero_width]
    spaces = [g for g in glyphs if g.text == " "]

    def cover(s: Glyph) -> Glyph | None:
        return next((i for i in ink if abs(i.oy - s.oy) <= 1.0 and i.x0 - tol <= s.x0 and s.x1 <= i.x1 + tol), None)

    covered = {s.seq: cover(s) for s in spaces}
    for s in spaces:
        over = covered[s.seq]
        if over is None:
            continue
        mate = next((t for t in spaces if t is not s and t.text == " " and covered[t.seq] is None and abs(t.oy - s.oy) <= 1.0
                     and (abs(t.x1 - s.x0) <= tol or abs(s.x1 - t.x0) <= tol)), None)
        if mate is not None:
            s.text = ""
            s.status = "drop:covered_space"
            s.note = f"inside glyph {over.seq}; space glyph {mate.seq} makes the gap"


def _drop_continuations(glyphs: list[Glyph]) -> None:
    """A zero-width glyph with id -1 after a multi-character glyph is the text trace's continuation of that ligature:
    its letter is already in the ligature's text. Walking back from the continuation, the first multi-character glyph
    that holds its letter is the ligature; only marks drawn on it (e.g. a shadda) and its earlier continuations (a
    ligature of three letters, «لله», has two) may stand between them."""
    for i, g in enumerate(glyphs):
        if g.gid == -1 and g.is_zero_width and i > 0:
            raw = chr(g.raw_uni) if 0 <= g.raw_uni < 0x110000 else ""
            ligature = None
            for j in range(i - 1, -1, -1):
                cand = glyphs[j]
                if raw and len(cand.text) >= 2 and raw in cand.text[1:]:
                    ligature = cand
                    break
                if cand.status.startswith("repair:") and all(x.status == "drop:ligature_continuation" for x in glyphs[j + 1:i]):
                    ligature = cand  # a repaired glyph's text is set by its rule; its continuations carry nothing more
                    break
                if not (cand.status == "drop:ligature_continuation" or (cand.is_zero_width and cand.is_mark)):
                    break
            if ligature is not None:
                g.text = ""
                g.status = "drop:ligature_continuation"
                g.note = f"continuation of gid {ligature.gid} {ligature.text!r}"
            elif g.unresolved:
                g.note = "zero-width glyph without id"


def _compose_hamza(glyphs: list[Glyph], settings: ReaderSettings) -> None:
    """Compose a zero-width hamza-letter glyph with the alef (or lam-alef) at its position."""
    carriers = {t for texts in HAMZA_CARRIERS.values() for t in texts}
    candidates = [g for g in glyphs if not g.is_zero_width and g.text in carriers]
    for g in glyphs:
        if g.is_zero_width and g.text in HAMZA_LETTERS and not g.dropped:
            partner, best = None, None
            for b in candidates:
                if b.status == "compose" or b.text not in HAMZA_CARRIERS[g.text] or abs(b.oy - g.oy) > max(1.0, 0.3 * g.size):
                    continue
                d = abs(b.x0 - g.x0)
                if d <= settings.hamza_x_tolerance and (best is None or d < best):
                    best, partner = d, b
            if partner is not None:
                partner.text = LAM_ALEF_WITH_HAMZA[g.text] if partner.text == "لا" else g.text
                partner.status = "compose"
                partner.note = f"hamza letter from glyph {g.seq} (gid {g.gid})"
                g.text = ""
                g.status = "drop:hamza_mark"
                g.note = f"composed into glyph {partner.seq} (gid {partner.gid})"
            else:
                g.status = "unresolved:hamza_without_body"


def _drop_tails(glyphs: list[Glyph], settings: ReaderSettings) -> None:
    """A tail glyph carries no letter of its own when a head glyph touches its right edge."""
    heads = [g for g in glyphs if g.status == "repair:head"]
    for g in glyphs:
        if g.status == "repair:tail":
            touching = [h for h in heads if abs(h.oy - g.oy) < 1.0 and abs(h.x0 - g.x1) <= settings.head_tail_tolerance]
            if touching:
                g.text = ""
                g.status = "drop:tail"
                g.note = f"tail of head gid {touching[0].gid}"
            else:
                g.status = "unresolved:tail_without_head"


# ----------------------------------------------------------------------------
# Lines
# ----------------------------------------------------------------------------


@dataclass
class Line:
    page: int
    glyphs: list[Glyph]  # logical order, marks included
    text: str
    x0: float
    y0: float
    x1: float
    y1: float
    baseline: float
    size: float
    fonts: dict[str, int] = field(default_factory=dict)
    unresolved: int = 0
    gap_spaces: int = 0  # spaces inserted from geometry (no explicit space glyph)
    cell: tuple[int, int] | None = None
    tatweel_removed: int = 0

    @property
    def bold_ratio(self) -> float:
        total = sum(self.fonts.values()) or 1
        return sum(n for f, n in self.fonts.items() if "bold" in f.lower()) / total

    @property
    def xmid(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def ymid(self) -> float:
        return (self.y0 + self.y1) / 2


def _cluster_baselines(bases: list[Glyph], tol_ratio: float) -> list[list[Glyph]]:
    bases = sorted(bases, key=lambda g: g.oy)
    clusters: list[list[Glyph]] = []
    for g in bases:
        if clusters and abs(clusters[-1][-1].oy - g.oy) <= max(1.2, tol_ratio * g.size):
            clusters[-1].append(g)
        else:
            clusters.append([g])
    return clusters


def _is_word_glyph(g: Glyph) -> bool:
    t = g.text.strip()
    return bool(t) and (t[-1].isalnum() or t[-1] in COMBINING_MARKS)


def _is_digit_glyph(g: Glyph) -> bool:
    """A glyph of a left-to-right run: a digit or a Latin letter (section 5: digit and Latin runs put back in reading order)."""
    t = western_digits(g.text)
    return t != "" and all(c in DIGITS or ("A" <= c <= "Z") or ("a" <= c <= "z") for c in t)


def _closes_quote(tokens: list[Glyph | None], settings: ReaderSettings) -> bool:
    """The straight quote last in `tokens` (right-to-left order) closes a quotation: it is set against the word it
    follows (the glyph before it is no space and stands within a word gap of it). A quote opening a line, or set
    after a space or a word gap, opens one: the gap after an opening quote is side-bearing, not a word space."""
    if len(tokens) < 2 or tokens[-2] is None or tokens[-2].text == " ":
        return False
    before, quote = tokens[-2], tokens[-1]
    assert quote is not None  # the quote is a glyph: None here would already fail on quote.x1
    return before.x0 - quote.x1 <= settings.space_gap_ratio * max(before.size, quote.size)


def _line_tokens(cluster: list[Glyph], settings: ReaderSettings) -> list[Glyph | None]:
    """Right-to-left glyph order with None where a space must be inserted, then
    digit runs (optionally joined by the configured joiners) restored to reading order."""
    ordered = sorted(cluster, key=lambda g: (-g.x1, -g.x0, g.seq))
    tokens: list[Glyph | None] = []
    prev: Glyph | None = None
    for g in ordered:
        if prev is not None and g.text != " " and prev.text != " ":
            gap = prev.x0 - g.x1
            # typographic spacing around punctuation is not a word space: a space is inserted from
            # geometry only between two word glyphs (letters or digits)
            if gap > settings.space_gap_ratio * max(g.size, prev.size) and _is_word_glyph(g) and (
                    _is_word_glyph(prev) or prev.text in ":،؛.)" or (prev.text == '"' and _closes_quote(tokens, settings))):
                tokens.append(None)
        if g.text != "":
            tokens.append(g)
        prev = g
    # restore digit runs: a run is digits, with joiner characters allowed between digits
    out: list[Glyph | None] = []
    i = 0
    while i < len(tokens):
        t = tokens[i]
        if t is not None and _is_digit_glyph(t):
            j = i
            while j < len(tokens):
                u = tokens[j]
                if u is not None and _is_digit_glyph(u):
                    j += 1
                elif (u is not None and u.text in settings.digit_run_joiners and j + 1 < len(tokens)
                      and tokens[j + 1] is not None and _is_digit_glyph(cast("Glyph", tokens[j + 1]))):
                    j += 1
                else:
                    break
            out.extend(reversed(tokens[i:j]))
            i = j
        else:
            out.append(t)
            i += 1
    return out


def _mark_x(m: Glyph) -> float:
    """Where a mark stands: the middle of its outline when known (a zero-width mark is drawn away from its origin),
    else its origin (zero width) or the middle of its box."""
    if m.ink_x0 is not None and m.ink_x1 is not None:
        return (m.ink_x0 + m.ink_x1) / 2
    return m.ox if m.is_zero_width else (m.x0 + m.x1) / 2


def _with_marks(base: Glyph, marks: list[Glyph]) -> str:
    """The base glyph's text with its marks. A glyph of several Arabic letters (a ligature such as «لم» or «ين») is
    divided into equal parts right to left, one per letter in logical order, and each mark follows the letter whose
    part holds the mark's x; any other glyph takes its marks after its whole text."""
    letters = [i for i, c in enumerate(base.text) if c not in COMBINING_MARKS]
    if len(letters) < 2 or base.is_zero_width or not all("\u0600" <= base.text[i] <= "\u06ff" for i in letters):
        return base.text + "".join(m.text for m in marks)
    part = base.width / len(letters)
    after: dict[int, list[str]] = {}
    for m in marks:
        k = min(len(letters) - 1, max(0, int((base.x1 - _mark_x(m)) / part)))
        after.setdefault(k, []).append(m.text)
    out = []
    for k, i in enumerate(letters):
        end = letters[k + 1] if k + 1 < len(letters) else len(base.text)
        out.append(base.text[i:end] + "".join(after.get(k, [])))
    return base.text[:letters[0]] + "".join(out)


def _attach_marks(cluster: list[Glyph], marks: list[Glyph]) -> dict[int, list[Glyph]]:
    attached: dict[int, list[Glyph]] = {}
    for m in marks:
        best, best_d = None, None
        mx = _mark_x(m)
        letters = [b for b in cluster if b.text not in ("", " ") and any("\u0600" <= c <= "\u06ff" for c in b.text)]
        for margin in (0.0, 0.5):
            for b in letters or [b for b in cluster if b.text not in ("", " ")]:
                if b.x0 - margin * b.size <= mx <= b.x1 + margin * b.size:
                    d = abs(((b.x0 + b.x1) / 2) - mx)
                    if best is None or d < cast("float", best_d):
                        best, best_d = b, d
            if best is not None:
                break
        if best is None:
            m.status = "unresolved:mark_without_base"
            continue
        m.status = "mark"
        attached.setdefault(best.seq, []).append(m)
    return attached


def form_lines(glyphs: list[Glyph], settings: ReaderSettings | None = None, cell: tuple[int, int] | None = None) -> list[Line]:
    """Group glyphs (of one cell, or of the whole page) into lines and produce logical-order text."""
    settings = settings or ReaderSettings()
    if glyphs:
        settings = settings.for_page(glyphs[0].page)
    live = [g for g in glyphs if (not g.dropped and g.text != "") or g.status == "drop:tail"]
    bases = [g for g in live if not g.is_mark]  # silent tail glyphs stay for the gap computation
    marks = [g for g in live if g.is_mark]
    clusters = _cluster_baselines(bases, settings.baseline_tolerance_ratio)
    baselines = [sum(g.oy for g in c) / len(c) for c in clusters]
    # each mark goes to the line whose baseline is nearest to the mark's origin
    cluster_marks: dict[int, list[Glyph]] = {}
    for m in marks:
        if not baselines:
            m.status = "unresolved:mark_outside_lines"
            continue
        my = m.oy
        k = min(range(len(baselines)), key=lambda i: abs(baselines[i] - my))
        if abs(baselines[k] - my) > 1.2 * m.size:
            m.status = "unresolved:mark_outside_lines"
            continue
        cluster_marks.setdefault(k, []).append(m)
    lines: list[Line] = []
    for k, cluster in enumerate(clusters):
        attached = _attach_marks(cluster, cluster_marks.get(k, []))
        pieces: list[str] = []
        logical: list[Glyph] = []
        gap_spaces = 0
        for t in _line_tokens(cluster, settings):
            if t is None:
                pieces.append(" ")
                gap_spaces += 1
                continue
            pieces.append(_with_marks(t, attached.get(t.seq, [])))
            logical.append(t)
            logical.extend(attached.get(t.seq, []))
        text = "".join(pieces).replace("\u00a0", " ").strip()  # NBSP -> space and trimming only (section 4)
        text, tatweel_removed = strip_decorative_tatweel(text)
        fonts: dict[str, int] = {}
        for g in cluster:
            if g.text != " " and g.status != "drop:tail":  # a silent tail is not a drawn letter of the line
                fonts[g.font] = fonts.get(g.font, 0) + 1
        unresolved = sum(1 for g in logical if g.unresolved) + sum(1 for m in cluster_marks.get(k, []) if m.unresolved)
        lines.append(Line(cluster[0].page, logical, normalize_text(text), min(g.x0 for g in cluster), min(g.y0 for g in cluster),
                          max(g.x1 for g in cluster), max(g.y1 for g in cluster), baselines[k], max(g.size for g in cluster),
                          fonts, unresolved, gap_spaces, cell, tatweel_removed))
    lines.sort(key=lambda l: (l.baseline, -l.x1))
    return lines


# ----------------------------------------------------------------------------
# Rulings and table geometry
# ----------------------------------------------------------------------------


@dataclass
class Ruling:
    page: int
    orientation: str  # h | v
    pos: float  # y for horizontal, x for vertical
    start: float
    end: float
    dashed: bool
    width: float
    color: tuple


def _is_white(color) -> bool:
    return color is not None and all(c >= 0.98 for c in color)


def page_rulings(page: pymupdf.Page, min_len: float = 20.0, join_tol: float = 1.5) -> list[Ruling]:
    """Visible (non-white) straight strokes long enough to be table rulings.  A shorter stroke is a piece of a
    rule when it is collinear with an accepted rule and touches it, or touches a piece already joined to it: a
    rule drawn cell by cell keeps its piece beside a row lower than the minimum length (a one-line row)."""
    rulings: list[Ruling] = []
    short: list[Ruling] = []
    pno = cast("int", page.number) + 1
    for d in page.get_drawings():
        color = d.get("color")
        if color is None or _is_white(color):
            continue
        dashes = d.get("dashes")
        dashed = bool(dashes) and dashes.strip() not in ("[] 0", "[]0", "[ ] 0")
        width = float(d.get("width") or 0.0)
        for item in d["items"]:
            kind = item[0]
            seg = None
            if kind == "l":
                p1, p2 = item[1], item[2]
                if abs(p1.y - p2.y) < 0.6 and abs(p1.x - p2.x) > 0:
                    seg = Ruling(pno, "h", (p1.y + p2.y) / 2, min(p1.x, p2.x), max(p1.x, p2.x), dashed, width, tuple(color))
                elif abs(p1.x - p2.x) < 0.6 and abs(p1.y - p2.y) > 0:
                    seg = Ruling(pno, "v", (p1.x + p2.x) / 2, min(p1.y, p2.y), max(p1.y, p2.y), dashed, width, tuple(color))
            elif kind == "re":
                r = item[1]
                if r.height < 1.5 and r.width > r.height:
                    seg = Ruling(pno, "h", (r.y0 + r.y1) / 2, r.x0, r.x1, dashed, r.height, tuple(color))
                elif r.width < 1.5 and r.height > r.width:
                    seg = Ruling(pno, "v", (r.x0 + r.x1) / 2, r.y0, r.y1, dashed, r.width, tuple(color))
            if seg is not None:
                (rulings if seg.end - seg.start >= min_len else short).append(seg)
    joined = True
    while short and joined:  # a chain of short pieces (several one-line rows in a row) joins piece by piece
        joined = False
        for s in list(short):
            if any(a.orientation == s.orientation and abs(a.pos - s.pos) <= join_tol
                   and s.start <= a.end + 3 * join_tol and s.end >= a.start - 3 * join_tol for a in rulings):
                rulings.append(s)
                short.remove(s)
                joined = True
    return rulings


def merge_rulings(rulings: list[Ruling], tol: float = 1.5) -> list[Ruling]:
    """Merge collinear segments; a merged rule is dashed when any piece is dashed."""
    out: list[Ruling] = []
    for orient in ("h", "v"):
        segs = sorted([r for r in rulings if r.orientation == orient], key=lambda r: (r.pos, r.start))
        groups: list[list[Ruling]] = []
        for r in segs:
            if groups and abs(groups[-1][0].pos - r.pos) <= tol:
                groups[-1].append(r)
            else:
                groups.append([r])
        for grp in groups:
            grp.sort(key=lambda r: r.start)
            cur = None
            for r in grp:
                if cur is not None and r.start <= cur.end + 3 * tol:
                    cur.end = max(cur.end, r.end)
                    cur.dashed = cur.dashed or r.dashed
                else:
                    cur = Ruling(r.page, orient, grp[0].pos, r.start, r.end, r.dashed, r.width, r.color)
                    out.append(cur)
    return out


@dataclass
class Cell:
    page: int
    row: int
    col: int
    x0: float
    y0: float
    x1: float
    y1: float
    glyphs: list[Glyph] = field(default_factory=list)
    lines: list[Line] = field(default_factory=list)

    @property
    def text_lines(self) -> list[str]:
        return [l.text for l in self.lines]


@dataclass
class Row:
    page: int
    index: int
    y0: float
    y1: float
    dashed_top: bool
    cells: list[Cell]
    full_width: bool


@dataclass
class Table:
    page: int
    x0: float
    y0: float
    x1: float
    y1: float
    column_bounds: list[float]  # x positions of the vertical rules, left to right
    rows: list[Row]
    outside: list[Line] = field(default_factory=list)  # lines outside the frame (page furniture)


def segment_table(page_no: int, rulings: list[Ruling], glyphs: list[Glyph], settings: ReaderSettings | None = None,
                  min_row_height: float = 4.0) -> Table | None:
    """Build rows and cells from the rulings, assign every glyph inside the frame
    to a cell, and form lines per cell.  Columns are numbered right to left
    (column 0 is the rightmost), matching the source's reading order."""
    settings = settings or ReaderSettings()
    hs = sorted([r for r in rulings if r.orientation == "h"], key=lambda r: r.pos)
    vs = sorted([r for r in rulings if r.orientation == "v"], key=lambda r: r.pos)
    if len(hs) < 2 or len(vs) < 2:
        return None
    x0 = min(r.start for r in hs)
    x1 = max(r.end for r in hs)
    y0 = hs[0].pos
    y1 = hs[-1].pos
    col_x: list[float] = []
    for v in vs:
        if not col_x or abs(col_x[-1] - v.pos) > 2.0:
            col_x.append(v.pos)
    # the outermost vertical rules bound the table too: a narrow edge column may have horizontal pieces shorter than
    # the minimum ruling length (e.g. a «م» column of 18 pt)
    x0, x1 = min(x0, col_x[0]), max(x1, col_x[-1])
    rows: list[Row] = []
    for i in range(len(hs) - 1):
        top, bottom = hs[i], hs[i + 1]
        if bottom.pos - top.pos < min_row_height:
            continue
        inner = [x for x in col_x[1:-1] if any(abs(v.pos - x) <= 2.0 and v.start <= top.pos + 2 and v.end >= bottom.pos - 2 for v in vs)]
        bounds = [col_x[0]] + inner + [col_x[-1]]
        spans = list(itertools.pairwise(bounds))[::-1]
        cells = [Cell(page_no, len(rows), ci, cx0, top.pos, cx1, bottom.pos) for ci, (cx0, cx1) in enumerate(spans)]
        rows.append(Row(page_no, len(rows), top.pos, bottom.pos, top.dashed, cells, not inner))
    outside: list[Glyph] = []
    for g in glyphs:
        if (g.dropped or g.text == "") and g.status != "drop:tail":
            continue  # a silent tail glyph goes with its cell: form_lines measures the gap after a seen/sheen/sad/dad on it
        gx = g.ox if g.is_zero_width else (g.x0 + g.x1) / 2
        gy = g.oy
        placed = False
        if x0 - 2 <= gx <= x1 + 2 and y0 - 1 <= gy <= y1 + 1:
            for row in rows:
                if row.y0 - 0.5 <= gy <= row.y1 + 0.5:
                    for cell in row.cells:
                        if cell.x0 - 0.5 <= gx <= cell.x1 + 0.5:
                            cell.glyphs.append(g)
                            g.cell = (row.index, cell.col)
                            placed = True
                            break
                    break
        if not placed:
            outside.append(g)
    for row in rows:
        for cell in row.cells:
            cell.lines = form_lines(cell.glyphs, settings, (row.index, cell.col))
    table = Table(page_no, x0, y0, x1, y1, col_x, rows, form_lines(outside, settings))
    return table


# ----------------------------------------------------------------------------
# Rendering helpers (crops for calibration and review)
# ----------------------------------------------------------------------------


def render_crop(doc: pymupdf.Document, pno: int, rect, path, dpi: int = 300, pad: float = 2.0) -> None:
    page = doc[pno - 1]
    clip = pymupdf.Rect(rect[0] - pad, rect[1] - pad, rect[2] + pad, rect[3] + pad) & page.rect
    page.get_pixmap(dpi=dpi, clip=clip).save(str(path))


def render_page(doc: pymupdf.Document, pno: int, path, dpi: int = 150) -> None:
    doc[pno - 1].get_pixmap(dpi=dpi).save(str(path))
