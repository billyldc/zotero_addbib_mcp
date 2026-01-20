from __future__ import annotations

import re
import urllib.parse
import urllib.request
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from typing import Optional

BIBTEX_KEY_RE = re.compile(r"@\w+\s*{\s*([^,\s]+)")
DOI_RE = re.compile(r"(?i)doi\\s*=\\s*[{\"]([^}\\\"]+)")


class _PreExtractor(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self._in_pre = False
        self._chunks: list[str] = []

    def handle_starttag(self, tag: str, attrs) -> None:
        if tag.lower() == "pre":
            self._in_pre = True

    def handle_endtag(self, tag: str) -> None:
        if tag.lower() == "pre":
            self._in_pre = False

    def handle_data(self, data: str) -> None:
        if self._in_pre:
            self._chunks.append(data)

    def get_text(self) -> str:
        return "".join(self._chunks)


def append_bibtex_view(dblp_url: str) -> str:
    parts = urllib.parse.urlsplit(dblp_url)
    query = urllib.parse.parse_qs(parts.query, keep_blank_values=True)
    if query.get("view") != ["bibtex"]:
        query["view"] = ["bibtex"]
    new_query = urllib.parse.urlencode(query, doseq=True)
    return urllib.parse.urlunsplit(
        (parts.scheme, parts.netloc, parts.path, new_query, parts.fragment)
    )


def _extract_bibtex_from_html(html: str) -> Optional[str]:
    if "<pre" not in html.lower():
        return None
    parser = _PreExtractor()
    parser.feed(html)
    text = parser.get_text()
    if not text.strip():
        return None
    return unescape(text)


def download_bibtex(dblp_url: str, timeout: int = 15) -> str:
    url = append_bibtex_view(dblp_url)
    request = urllib.request.Request(
        url,
        headers={"User-Agent": "codex-zotero-connector/0.1"},
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        raw = response.read()
    text = raw.decode("utf-8", errors="replace")
    extracted = _extract_bibtex_from_html(text)
    return extracted.strip() if extracted else text.strip()


def extract_bibtex_key(bibtex: str) -> str:
    match = BIBTEX_KEY_RE.search(bibtex)
    if not match:
        raise ValueError("Could not find BibTeX key in content.")
    return match.group(1).strip()


def extract_doi(bibtex: str) -> Optional[str]:
    match = DOI_RE.search(bibtex)
    if not match:
        return None
    doi = match.group(1).strip()
    doi = re.sub(r"^https?://(dx\\.)?doi\\.org/", "", doi, flags=re.I)
    return doi or None


def save_bibtex(bibtex: str, bibtex_key: str, directory: Path) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    safe_key = re.sub(r"[^A-Za-z0-9._:-]+", "_", bibtex_key)
    path = directory / f"{safe_key}.bib"
    path.write_text(bibtex, encoding="utf-8")
    return path
