#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""citation-audit: verify reference metadata against Crossref (and OpenAlex).

The tool parses a reference list (.bib / .tex / .md / .txt / optional .docx),
looks up each entry online (or from a local cache), compares the bibliographic
fields, and reports one of four verdicts:

    VERIFIED / FIELD_MISMATCH / NOT_FOUND / RETRACTED_OR_UPDATED

It never edits the input file. Outputs: Markdown report, CSV detail, JSON data.
"""

from __future__ import annotations

import argparse
import csv
import difflib
import html
import io
import json
import os
import re
import socket
import sys
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime

__version__ = "1.0.0"

# ---------------------------------------------------------------------------
# Verdicts and thresholds
# ---------------------------------------------------------------------------

VERIFIED = "VERIFIED"
FIELD_MISMATCH = "FIELD_MISMATCH"
NOT_FOUND = "NOT_FOUND"
RETRACTED_OR_UPDATED = "RETRACTED_OR_UPDATED"
NO_CACHE = "NO_CACHE"  # only possible in --offline mode when the cache key is missing

VERDICT_ORDER = [VERIFIED, FIELD_MISMATCH, NOT_FOUND, RETRACTED_OR_UPDATED]
VERDICT_LABELS = {
    VERIFIED: "字段与权威记录一致",
    FIELD_MISMATCH: "已匹配到文献，但部分字段不一致",
    NOT_FOUND: "未找到匹配记录（不等于伪造）",
    RETRACTED_OR_UPDATED: "存在撤稿、更正或更新标记",
    NO_CACHE: "离线缓存缺少记录，未核验",
}

TITLE_MATCH_THRESHOLD = 0.86   # title similarity needed to call a field match
CANDIDATE_MIN_SIMILARITY = 0.80  # search candidate must reach this to be selected
YEAR_TOLERANCE = 1             # publication year +/- 1 year
CONTAINER_FUZZY_THRESHOLD = 0.93

DEFAULT_DELAY = 0.7
DEFAULT_TIMEOUT = 20.0
CROSSREF_ROWS = 3

CROSSREF_DOI_URL = "https://api.crossref.org/works/"
CROSSREF_SEARCH_URL = "https://api.crossref.org/works"
OPENALEX_DOI_URL = "https://api.openalex.org/works/doi:"

UPDATE_SIGNAL_TYPES = {
    "retraction", "withdrawal", "expression_of_concern", "expression-of-concern",
    "correction", "erratum", "new_version", "new-version",
}
RETRACTED_TITLE_PREFIX_RE = re.compile(
    r"^\s*(?:retracted|retraction|withdrawn|withdrawal|expression of concern)\s*[:：\-–—]\s*",
    re.I,
)
TITLE_STRIP_RE = re.compile(
    r"^\s*(?:retracted|retraction|withdrawn|withdrawal|expression of concern)\s*[:：]\s*",
    re.I,
)

DOI_RE = re.compile(r"10\.\d{4,9}/[^\s\"<>]+")
DOI_VALID_RE = re.compile(r"^10\.\d{4,9}/\S+$")

NAME_PARTICLES = {
    "van", "von", "de", "der", "den", "del", "della", "di", "da", "dos", "das",
    "du", "le", "la", "bin", "ibn", "al", "el", "st", "ter", "ten", "te",
}
CONTAINER_STOPWORDS = {
    "the", "of", "and", "for", "in", "on", "to", "at", "with", "und", "de",
    "la", "le", "et", "des", "du",
}

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------

class CitationAuditError(Exception):
    """Base class for expected, user-facing failures."""


class InputError(CitationAuditError):
    """Bad arguments or unparsable input (exit code 2)."""


class NetworkError(CitationAuditError):
    """Network / API failure after retry (exit code 3)."""


class CacheError(CitationAuditError):
    """Unreadable / invalid cache file (exit code 3)."""


# ---------------------------------------------------------------------------
# Small text helpers
# ---------------------------------------------------------------------------

def utc_now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def collapse_ws(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def strip_accents(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text or "")
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch))


def strip_html(text: str) -> str:
    text = html.unescape(text or "")
    text = re.sub(r"<[^>]+>", " ", text)
    return text


_ACCENT_MAP = {
    '"': "\u0308", "'": "\u0301", "`": "\u0300", "^": "\u0302", "~": "\u0303",
    "=": "\u0304", ".": "\u0307", "u": "\u0306", "v": "\u030c", "H": "\u030b",
    "c": "\u0327", "k": "\u0328", "r": "\u030a",
}
_LATEX_SYMBOLS = {
    r"\ss": "ß", r"\SS": "SS", r"\ae": "æ", r"\AE": "Æ", r"\oe": "œ",
    r"\OE": "Œ", r"\o": "ø", r"\O": "Ø", r"\aa": "å", r"\AA": "Å",
    r"\l": "ł", r"\L": "Ł", r"\i": "i", r"\j": "j",
}
_LATEX_KEEP_ARG_RE = re.compile(
    r"\\(?:textit|textbf|textrm|textsc|texttt|textsf|textsuperscript|textsubscript|"
    r"emph|mathrm|mathbf|mathit|mathsf|mathtt|text|mbox|url)\s*\{([^{}]*)\}"
)


def _latex_accent_repl(match: re.Match) -> str:
    accent, char = match.group(1), match.group(2)
    combining = _ACCENT_MAP.get(accent)
    if combining:
        return unicodedata.normalize("NFC", char + combining)
    return char


def latex_to_text(text: str) -> str:
    """Best-effort conversion of a LaTeX fragment to readable plain text."""
    if not text:
        return ""
    s = str(text)
    s = re.sub(r"\\href\s*\{[^{}]*\}\s*\{([^{}]*)\}", r"\1", s)
    s = s.replace(r"\&", "&").replace(r"\%", "%").replace(r"\_", "_")
    s = s.replace(r"\#", "#").replace(r"\$", "$")
    s = s.replace("``", '"').replace("''", '"')
    s = re.sub(r'\\(["\'`^~=.uvHckr])\s*\{([A-Za-z])\}', _latex_accent_repl, s)
    s = re.sub(r'\\(["\'`^~=.uvHckr])\s*([A-Za-z])', _latex_accent_repl, s)
    for sym, repl in _LATEX_SYMBOLS.items():
        s = re.sub(re.escape(sym) + r"(?![A-Za-z])", repl, s)
    for _ in range(4):
        new = _LATEX_KEEP_ARG_RE.sub(lambda m: m.group(1), s)
        if new == s:
            break
        s = new
    s = re.sub(r"\\newblock\b", " ", s)
    s = re.sub(r"\\em\b", " ", s)
    s = re.sub(r"\\[A-Za-z]+\*?", " ", s)
    s = s.replace("\\\\", " ").replace("$", " ")
    s = s.replace("{", "").replace("}", "")
    s = s.replace("~", " ")
    s = s.replace("---", "-").replace("--", "-")
    return collapse_ws(s)


def clean_rich(text: str) -> str:
    return collapse_ws(strip_html(latex_to_text(str(text or ""))))


def clean_plain(text: str) -> str:
    return normalize_plain(text)


def normalize_plain(text: str) -> str:
    s = strip_accents(clean_rich(text)).lower()
    s = s.replace("&", " and ")
    s = re.sub(r"[^\w]+|_", "", s, flags=re.UNICODE)
    return s


def clean_md_inline(text: str) -> str:
    s = str(text or "")
    s = re.sub(r"!\[([^\]]*)\]\([^)]+\)", r"\1", s)
    s = re.sub(r"\[([^\]]+)\]\((https?://[^)\s]+)\)", r"\1 \2", s)
    s = s.replace("**", "").replace("__", "").replace("`", "")
    s = re.sub(r"(?<!\w)\*([^*\n]+)\*(?!\w)", r"\1", s)
    return collapse_ws(s)


def trim_doi(doi: str) -> str:
    s = (doi or "").strip()
    s = re.sub(r"^(?:https?://(?:dx\.)?doi\.org/|doi:\s*)", "", s, flags=re.I)
    s = s.rstrip(".,;:")
    while s.endswith(")") and s.count(")") > s.count("("):
        s = s[:-1].rstrip(".,;:")
    while s.endswith("]") and s.count("]") > s.count("["):
        s = s[:-1].rstrip(".,;:")
    return s


def normalize_doi(doi: str) -> str:
    return trim_doi(doi).lower()


def is_valid_doi(doi: str) -> bool:
    return bool(DOI_VALID_RE.match(trim_doi(doi)))


def extract_doi(text: str) -> str:
    m = DOI_RE.search(text or "")
    if not m:
        return ""
    return trim_doi(m.group(0))


def extract_year(text: str) -> str:
    s = str(text or "")
    m = re.search(r"(?<!\d)((?:18|19|20)\d{2})(?!\d)", s)
    return m.group(1) if m else ""


# ---------------------------------------------------------------------------
# Field normalization and comparison
# ---------------------------------------------------------------------------

def normalize_title(title: str) -> str:
    s = clean_rich(title)
    s = TITLE_STRIP_RE.sub("", s)
    s = strip_accents(s).lower()
    s = s.replace("&", " and ")
    s = re.sub(r"[^\w]+|_", " ", s, flags=re.UNICODE)
    return collapse_ws(s)


def title_similarity(a: str, b: str) -> float:
    na, nb = normalize_title(a), normalize_title(b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    seq = difflib.SequenceMatcher(None, na, nb).ratio()
    ta, tb = na.split(), nb.split()
    if ta and tb:
        sa, sb = set(ta), set(tb)
        inter = len(sa & sb)
        f1 = 2.0 * inter / (len(sa) + len(sb))
    else:
        f1 = 0.0
    return max(seq, f1)


def normalize_name(name: str) -> str:
    s = strip_accents(clean_rich(name)).lower()
    s = s.replace("-", " ").replace("'", "")
    s = re.sub(r"[^\w\s]+|_", " ", s, flags=re.UNICODE)
    return collapse_ws(s)


def surnames_match(a: str, b: str) -> bool:
    na, nb = normalize_name(a), normalize_name(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    ta, tb = na.split(), nb.split()
    if ta and tb and ta[-1] == tb[-1]:
        longer, shorter = (ta, tb) if len(ta) > len(tb) else (tb, ta)
        extra = longer[: len(longer) - len(shorter)]
        if extra and all(tok in NAME_PARTICLES for tok in extra):
            return True
    return False


def normalize_container(name: str) -> str:
    s = clean_rich(name)
    s = strip_accents(s).lower()
    s = s.replace("&", " and ")
    s = re.sub(r"[^\w\s]+|_", " ", s, flags=re.UNICODE)
    s = collapse_ws(s)
    s = re.sub(r"^the\s+", "", s)
    return s


def container_match(ref_value: str, found_value: str):
    """Return (matched, similarity, method). Handles abbreviated journal names."""
    na, nb = normalize_container(ref_value), normalize_container(found_value)
    if not na or not nb:
        return False, 0.0, "none"
    if na == nb:
        return True, 1.0, "exact"
    seq = difflib.SequenceMatcher(None, na, nb).ratio()
    ta = [t for t in na.split() if t not in CONTAINER_STOPWORDS]
    tb = [t for t in nb.split() if t not in CONTAINER_STOPWORDS]
    if ta and tb and len(ta) == len(tb):
        used = set()
        ok = True
        for t in ta:
            hit = None
            for j, u in enumerate(tb):
                if j in used:
                    continue
                if u == t or (len(t) >= 2 and len(u) >= 2 and (u.startswith(t) or t.startswith(u))):
                    hit = j
                    break
            if hit is None:
                ok = False
                break
            used.add(hit)
        if ok:
            return True, seq, "abbrev"
    if seq >= CONTAINER_FUZZY_THRESHOLD:
        return True, seq, "fuzzy"
    return False, seq, "none"


def normalize_pages(value: str) -> str:
    s = clean_rich(value).lower()
    for dash in ("\u2013", "\u2014", "\u2212", "\u2012"):
        s = s.replace(dash, "-")
    s = re.sub(r"^pp?\.?\s*", "", s)
    s = re.sub(r"\s*-\s*", "-", s)
    s = re.sub(r"-{2,}", "-", s)
    s = re.sub(r"\s+", "", s)
    return s.strip(".,;")


def _expand_page_end(start: str, end: str) -> str:
    if start.isdigit() and end.isdigit() and len(end) < len(start):
        return start[: len(start) - len(end)] + end
    return end


def pages_match(a: str, b: str) -> bool:
    na, nb = normalize_pages(a), normalize_pages(b)
    if not na or not nb:
        return False
    if na == nb:
        return True
    for x, y in ((na, nb), (nb, na)):
        if "-" in x and "-" in y:
            xs, xe = x.split("-", 1)
            ys, ye = y.split("-", 1)
            if xs == ys and xe and ye and _expand_page_end(xs, xe) == _expand_page_end(ys, ye):
                return True
    return False


# ---------------------------------------------------------------------------
# Reference parsing
# ---------------------------------------------------------------------------

def _make_reference(index, key, raw, source_type, *, title="", authors=None,
                    first_author_surname=None, year="", container="", volume="",
                    issue="", pages="", doi="", entry_type="", parse_notes=None):
    notes = list(parse_notes or [])
    doi_clean = normalize_doi(doi)
    if doi_clean and not is_valid_doi(doi_clean):
        notes.append(f"DOI 格式异常，已忽略：{doi_clean}")
        doi_clean = ""
    authors_list = [collapse_ws(a) for a in (authors or []) if collapse_ws(a)]
    if first_author_surname is None:
        first_author_surname = ""
    return {
        "id": f"ref-{index:03d}",
        "index": index,
        "key": key or f"ref-{index:03d}",
        "source_type": source_type,
        "entry_type": entry_type,
        "raw": collapse_ws(raw),
        "title": clean_rich(title),
        "authors": authors_list,
        "first_author_surname": collapse_ws(first_author_surname),
        "year": extract_year(year),
        "container": clean_rich(container),
        "volume": normalize_plain(volume) if volume else "",
        "volume_display": collapse_ws(volume),
        "issue": normalize_plain(issue) if issue else "",
        "issue_display": collapse_ws(issue),
        "pages": clean_rich(pages),
        "doi": doi_clean,
        "parse_notes": notes,
    }


def _ref_public(ref: dict) -> dict:
    return {
        "id": ref["id"],
        "key": ref["key"],
        "source_type": ref["source_type"],
        "entry_type": ref["entry_type"],
        "raw": ref["raw"],
        "title": ref["title"],
        "authors": ref["authors"],
        "first_author_surname": ref["first_author_surname"],
        "year": ref["year"],
        "container": ref["container"],
        "volume": ref["volume_display"],
        "issue": ref["issue_display"],
        "pages": ref["pages"],
        "doi": ref["doi"],
        "parse_notes": ref["parse_notes"],
    }


# --- BibTeX ----------------------------------------------------------------

def _find_bib_entry_end(text: str, open_pos: int) -> int:
    open_ch = text[open_pos]
    i = open_pos
    n = len(text)
    if open_ch == "{":
        depth = 0
        while i < n:
            c = text[i]
            if c == "\\":
                i += 2
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return i
            i += 1
        return -1
    brace = 0
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            brace += 1
        elif c == "}":
            brace = max(0, brace - 1)
        elif c == ")" and brace == 0:
            return i
        i += 1
    return -1


def _read_bib_piece(text: str, pos: int):
    n = len(text)
    while pos < n and text[pos].isspace():
        pos += 1
    if pos >= n:
        return "", pos
    ch = text[pos]
    if ch == "{":
        depth = 0
        start = pos + 1
        i = pos
        while i < n:
            c = text[i]
            if c == "\\":
                i += 2
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return text[start:i], i + 1
            i += 1
        return text[start:], n
    if ch == '"':
        depth = 0
        start = pos + 1
        i = start
        while i < n:
            c = text[i]
            if c == "\\":
                i += 2
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth = max(0, depth - 1)
            elif c == '"' and depth == 0:
                return text[start:i], i + 1
            i += 1
        return text[start:], n
    m = re.match(r"[^,\s}\)]+", text[pos:])
    if m:
        return m.group(0), pos + m.end()
    return "", pos


def _read_bib_value(text: str, pos: int):
    value, pos = _read_bib_piece(text, pos)
    n = len(text)
    while True:
        j = pos
        while j < n and text[j].isspace():
            j += 1
        if j < n and text[j] == "#":
            piece, pos = _read_bib_piece(text, j + 1)
            value += piece
        else:
            break
    return value, pos


def _parse_bib_body(body: str):
    comma = body.find(",")
    if comma < 0:
        return body.strip(), {}
    key = body[:comma].strip()
    fields = {}
    i = comma + 1
    n = len(body)
    while i < n:
        while i < n and (body[i].isspace() or body[i] == ","):
            i += 1
        if i >= n:
            break
        m = re.match(r"([A-Za-z][A-Za-z0-9_\-]*)\s*=", body[i:])
        if not m:
            nxt = body.find(",", i)
            if nxt < 0:
                break
            i = nxt + 1
            continue
        name = m.group(1).lower()
        i += m.end()
        value, i = _read_bib_value(body, i)
        fields[name] = value.strip()
    return key, fields


def _split_bib_authors(raw: str):
    parts = []
    buf = []
    depth = 0
    i = 0
    n = len(raw)
    while i < n:
        c = raw[i]
        if c == "\\" and i + 1 < n:
            buf.append(raw[i:i + 2])
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth = max(0, depth - 1)
        if depth == 0:
            m = re.match(r"\s+and\s+", raw[i:], re.I)
            if m:
                parts.append("".join(buf))
                buf = []
                i += m.end()
                continue
        buf.append(c)
        i += 1
    parts.append("".join(buf))
    return [p.strip() for p in parts if p.strip()]


def _bib_author_surname(part: str) -> str:
    p = (part or "").strip()
    if p.startswith("{") and p.endswith("}"):
        inner = p[1:-1]
        if "{" not in inner and "}" not in inner:
            return clean_rich(inner)
    txt = clean_rich(p)
    if not txt:
        return ""
    if "," in txt:
        return txt.split(",", 1)[0].strip()
    tokens = txt.split()
    return tokens[-1] if tokens else ""


def parse_bib(text: str):
    refs = []
    notes_by_key = []
    i = 0
    n = len(text)
    while i < n:
        at = text.find("@", i)
        if at < 0:
            break
        m = re.match(r"@\s*([A-Za-z]+)\s*([{(])", text[at:])
        if not m:
            i = at + 1
            continue
        entry_type = m.group(1).lower()
        open_pos = at + m.end() - 1
        end = _find_bib_entry_end(text, open_pos)
        if end < 0:
            body = text[open_pos + 1:]
            i = n
        else:
            body = text[open_pos + 1:end]
            i = end + 1
        if entry_type in ("comment", "preamble", "string"):
            continue
        key, fields = _parse_bib_body(body)
        if not key and not fields:
            continue
        notes = []
        raw_authors_field = fields.get("author", "") or fields.get("editor", "")
        raw_parts = _split_bib_authors(raw_authors_field)
        authors = [clean_rich(p) for p in raw_parts if clean_rich(p)]
        first_surname = _bib_author_surname(raw_parts[0]) if raw_parts else ""
        year = fields.get("year", "") or fields.get("date", "")
        container = (
            fields.get("journal") or fields.get("journaltitle")
            or fields.get("booktitle") or fields.get("eventtitle")
            or fields.get("series") or ""
        )
        issue = fields.get("number") or fields.get("issue") or ""
        doi = fields.get("doi", "")
        if not doi:
            url = fields.get("url", "")
            if "doi.org/" in url.lower() or DOI_RE.search(url):
                doi = extract_doi(url)
        if not fields.get("title"):
            notes.append("BibTeX 条目缺少 title")
        refs.append(_make_reference(
            len(refs) + 1, key, body, "bib",
            title=fields.get("title", ""),
            authors=authors,
            first_author_surname=first_surname,
            year=year,
            container=container,
            volume=fields.get("volume", ""),
            issue=issue,
            pages=fields.get("pages", ""),
            doi=doi,
            entry_type=entry_type,
            parse_notes=notes,
        ))
    return refs


# --- Free-text / Markdown / TeX / DOCX parsing -----------------------------

def _split_title_tail(rest: str):
    rest = (rest or "").strip()
    if not rest:
        return "", ""
    m = re.search(r"(?:[。！？]|[.?!](?=\s))", rest)
    if m:
        title = rest[:m.start()].strip(" ,;")
        tail = rest[m.end():].strip(" ,;")
        return title, tail
    if rest.endswith("."):
        return rest[:-1].strip(), ""
    return rest, ""


def _surname_from_text_authors(raw: str):
    s = clean_md_inline(raw).strip(" ,;.")
    s = re.sub(r"(?:,\s*)?\bet al\.?$", "", s, flags=re.I).strip(" ,;.")
    s = re.sub(r"(?:,\s*)?等$", "", s).strip(" ,;.")
    if not s:
        return "", []
    if ";" in s:
        parts = [p.strip() for p in s.split(";") if p.strip()]
    else:
        parts = [p.strip() for p in re.split(r"\s*(?:&|\band\b)\s*", s, flags=re.I) if p.strip()]
    first = parts[0] if parts else s
    if "," in first:
        seg = first.split(",", 1)[0].strip()
    else:
        seg = first.strip()
    tokens = [t for t in seg.split() if t]
    while len(tokens) > 1 and re.fullmatch(r"[A-Z]{1,3}\.?", tokens[-1]):
        tokens.pop()
    surname = ""
    if tokens:
        for idx, tok in enumerate(tokens[:-1]):
            if tok.lower().strip(".") in NAME_PARTICLES:
                surname = " ".join(tokens[idx:])
                break
        if not surname:
            surname = tokens[-1]
    surname = surname.strip(" ,;.")
    return surname, parts or [s]


def parse_tail(tail: str):
    t = clean_md_inline(tail).strip(" ,;.")
    if not t:
        return "", "", "", ""
    t = re.sub(r"^In:\s*", "", t, flags=re.I)
    volume = issue = pages = ""
    m = re.search(r"(?:vol\.?|volume)\s*([0-9]+[A-Za-z]?)", t, re.I)
    if m:
        volume = m.group(1)
    m = re.search(r"(?:no\.?|issue)\s*([0-9A-Za-z]+)", t, re.I)
    if m:
        issue = m.group(1)
    m = re.search(r"(?:pp?\.?)\s*([A-Za-z]?\d+\s*[-–—]\s*[A-Za-z]?\d+|[A-Za-z]?\d+)", t, re.I)
    if m:
        pages = m.group(1)
    parts = [p.strip() for p in t.split(",") if p.strip()]
    first = parts[0] if parts else t
    container = first
    m = re.match(r"^(.*?)\s+(?:vol\.?|volume)\s*\d", first, re.I)
    if m and m.group(1).strip():
        container = m.group(1).strip()
    else:
        m = re.match(r"^(.*?)\s+\d{1,4}\s*\([^)]*\)", first)
        if m and m.group(1).strip():
            container = m.group(1).strip()
    container = container.strip(' "\'“”.,;')
    if "," in container and not volume:
        container = container.split(",", 1)[0].strip()
    if not volume:
        m = re.search(r"\b(\d{1,4})\s*\(([^)]+)\)", first)
        if m and not (len(m.group(1)) == 4 and m.group(1).startswith(("19", "20"))):
            volume = m.group(1)
            if not issue:
                issue = m.group(2).strip()
    if not volume:
        m = re.search(r",\s*(\d{1,4})\s*(?:\(([^)]+)\))?\s*(?:,\s*([A-Za-z]?\d+(?:\s*[-–—]\s*[A-Za-z]?\d+)?))?", t)
        if m and not (len(m.group(1)) == 4 and m.group(1).startswith(("19", "20")) and not m.group(2)):
            volume = m.group(1)
            if m.group(2) and not issue:
                issue = m.group(2).strip()
            if m.group(3) and not pages:
                pages = m.group(3).strip()
    if not pages:
        m = re.search(r",\s*([A-Za-z]?\d+\s*[-–—]\s*[A-Za-z]?\d+)\s*(?:,|\.|$)", t)
        if m:
            pages = m.group(1).strip()
    if not pages:
        m = re.search(r"\bArticle\s+([A-Za-z]?\d+)", t, re.I)
        if m:
            pages = m.group(1)
    return container, volume, issue, pages


def parse_text_reference(text: str):
    core = clean_md_inline(text)
    doi = extract_doi(core)
    core = re.sub(r"https?://(?:dx\.)?doi\.org/\S+", " ", core, flags=re.I)
    core = re.sub(r"\bdoi:\s*10\.\d{4,9}/\S+", " ", core, flags=re.I)
    core = re.sub(r"\b10\.\d{4,9}/[^\s\"<>]+", " ", core)
    core = re.sub(r"\s+https?://\S+\s*$", " ", core)
    core = collapse_ws(core).strip(" ,;")
    if not core:
        return {"title": "", "authors": [], "first_author_surname": "", "year": "",
                "container": "", "volume": "", "issue": "", "pages": "", "doi": doi}
    year = ""
    ym = re.search(r"\((?:18|19|20)\d{2}[a-z]?\)", core)
    if ym:
        year = re.search(r"\d{4}", ym.group(0)).group(0)
    if not year:
        years = re.findall(r"(?<![\d-])(?:18|19|20)\d{2}(?![\d-])", core)
        if years:
            year = years[-1]
    tm = re.search(r"[“\"]([^“”\"]{5,400})[”\"]", core)
    if tm:
        title = tm.group(1).strip().rstrip(",").strip()
        authors_raw = core[:tm.start()].strip(" ,.;")
        tail = core[tm.end():].strip(" ,.;")
    else:
        am = re.match(r"^(?P<authors>.{2,240}?)[.\s]*\((?P<year>(?:18|19|20)\d{2})[a-z]?\)\.?\s*(?P<rest>.+)$", core)
        if am:
            authors_raw = am.group("authors").strip(" ,;.")
            if not year:
                year = am.group("year")
            title, tail = _split_title_tail(am.group("rest"))
        else:
            segs = [s.strip() for s in re.split(r"(?<=[.!?。！？])\s+", core) if s.strip()]
            if len(segs) >= 3:
                authors_raw = segs[0].strip(" ,;")
                title = segs[1].strip(" ,;")
                tail = " ".join(segs[2:]).strip()
            elif len(segs) == 2:
                authors_raw = segs[0].strip(" ,;")
                title = segs[1].strip(" ,;")
                tail = ""
            else:
                authors_raw = ""
                title = core.strip(" ,;")
                tail = ""
    if title.endswith(".") and not title.endswith(".."):
        title = title[:-1].strip()
    first_surname, authors = _surname_from_text_authors(authors_raw) if authors_raw else ("", [])
    container, volume, issue, pages = parse_tail(tail)
    return {
        "title": title,
        "authors": authors,
        "first_author_surname": first_surname,
        "year": year,
        "container": container,
        "volume": volume,
        "issue": issue,
        "pages": pages,
        "doi": doi,
    }


def _build_text_reference(num, text, index, source_type):
    parsed = parse_text_reference(text)
    key = f"[{num}]" if num is not None else f"ref-{index:03d}"
    return _make_reference(
        index, key, text, source_type,
        title=parsed["title"],
        authors=parsed["authors"],
        first_author_surname=parsed["first_author_surname"],
        year=parsed["year"],
        container=parsed["container"],
        volume=parsed["volume"],
        issue=parsed["issue"],
        pages=parsed["pages"],
        doi=parsed["doi"],
    )


_NUMBERED_RE = re.compile(r"^\s*(?:[-*+]\s+)?(?:\[\s*(\d+)\s*\]|(\d+)\s*[.)、]\s+|\u3010\s*(\d+)\s*\u3011\s*)(.*)$")


def _strip_leading_bold(line: str) -> str:
    return re.sub(r"^\s*(?:\*\*|__)(.*?)(?:\*\*|__)", r"\1", line)


def parse_numbered_text(text: str, source_type: str = "md"):
    entries = []
    cur = None
    for raw_line in (text or "").splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            if cur is not None:
                entries.append(cur)
                cur = None
            continue
        line2 = _strip_leading_bold(line)
        if line2.lstrip().startswith("#"):
            if cur is not None:
                entries.append(cur)
                cur = None
            continue
        m = _NUMBERED_RE.match(line2)
        if m:
            if cur is not None:
                entries.append(cur)
            num = m.group(1) or m.group(2) or m.group(3)
            cur = {"num": num, "text": m.group(4).strip()}
        elif cur is not None:
            cur["text"] = (cur["text"] + " " + line.strip()).strip()
    if cur is not None:
        entries.append(cur)

    if not entries:
        paras = [p.strip() for p in re.split(r"\n\s*\n", text or "") if p.strip()]
        skip = {"references", "reference", "bibliography", "参考文献"}
        for p in paras:
            if p.lstrip().startswith("#"):
                continue
            if p.strip().lower().strip("# ") in skip:
                continue
            entries.append({"num": None, "text": collapse_ws(p)})

    refs = []
    for ent in entries:
        txt = clean_md_inline(ent["text"])
        if not txt:
            continue
        refs.append(_build_text_reference(ent.get("num"), txt, len(refs) + 1, source_type))
    return refs


def parse_numbered_paragraphs(paragraphs, source_type: str = "docx"):
    entries = []
    cur = None
    for para in paragraphs:
        line = para.strip()
        if not line:
            continue
        m = _NUMBERED_RE.match(_strip_leading_bold(line))
        if m:
            if cur is not None:
                entries.append(cur)
            num = m.group(1) or m.group(2) or m.group(3)
            cur = {"num": num, "text": m.group(4).strip()}
        elif cur is not None:
            cur["text"] = (cur["text"] + " " + line).strip()
        else:
            entries.append({"num": None, "text": line})
    if cur is not None:
        entries.append(cur)
    refs = []
    skip = {"references", "reference", "bibliography", "参考文献"}
    for ent in entries:
        txt = clean_md_inline(ent["text"])
        if not txt or txt.strip().lower() in skip:
            continue
        refs.append(_build_text_reference(ent.get("num"), txt, len(refs) + 1, source_type))
    return refs


def parse_tex(text: str):
    refs = []
    pattern = re.compile(r"\\bibitem\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")
    matches = list(pattern.finditer(text or ""))
    for i, m in enumerate(matches):
        start = m.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        block = text[start:end]
        for stopper in (r"\end{thebibliography}", r"\end{document}"):
            pos = block.find(stopper)
            if pos >= 0:
                block = block[:pos]
        block = re.sub(r"\\newblock\b", " ", block)
        plain = latex_to_text(block)
        key = m.group(1).strip()
        ref = _build_text_reference(None, plain, len(refs) + 1, "tex")
        if key:
            ref["key"] = key
        ref["raw"] = collapse_ws(plain)
        refs.append(ref)
    return refs


def parse_docx_file(path: str):
    try:
        import docx  # type: ignore
    except ImportError:
        raise InputError(
            "未安装 python-docx，无法解析 .docx。请先执行 `pip install python-docx`，"
            "或用 Word/WPS 将文献列表另存为 Markdown（.md）/纯文本（.txt）后重试。"
        )
    try:
        document = docx.Document(path)
    except Exception as exc:  # noqa: BLE001 - surface library error clearly
        raise InputError(f"无法读取 .docx 文件 {path}：{exc}")
    paragraphs = [p.text for p in document.paragraphs if p.text and p.text.strip()]
    if not paragraphs:
        raise InputError("该 .docx 文件中没有可读段落。")
    return parse_numbered_paragraphs(paragraphs, "docx")


def read_text_file(path: str) -> str:
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        raise InputError(f"无法读取输入文件 {path}：{exc}")
    for enc in ("utf-8-sig", "gb18030"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    raise InputError(f"无法解码输入文件 {path}（已尝试 UTF-8 与 GB18030），请转为 UTF-8 后重试。")


def detect_format(path: str) -> str:
    ext = os.path.splitext(path)[1].lower()
    by_ext = {
        ".bib": "bib", ".bibtex": "bib", ".tex": "tex", ".latex": "tex",
        ".md": "md", ".markdown": "md", ".txt": "txt", ".docx": "docx",
    }
    if ext in by_ext:
        return by_ext[ext]
    sample = ""
    try:
        with open(path, "rb") as fh:
            sample = fh.read(8192).decode("utf-8", "ignore")
    except OSError:
        pass
    if re.search(r"(?m)^\s*@\w+\s*[{(]", sample):
        return "bib"
    if r"\bibitem" in sample:
        return "tex"
    return "md"


def parse_input(path: str, fmt: str):
    if not os.path.exists(path):
        raise InputError(f"输入文件不存在：{path}")
    if os.path.isdir(path):
        raise InputError(f"--input 需要文件而不是目录：{path}")
    fmt = (fmt or "auto").lower()
    if fmt == "auto":
        fmt = detect_format(path)
    if fmt == "docx":
        refs = parse_docx_file(path)
        if not refs:
            raise InputError("未能从 .docx 中解析出参考文献段落。")
        return refs, "docx"
    text = read_text_file(path)
    if fmt == "bib":
        refs = parse_bib(text)
    elif fmt in ("md", "txt"):
        refs = parse_numbered_text(text, fmt)
    elif fmt == "tex":
        refs = parse_tex(text)
    else:
        raise InputError(f"不支持的格式：{fmt}")
    if not refs:
        raise InputError(
            f"未能从 {path} 解析出任何参考文献（按格式 {fmt}）。"
            "请检查文件内容，或用 --format 明确指定 bib/md/txt/tex。"
        )
    return refs, fmt


# ---------------------------------------------------------------------------
# Crossref / OpenAlex record normalization
# ---------------------------------------------------------------------------

def _crossref_year(msg: dict) -> str:
    for key in ("issued", "published-print", "published-online", "published", "created"):
        block = msg.get(key) or {}
        if not isinstance(block, dict):
            continue
        parts = block.get("date-parts") or []
        if parts and parts[0] and parts[0][0]:
            try:
                return str(int(parts[0][0]))
            except (TypeError, ValueError):
                return str(parts[0][0])
    return ""


def _normalize_update_list(raw) -> list:
    out = []
    for item in raw or []:
        if not isinstance(item, dict):
            continue
        utype = (item.get("update-type") or item.get("type") or "").strip().lower()
        out.append({
            "type": utype,
            "doi": trim_doi(item.get("DOI") or item.get("doi") or ""),
            "label": collapse_ws(str(item.get("label") or "")),
        })
    return out


def normalize_crossref_work(msg: dict) -> dict:
    msg = msg or {}
    title_raw = msg.get("title") or []
    if isinstance(title_raw, list):
        title = clean_rich(title_raw[0]) if title_raw else ""
    else:
        title = clean_rich(title_raw)

    author_entries = []
    for item in msg.get("author") or []:
        if not isinstance(item, dict):
            continue
        family = collapse_ws(strip_html(str(item.get("family") or "")))
        given = collapse_ws(strip_html(str(item.get("given") or "")))
        org = collapse_ws(strip_html(str(item.get("name") or "")))
        surname = family or org
        display = " ".join(x for x in (given, family) if x) if family else org
        if not display:
            continue
        author_entries.append({
            "surname": surname,
            "display": display,
            "sequence": str(item.get("sequence") or "").lower(),
        })
    first_entry = next((e for e in author_entries if e["sequence"] == "first"),
                       author_entries[0] if author_entries else None)

    container_raw = msg.get("container-title") or []
    if isinstance(container_raw, list):
        container = clean_rich(container_raw[0]) if container_raw else ""
    else:
        container = clean_rich(container_raw)
    if not container:
        event = msg.get("event") or {}
        container = clean_rich(str(event.get("name") or "")) if isinstance(event, dict) else ""

    volume = collapse_ws(str(msg.get("volume") or ""))
    issue = collapse_ws(str(msg.get("issue") or ""))
    pages = collapse_ws(str(msg.get("page") or "")) or collapse_ws(str(msg.get("article-number") or ""))

    return {
        "source": "crossref",
        "doi": trim_doi(str(msg.get("DOI") or "")),
        "title": title,
        "authors": [e["display"] for e in author_entries],
        "first_author_surname": first_entry["surname"] if first_entry else "",
        "year": _crossref_year(msg),
        "container": container,
        "volume": volume,
        "issue": issue,
        "pages": pages,
        "type": str(msg.get("type") or "").strip().lower(),
        "updated_by": _normalize_update_list(msg.get("updated-by")),
        "update_to": _normalize_update_list(msg.get("update-to")),
        "relation": msg.get("relation") if isinstance(msg.get("relation"), dict) else {},
    }


def _public_work(work: dict) -> dict:
    return {
        "doi": work.get("doi", ""),
        "title": work.get("title", ""),
        "authors": work.get("authors", []),
        "first_author_surname": work.get("first_author_surname", ""),
        "year": work.get("year", ""),
        "container": work.get("container", ""),
        "volume": work.get("volume", ""),
        "issue": work.get("issue", ""),
        "pages": work.get("pages", ""),
        "type": work.get("type", ""),
    }


def crossref_retraction_signals(work: dict) -> list:
    signals = []

    def add(text):
        if text not in signals:
            signals.append(text)

    wtype = (work.get("type") or "").lower()
    if wtype in UPDATE_SIGNAL_TYPES:
        add(f"Crossref type={wtype}")
    title = work.get("title") or ""
    if RETRACTED_TITLE_PREFIX_RE.match(title):
        add("Crossref 标题带撤稿/关注声明前缀")
    for item in work.get("updated_by") or []:
        utype = (item.get("type") or "").lower()
        if utype in UPDATE_SIGNAL_TYPES or re.search(r"retract|withdraw|concern|correct|errat", utype):
            doi_part = f" → {item.get('doi')}" if item.get("doi") else ""
            add(f"Crossref updated-by: {utype or 'update'}{doi_part}")
    for item in work.get("update_to") or []:
        utype = (item.get("type") or "").lower()
        if utype in UPDATE_SIGNAL_TYPES or re.search(r"retract|withdraw|concern|correct|errat", utype):
            doi_part = f" → {item.get('doi')}" if item.get("doi") else ""
            add(f"Crossref update-to: {utype or 'update'}{doi_part}")
    relation = work.get("relation") or {}
    if isinstance(relation, dict):
        for key, values in relation.items():
            if re.search(r"retract|withdraw|concern|correct|errat", str(key), re.I):
                ids = ""
                if isinstance(values, list):
                    ids = ", ".join(str(v.get("id")) for v in values if isinstance(v, dict) and v.get("id"))
                add(f"Crossref relation {key}" + (f" → {ids}" if ids else ""))
    return signals


def build_bibliographic_query(ref: dict) -> str:
    parts = []
    if ref.get("title"):
        parts.append(ref["title"])
    if ref.get("first_author_surname"):
        parts.append(ref["first_author_surname"])
    if ref.get("year"):
        parts.append(ref["year"])
    if ref.get("container"):
        parts.append(ref["container"])
    return collapse_ws(" ".join(parts))


# ---------------------------------------------------------------------------
# Cache and network
# ---------------------------------------------------------------------------

class Cache:
    SCHEMA = "citation-audit-cache/1"

    def __init__(self, path=None):
        self.path = path
        self.entries = {}
        self.dirty = False
        if path and os.path.exists(path):
            self.load()

    def load(self):
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise CacheError(f"无法读取缓存文件 {self.path}：{exc}")
        if not isinstance(data, dict) or not isinstance(data.get("entries", {}), dict):
            raise CacheError(f"缓存文件格式不正确（需要 schema={self.SCHEMA} 且含 entries 对象）：{self.path}")
        self.entries = dict(data.get("entries") or {})

    def get(self, key: str):
        return self.entries.get(key)

    def put(self, key: str, value: dict):
        self.entries[key] = value
        self.dirty = True

    def save(self):
        if not self.path:
            return
        if not self.dirty and os.path.exists(self.path):
            return
        data = {"schema": self.SCHEMA, "updated_at": utc_now_iso(), "entries": self.entries}
        parent = os.path.dirname(os.path.abspath(self.path))
        if parent:
            os.makedirs(parent, exist_ok=True)
        tmp = self.path + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=2)
            fh.write("\n")
        os.replace(tmp, self.path)
        self.dirty = False


class NetworkClient:
    """Thin urllib JSON client with polite-pool headers and simple throttling."""

    def __init__(self, mailto="", delay=DEFAULT_DELAY, timeout=DEFAULT_TIMEOUT, max_retries=1):
        self.mailto = (mailto or "").strip()
        self.delay = max(0.0, float(delay))
        self.timeout = float(timeout)
        self.max_retries = int(max_retries)
        self._last_request = 0.0
        self.request_count = 0
        ua = f"citation-audit/{__version__}"
        if self.mailto:
            ua += f" (mailto:{self.mailto})"
        self.user_agent = ua

    def _throttle(self):
        if self._last_request > 0 and self.delay > 0:
            wait = self.delay - (time.monotonic() - self._last_request)
            if wait > 0:
                time.sleep(wait)
        self._last_request = time.monotonic()

    def get_json(self, url: str, params=None):
        full_url = url
        if params:
            query = dict(params)
            if self.mailto and "mailto" not in query:
                query["mailto"] = self.mailto
            sep = "&" if "?" in url else "?"
            full_url = url + sep + urllib.parse.urlencode(query)
        last_err = None
        attempts = self.max_retries + 1
        for attempt in range(attempts):
            self._throttle()
            self.request_count += 1
            req = urllib.request.Request(full_url, headers={
                "User-Agent": self.user_agent,
                "Accept": "application/json",
            })
            try:
                with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                    raw = resp.read()
                    status = getattr(resp, "status", 200)
                try:
                    return status, json.loads(raw.decode("utf-8"))
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    last_err = f"响应不是有效 JSON：{exc}"
            except urllib.error.HTTPError as exc:
                try:
                    if exc.code == 404:
                        return 404, None
                    detail = ""
                    try:
                        detail = exc.read().decode("utf-8", "replace")[:200]
                    except Exception:  # noqa: BLE001
                        detail = ""
                    last_err = f"HTTP {exc.code} {exc.reason}" + (f"：{detail}" if detail else "")
                    if exc.code not in RETRYABLE_STATUS:
                        break
                finally:
                    try:
                        exc.close()
                    except Exception:  # noqa: BLE001
                        pass
            except (urllib.error.URLError, TimeoutError, socket.timeout, OSError) as exc:
                last_err = f"{type(exc).__name__}: {exc}"
            if attempt < attempts - 1:
                continue
        raise NetworkError(f"请求失败（已重试 {self.max_retries} 次）：{full_url} → {last_err}")


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------

def compare_fields(ref: dict, work: dict):
    comparisons = []
    mismatches = []

    def skip(field, label, found_value, note="原文未提供/未解析，未比对"):
        comparisons.append({
            "field": field, "label": label, "status": "skipped",
            "reference": "", "found": found_value or "", "note": note,
        })

    def record(field, label, ref_val, found_val, ok, similarity=None,
               note=None, suggestion=None):
        item = {
            "field": field, "label": label,
            "status": "match" if ok else "mismatch",
            "reference": ref_val, "found": found_val,
        }
        if similarity is not None:
            item["similarity"] = round(float(similarity), 4)
        if note:
            item["note"] = note
        comparisons.append(item)
        if not ok:
            mismatches.append({
                "field": field, "label": label, "reference": ref_val, "found": found_val,
                "suggestion": suggestion or f"{label}：原文「{ref_val}」，Crossref 为「{found_val or '未记录'}」，请人工核对。",
            })

    # Title
    if ref.get("title"):
        found = work.get("title") or ""
        if found:
            sim = title_similarity(ref["title"], found)
            if sim >= TITLE_MATCH_THRESHOLD:
                record("title", "标题", ref["title"], found, True, similarity=sim)
            else:
                record("title", "标题", ref["title"], found, False, similarity=sim,
                       suggestion=f"标题：原文题名与 Crossref 记录相似度仅 {sim:.2f}，"
                                  f"Crossref 题名为「{found}」；请人工确认是否同一文献或题名有误。")
        else:
            record("title", "标题", ref["title"], "", False, similarity=0.0,
                   note="Crossref 记录缺少标题",
                   suggestion="Crossref 记录缺少标题，无法确认题名，请人工核查。")
    else:
        skip("title", "标题", work.get("title", ""))

    # First author surname
    if ref.get("first_author_surname"):
        found = work.get("first_author_surname") or ""
        if found:
            ok = surnames_match(ref["first_author_surname"], found)
            record("first_author", "第一作者", ref["first_author_surname"], found, ok,
                   suggestion=f"第一作者：原文「{ref['first_author_surname']}」，Crossref 为「{found}」；"
                              "请核对作者顺序或姓氏拼写。")
        else:
            record("first_author", "第一作者", ref["first_author_surname"], "", False,
                   note="Crossref 记录缺少作者",
                   suggestion="Crossref 记录缺少作者信息，无法确认第一作者，请人工核查。")
    else:
        skip("first_author", "第一作者", work.get("first_author_surname", ""))

    # Year (+/- tolerance)
    if ref.get("year"):
        found = work.get("year") or ""
        if found:
            try:
                diff = abs(int(ref["year"]) - int(found))
            except ValueError:
                diff = 9999
            ok = diff <= YEAR_TOLERANCE
            record("year", "年份", ref["year"], found, ok,
                   note=f"差值 {diff} 年（容差 ±{YEAR_TOLERANCE} 年）",
                   suggestion=f"年份：原文「{ref['year']}」，Crossref 为「{found}」"
                              f"（容差 ±{YEAR_TOLERANCE} 年）；请核对是否笔误或 online/print 年份差异。")
        else:
            record("year", "年份", ref["year"], "", False, note="Crossref 记录缺少年份",
                   suggestion="Crossref 记录缺少年份，无法确认，请人工核查。")
    else:
        skip("year", "年份", work.get("year", ""))

    # Journal / conference container
    if ref.get("container"):
        found = work.get("container") or ""
        if found:
            ok, sim, method = container_match(ref["container"], found)
            note = "按期刊缩写/全称前缀规则匹配" if ok and method == "abbrev" else None
            record("container", "期刊/会议", ref["container"], found, ok,
                   similarity=sim, note=note,
                   suggestion=f"期刊/会议：原文「{ref['container']}」，Crossref 为「{found}」；"
                              "请确认是否刊名缩写、会议全称差异或引错刊物。")
        else:
            record("container", "期刊/会议", ref["container"], "", False,
                   note="Crossref 记录缺少期刊/会议字段",
                   suggestion="Crossref 记录缺少期刊/会议字段，无法确认，请人工核查。")
    else:
        skip("container", "期刊/会议", work.get("container", ""))

    # Volume, issue, pages: compare only when present in the reference
    work_volume = work.get("volume") or ""
    for field, label in (("volume", "卷"), ("issue", "期"), ("pages", "页码")):
        ref_val = ref.get(field) or ""
        found = work.get(field) or ""
        if not ref_val:
            skip(field, label, found)
            continue
        if not found:
            record(field, label, ref_val, "", False, note="Crossref 记录缺少该字段",
                   suggestion=f"{label}：原文「{ref_val}」，Crossref 记录未提供该字段，请人工核对。")
            continue
        if field == "pages":
            ok = pages_match(ref_val, found)
        else:
            ok = normalize_plain(ref_val) == normalize_plain(found)
        record(field, label, ref_val, found, ok,
               suggestion=f"{label}：原文「{ref_val}」，Crossref 为「{found}」，请核对。")

    return comparisons, mismatches


class Verifier:
    def __init__(self, offline=False, cache=None, client=None, refresh_cache=False,
                 check_openalex=True):
        self.offline = bool(offline)
        self.cache = cache if cache is not None else Cache(None)
        self.client = client
        self.refresh_cache = bool(refresh_cache)
        self.check_openalex = bool(check_openalex)

    # -- cache keys ---------------------------------------------------------
    @staticmethod
    def _key_doi(doi: str) -> str:
        return "crossref:doi:" + normalize_doi(doi)

    @staticmethod
    def _key_search(query: str) -> str:
        return "crossref:search:" + collapse_ws(query).lower()

    @staticmethod
    def _key_openalex(doi: str) -> str:
        return "openalex:doi:" + normalize_doi(doi)

    # -- primary sources ----------------------------------------------------
    def fetch_crossref_work(self, doi: str):
        key = self._key_doi(doi)
        if self.offline or not self.refresh_cache:
            cached = self.cache.get(key)
            if cached is not None:
                return {**cached, "cache_hit": True}
        if self.offline:
            return None
        doi_clean = trim_doi(doi)
        url = CROSSREF_DOI_URL + urllib.parse.quote(doi_clean, safe="/-._~()")
        status, body = self.client.get_json(url)
        if status == 404:
            record = {"fetched_at": utc_now_iso(), "status": 404, "work": None}
        else:
            if not isinstance(body, dict) or not isinstance(body.get("message"), dict):
                raise NetworkError(f"Crossref DOI 响应格式异常：{doi_clean}")
            record = {
                "fetched_at": utc_now_iso(),
                "status": 200,
                "work": normalize_crossref_work(body["message"]),
            }
        self.cache.put(key, record)
        return {**record, "cache_hit": False}

    def fetch_crossref_search(self, query: str):
        key = self._key_search(query)
        if self.offline or not self.refresh_cache:
            cached = self.cache.get(key)
            if cached is not None:
                return {**cached, "cache_hit": True}
        if self.offline:
            return None
        status, body = self.client.get_json(CROSSREF_SEARCH_URL, params={
            "query.bibliographic": query,
            "rows": CROSSREF_ROWS,
        })
        if status != 200 or not isinstance(body, dict) or not isinstance(body.get("message"), dict):
            raise NetworkError("Crossref 检索响应格式异常")
        items = body["message"].get("items") or []
        works = [normalize_crossref_work(item) for item in items[:CROSSREF_ROWS] if isinstance(item, dict)]
        record = {
            "fetched_at": utc_now_iso(),
            "status": 200,
            "query": query,
            "works": works,
        }
        self.cache.put(key, record)
        return {**record, "cache_hit": False}

    def fetch_openalex_flag(self, doi: str):
        key = self._key_openalex(doi)
        if self.offline or not self.refresh_cache:
            cached = self.cache.get(key)
            if cached is not None:
                return {**cached, "cache_hit": True}
        if self.offline:
            return None
        doi_clean = trim_doi(doi)
        url = OPENALEX_DOI_URL + urllib.parse.quote(doi_clean, safe="/-._~()")
        try:
            status, body = self.client.get_json(url)
        except NetworkError as exc:
            # Supplementary check only: never fail the whole audit on OpenAlex.
            return {"fetched_at": utc_now_iso(), "status": None, "is_retracted": None,
                    "error": str(exc), "cache_hit": False}
        if status == 404 or not isinstance(body, dict):
            record = {"fetched_at": utc_now_iso(), "status": status, "is_retracted": None}
        else:
            value = body.get("is_retracted")
            record = {
                "fetched_at": utc_now_iso(),
                "status": 200,
                "is_retracted": bool(value) if value is not None else None,
            }
        self.cache.put(key, record)
        return {**record, "cache_hit": False}

    # -- result builders ----------------------------------------------------
    def _base_result(self, ref: dict, status: str, *, basis, suggestions=None,
                     match_method="none", work=None, comparisons=None, mismatches=None,
                     title_sim=None, retraction=None, search_candidates=None):
        return {
            "index": ref["index"],
            "id": ref["id"],
            "key": ref["key"],
            "source_type": ref["source_type"],
            "status": status,
            "match_method": match_method,
            "matched_doi": work.get("doi", "") if work else None,
            "matched_work": _public_work(work) if work else None,
            "title_similarity": round(float(title_sim), 4) if title_sim is not None else None,
            "fields": comparisons or [],
            "mismatched_fields": [m["field"] for m in (mismatches or [])],
            "mismatched_labels": [m["label"] for m in (mismatches or [])],
            "mismatch_details": mismatches or [],
            "retraction": retraction or {
                "flagged": False, "signals": [], "openalex_checked": False,
                "openalex_is_retracted": None,
            },
            "basis": "；".join(p for p in basis if p),
            "suggestions": suggestions or [],
            "search_candidates": search_candidates or [],
            "reference": _ref_public(ref),
        }

    @staticmethod
    def _candidate_summary(scored):
        out = []
        for sim, work in scored[:3]:
            out.append({
                "doi": work.get("doi", ""),
                "title": work.get("title", ""),
                "year": work.get("year", ""),
                "first_author_surname": work.get("first_author_surname", ""),
                "title_similarity": round(float(sim), 4),
            })
        return out

    def _not_found(self, ref, basis, match_method, *, doi_404=False, scored=None):
        suggestions = []
        if doi_404:
            suggestions.append(
                "Crossref 未收录该 DOI：请核对 DOI 是否抄写有误；"
                "若条目来自 AI 生成或二手转载，请回溯原文核实该文献是否存在。"
            )
        else:
            suggestions.append(
                "Crossref 题名检索未找到足够相似的记录：请核对题名、作者、年份、期刊，"
                "或补充 DOI 后重试；未能核验不等于伪造。"
            )
            if scored:
                sim, work = scored[0]
                suggestions.append(
                    f"最高候选仅供参考（需人工确认，标题相似度 {sim:.2f}）："
                    f"{work.get('title', '')} — DOI {work.get('doi', '') or '无'}"
                )
        return self._base_result(
            ref, NOT_FOUND, basis=basis, suggestions=suggestions,
            match_method=match_method,
            search_candidates=self._candidate_summary(scored) if scored else None,
        )

    def _no_cache(self, ref, basis):
        return self._base_result(
            ref, NO_CACHE, basis=basis,
            suggestions=["离线缓存中没有此条目的查询记录；请联网运行（可加 --cache 保存缓存）后重试。"],
            match_method="none",
        )

    # -- main per-reference flow -------------------------------------------
    def verify(self, ref: dict) -> dict:
        basis = []
        notes = []
        work = None
        match_method = "none"
        cache_used = False
        candidate_sim = None

        if ref.get("doi"):
            rec = self.fetch_crossref_work(ref["doi"])
            if rec is None:
                return self._no_cache(ref, [f"离线缓存缺少 {self._key_doi(ref['doi'])}"])
            cache_used = bool(rec.get("cache_hit"))
            if rec.get("status") == 404:
                prefix = "缓存记录：" if cache_used else ""
                basis.append(f"{prefix}Crossref /works/{ref['doi']} 返回 404，DOI 未注册或不可解析")
                return self._not_found(ref, basis, "doi", doi_404=True)
            work = rec.get("work")
            if not isinstance(work, dict):
                return self._no_cache(ref, [f"离线缓存条目损坏：{self._key_doi(ref['doi'])}"])
            match_method = "doi"
            prefix = "命中缓存；" if cache_used else ""
            basis.append(f"{prefix}Crossref DOI 命中 {work.get('doi') or ref['doi']}")
        else:
            query = build_bibliographic_query(ref)
            if not ref.get("title"):
                basis.append("未提供 DOI，且未解析出题名，无法可靠检索")
                return self._not_found(ref, basis, "none")
            rec = self.fetch_crossref_search(query)
            if rec is None:
                return self._no_cache(ref, [f"离线缓存缺少 {self._key_search(query)}"])
            cache_used = bool(rec.get("cache_hit"))
            candidates = rec.get("works") or []
            scored = []
            for idx, cand in enumerate(candidates):
                sim = title_similarity(ref["title"], cand.get("title") or "")
                scored.append((sim, -idx, cand))
            scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
            scored = [(s, w) for s, _, w in scored]
            prefix = "缓存记录：" if cache_used else ""
            if scored and scored[0][0] >= CANDIDATE_MIN_SIMILARITY:
                candidate_sim, work = scored[0]
                match_method = "search"
                basis.append(
                    f"{prefix}Crossref 题名检索命中候选 1/{len(candidates)}：{work.get('doi')}"
                    f"（标题相似度 {candidate_sim:.2f}）"
                )
            else:
                best = scored[0][0] if scored else 0.0
                basis.append(
                    f"{prefix}Crossref 题名检索 {len(candidates)} 个候选，最高标题相似度 "
                    f"{best:.2f} < 候选阈值 {CANDIDATE_MIN_SIMILARITY:.2f}"
                )
                return self._not_found(ref, basis, "search", scored=scored)

        # Retraction / update check
        retraction = {
            "flagged": False, "signals": [],
            "openalex_checked": False, "openalex_is_retracted": None,
        }
        signals = crossref_retraction_signals(work)
        doi_for_openalex = work.get("doi") or ref.get("doi") or ""
        if signals:
            retraction["flagged"] = True
            retraction["signals"] = signals
        elif self.check_openalex and doi_for_openalex:
            oa = self.fetch_openalex_flag(doi_for_openalex)
            if oa is None:
                notes.append("离线缓存未包含 OpenAlex 撤稿标记，未做二次核查")
            elif oa.get("error"):
                notes.append("OpenAlex 查询失败，未做二次核查")
            elif oa.get("status") == 200:
                retraction["openalex_checked"] = True
                retraction["openalex_is_retracted"] = bool(oa.get("is_retracted"))
                if oa.get("is_retracted"):
                    retraction["flagged"] = True
                    retraction["signals"].append("OpenAlex is_retracted=true")
            else:
                notes.append(f"OpenAlex 无此 DOI 记录（HTTP {oa.get('status')}），未做二次核查")
        elif not self.check_openalex:
            notes.append("已关闭 OpenAlex 二次核查（--no-openalex）")

        # Field comparison
        comparisons, mismatches = compare_fields(ref, work)
        title_sim = candidate_sim
        for item in comparisons:
            if item["field"] == "title" and "similarity" in item:
                title_sim = item["similarity"]
        matched_labels = [c["label"] for c in comparisons if c["status"] == "match"]
        mismatch_labels = [c["label"] for c in comparisons if c["status"] == "mismatch"]
        skipped_labels = [c["label"] for c in comparisons if c["status"] == "skipped"]
        if title_sim is not None:
            basis.append(f"标题相似度 {title_sim:.2f}（阈值 {TITLE_MATCH_THRESHOLD:.2f}）")
        if mismatch_labels:
            basis.append("不一致字段：" + "、".join(mismatch_labels))
        if matched_labels:
            basis.append("一致字段：" + "、".join(matched_labels))
        if skipped_labels:
            basis.append("未比对字段：" + "、".join(skipped_labels))
        if retraction["flagged"]:
            basis.append("撤稿/更新信号：" + "；".join(retraction["signals"]))
        basis.extend(notes)

        if retraction["flagged"]:
            status = RETRACTED_OR_UPDATED
        elif mismatches:
            status = FIELD_MISMATCH
        else:
            status = VERIFIED

        suggestions = []
        if retraction["flagged"]:
            suggestions.append(
                "检测到撤稿或更新记录（" + "；".join(retraction["signals"]) +
                "）：请核实该文献是否仍适合引用，并考虑引用撤稿声明、更正版或替换为可靠文献。"
            )
        for item in mismatches:
            suggestions.append(item["suggestion"])

        return self._base_result(
            ref, status, basis=basis, suggestions=suggestions,
            match_method=match_method, work=work, comparisons=comparisons,
            mismatches=mismatches, title_sim=title_sim, retraction=retraction,
            search_candidates=None,
        )


# ---------------------------------------------------------------------------
# Reporting
# ---------------------------------------------------------------------------

def summarize(results: list) -> dict:
    counts = {"total": len(results)}
    for verdict in VERDICT_ORDER:
        counts[verdict] = 0
    for res in results:
        verdict = res["status"]
        counts[verdict] = counts.get(verdict, 0) + 1
    return counts


def md_escape(value) -> str:
    return str(value if value is not None else "").replace("|", "\\|").replace("\n", " ").replace("\r", " ")


def truncate(value, limit=64) -> str:
    s = str(value or "")
    return s if len(s) <= limit else s[: limit - 1] + "…"


def render_markdown(payload: dict) -> str:
    results = payload["results"]
    summary = payload["summary"]
    lines = []
    lines.append("# 引文核验报告")
    lines.append("")
    lines.append(f"- 输入文件：`{payload['input']}`")
    lines.append(f"- 解析格式：`{payload['format']}`")
    lines.append(f"- 核验模式：`{payload['mode']}`（缓存：`{payload.get('cache') or '未使用'}`）")
    lines.append(f"- 生成时间：{payload['generated_at']}")
    lines.append(f"- 工具版本：citation-audit {payload['version']}")
    lines.append("")
    lines.append("## 判定汇总")
    lines.append("")
    lines.append("| 判定 | 含义 | 数量 |")
    lines.append("|---|---|---:|")
    for verdict in VERDICT_ORDER:
        lines.append(f"| {verdict} | {VERDICT_LABELS[verdict]} | {summary.get(verdict, 0)} |")
    if summary.get(NO_CACHE):
        lines.append(f"| {NO_CACHE} | {VERDICT_LABELS[NO_CACHE]} | {summary.get(NO_CACHE, 0)} |")
    lines.append(f"| **合计** |  | **{summary.get('total', 0)}** |")
    lines.append("")
    lines.append("## 逐条结果")
    lines.append("")
    lines.append("| # | 标识 | 判定 | 原文标题 | 命中 DOI | 标题相似度 | 不一致字段 | 核验依据 |")
    lines.append("|---:|---|---|---|---|---:|---|---|")
    for res in results:
        ref = res["reference"]
        sim = res.get("title_similarity")
        sim_text = f"{sim:.2f}" if isinstance(sim, (int, float)) else "—"
        lines.append(
            "| {idx} | {key} | {status} | {title} | {doi} | {sim} | {mism} | {basis} |".format(
                idx=res["index"],
                key=md_escape(res["key"]),
                status=res["status"],
                title=md_escape(truncate(ref.get("title") or "（未解析）", 64)),
                doi=md_escape(res.get("matched_doi") or "—"),
                sim=sim_text,
                mism=md_escape("、".join(res.get("mismatched_labels") or []) or "—"),
                basis=md_escape(res.get("basis") or ""),
            )
        )
    lines.append("")

    problem_results = [r for r in results if r["status"] != VERIFIED]
    lines.append("## 问题明细与修正建议")
    lines.append("")
    if not problem_results:
        lines.append("所有条目均通过自动核验（未发现字段不一致、未匹配或撤稿/更新标记）。")
        lines.append("")
    else:
        for res in problem_results:
            ref = res["reference"]
            lines.append(f"### {res['index']}. `{res['key']}` — {res['status']}")
            lines.append("")
            lines.append(f"- 原文题名：{ref.get('title') or '（未解析）'}")
            if ref.get("doi"):
                lines.append(f"- 原文 DOI：`{ref['doi']}`")
            if res.get("matched_doi"):
                lines.append(f"- 匹配文献：{res['matched_work'].get('title', '')}（DOI `{res['matched_doi']}`）")
            lines.append(f"- 核验依据：{res.get('basis') or '—'}")
            if res.get("mismatch_details"):
                lines.append("- 字段差异：")
                for item in res["mismatch_details"]:
                    lines.append(
                        f"  - {item['label']}：原文 `{item['reference']}` → Crossref `{item['found'] or '未记录'}`"
                    )
            if res.get("suggestions"):
                lines.append("- 修正建议（仅供人工确认，本工具不会改写输入文件）：")
                for sug in res["suggestions"]:
                    lines.append(f"  - {sug}")
            lines.append("")
    lines.append("## 判定口径")
    lines.append("")
    lines.append("- **VERIFIED**：DOI 命中（或题名检索候选达到阈值），且所有可比对字段一致。")
    lines.append("- **FIELD_MISMATCH**：已匹配到文献，但标题 / 第一作者 / 年份 / 期刊会议 / 卷期 / 页码中有字段不一致。")
    lines.append("- **NOT_FOUND**：Crossref 无该 DOI 记录，或题名检索无足够相似候选。**未能核验不等于伪造。**")
    lines.append("- **RETRACTED_OR_UPDATED**：Crossref 记录带撤稿 / 更正 / 关注声明 / 更新关系，或 OpenAlex `is_retracted=true`。")
    lines.append("- 详细口径（归一化、阈值、容差、端点）见 skill 内 `references/method.md`。")
    lines.append("")
    lines.append("---")
    lines.append("")
    lines.append("> **免责声明**：本报告由 citation-audit 自动生成，只核验书目元数据，不验证文献是否支持正文论断。"
                 "未能核验 ≠ 伪造；检索命中需人工确认；自动化核验不替代人工逐条确认。本工具不修改任何输入文稿。")
    lines.append("")
    return "\n".join(lines)


CSV_COLUMNS = [
    "index", "id", "key", "source_type", "status", "match_method", "matched_doi",
    "title_similarity", "mismatched_fields", "title_ref", "first_author_ref",
    "year_ref", "container_ref", "volume_ref", "issue_ref", "pages_ref", "doi_ref",
    "title_found", "first_author_found", "year_found", "container_found",
    "volume_found", "issue_found", "pages_found", "basis", "suggestions", "raw",
]


def render_csv(results: list) -> str:
    buf = io.StringIO(newline="")
    writer = csv.DictWriter(buf, fieldnames=CSV_COLUMNS, lineterminator="\n")
    writer.writeheader()
    for res in results:
        ref = res["reference"]
        work = res["matched_work"] or {}
        sim = res.get("title_similarity")
        writer.writerow({
            "index": res["index"],
            "id": res["id"],
            "key": res["key"],
            "source_type": res["source_type"],
            "status": res["status"],
            "match_method": res.get("match_method", ""),
            "matched_doi": res.get("matched_doi") or "",
            "title_similarity": f"{sim:.4f}" if isinstance(sim, (int, float)) else "",
            "mismatched_fields": ";".join(res.get("mismatched_fields") or []),
            "title_ref": ref.get("title", ""),
            "first_author_ref": ref.get("first_author_surname", ""),
            "year_ref": ref.get("year", ""),
            "container_ref": ref.get("container", ""),
            "volume_ref": ref.get("volume", ""),
            "issue_ref": ref.get("issue", ""),
            "pages_ref": ref.get("pages", ""),
            "doi_ref": ref.get("doi", ""),
            "title_found": work.get("title", ""),
            "first_author_found": work.get("first_author_surname", ""),
            "year_found": work.get("year", ""),
            "container_found": work.get("container", ""),
            "volume_found": work.get("volume", ""),
            "issue_found": work.get("issue", ""),
            "pages_found": work.get("pages", ""),
            "basis": res.get("basis", ""),
            "suggestions": " | ".join(res.get("suggestions") or []),
            "raw": ref.get("raw", ""),
        })
    return buf.getvalue()


def _write_text(path: str, content: str, encoding="utf-8"):
    parent = os.path.dirname(os.path.abspath(path))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding=encoding, newline="\n") as fh:
        fh.write(content)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="verify_refs.py",
        description="学术引文核验：解析参考文献并与 Crossref / OpenAlex 对照，输出四档判定；不修改原文。",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            "示例：\n"
            "  python verify_refs.py --input refs.bib --mailto you@example.com\n"
            "  python verify_refs.py --input refs.md --out-md report.md --out-csv report.csv --out-json report.json\n"
            "  python verify_refs.py --input refs.bib --offline --cache cache.json\n\n"
            "退出码：0 核验完成（无论结论）；2 参数/解析错误；3 网络或缓存错误。"
        ),
    )
    parser.add_argument("--input", required=True, help="参考文献文件路径（.bib/.tex/.md/.txt，可选 .docx）")
    parser.add_argument("--format", default="auto", choices=["auto", "bib", "md", "txt", "tex", "docx"],
                        help="输入格式（默认 auto，按扩展名/内容判断）")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--online", action="store_true", help="联网核验（默认）")
    mode.add_argument("--offline", action="store_true", help="只读本地缓存，不发起网络请求（必须同时给 --cache）")
    parser.add_argument("--cache", metavar="JSON", help="缓存 JSON：在线模式读入并写回；离线模式只读")
    parser.add_argument("--refresh-cache", action="store_true", help="在线模式忽略已有缓存，强制重新请求")
    parser.add_argument("--no-openalex", action="store_true", help="不做 OpenAlex is_retracted 二次核查")
    parser.add_argument("--out-md", metavar="PATH", help="输出 Markdown 报告")
    parser.add_argument("--out-csv", metavar="PATH", help="输出 CSV 明细")
    parser.add_argument("--out-json", metavar="PATH", help="输出 JSON 汇总与明细")
    parser.add_argument("--mailto", metavar="EMAIL",
                        default=os.environ.get("CITATION_AUDIT_MAILTO", ""),
                        help="联系邮箱，用于 Crossref/OpenAlex 礼貌池（polite pool）")
    parser.add_argument("--delay", type=float, default=DEFAULT_DELAY,
                        help=f"相邻在线请求最小间隔秒数（默认 {DEFAULT_DELAY}）")
    parser.add_argument("--timeout", type=float, default=DEFAULT_TIMEOUT,
                        help=f"单次 HTTP 超时秒数（默认 {DEFAULT_TIMEOUT:g}）")
    parser.add_argument("--quiet", action="store_true", help="不向标准输出打印 Markdown 报告")
    return parser


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")
        except (AttributeError, ValueError):
            pass
    parser = build_arg_parser()
    args = parser.parse_args(argv)
    try:
        if args.delay < 0:
            raise InputError("--delay 不能为负数")
        if args.timeout <= 0:
            raise InputError("--timeout 必须大于 0")
        if args.mailto and not re.match(r"^[^@\s]+@[^@\s]+\.[^@\s]+$", args.mailto):
            raise InputError(f"--mailto 邮箱格式无效：{args.mailto}")
        if args.offline and not args.cache:
            raise InputError("离线模式必须用 --cache 指定缓存 JSON 文件。")
        if args.offline and not os.path.isfile(args.cache):
            raise CacheError(f"离线缓存文件不存在：{args.cache}")

        refs, actual_format = parse_input(args.input, args.format)
        cache = Cache(args.cache) if args.cache else Cache(None)
        offline = bool(args.offline)
        client = None if offline else NetworkClient(
            mailto=args.mailto, delay=args.delay, timeout=args.timeout
        )
        verifier = Verifier(
            offline=offline, cache=cache, client=client,
            refresh_cache=args.refresh_cache, check_openalex=not args.no_openalex,
        )
        results = [verifier.verify(ref) for ref in refs]
        if not offline and args.cache:
            cache.save()
        summary = summarize(results)
        payload = {
            "tool": "citation-audit/verify_refs.py",
            "version": __version__,
            "generated_at": utc_now_iso(),
            "input": args.input,
            "format": actual_format,
            "mode": "offline" if offline else "online",
            "cache": args.cache or None,
            "summary": summary,
            "results": results,
        }
        md = render_markdown(payload)
        if args.out_md:
            _write_text(args.out_md, md, encoding="utf-8")
        if args.out_csv:
            _write_text(args.out_csv, render_csv(results), encoding="utf-8-sig")
        if args.out_json:
            _write_text(args.out_json, json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        if not args.quiet:
            print(md)
        return 0
    except InputError as exc:
        print(f"错误：{exc}", file=sys.stderr)
        return 2
    except CacheError as exc:
        print(f"缓存错误：{exc}", file=sys.stderr)
        return 3
    except NetworkError as exc:
        print(f"网络错误：{exc}", file=sys.stderr)
        print("提示：网络不可用时可稍后重试；若已有缓存文件，可用 --offline --cache <缓存.json> 只读复核。",
              file=sys.stderr)
        return 3
    except OSError as exc:
        print(f"文件读写错误：{exc}", file=sys.stderr)
        return 3
    except KeyboardInterrupt:
        print("已中断", file=sys.stderr)
        return 130


if __name__ == "__main__":
    sys.exit(main())
