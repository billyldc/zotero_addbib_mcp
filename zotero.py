from __future__ import annotations

import json
import os
import re
from pathlib import Path
from dataclasses import dataclass
from typing import Any, Dict, Iterable, Optional

import bibtexparser
from bibtexparser import customization
from pyzotero import zotero as zotero_lib


@dataclass(frozen=True)
class ZoteroConfig:
    user_id: str
    api_key: str
    library_type: str = "user"


CONFIG_PATH = Path(__file__).resolve().parent / "config.json"


def load_config_from_env() -> ZoteroConfig:
    file_config = _load_config_file(CONFIG_PATH)
    api_key = os.getenv("ZOTERO_API_KEY") or file_config.get("api_key")
    user_id = os.getenv("ZOTERO_USER_ID") or file_config.get("user_id")
    library_type = (
        os.getenv("ZOTERO_LIBRARY_TYPE")
        or file_config.get("library_type")
        or "user"
    )
    if not api_key or not user_id:
        raise RuntimeError(
            "Missing Zotero credentials. Set ZOTERO_API_KEY and ZOTERO_USER_ID."
        )
    return ZoteroConfig(user_id=user_id, api_key=api_key, library_type=library_type)


def _load_config_file(path: Path) -> Dict[str, str]:
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        raise RuntimeError(f"Invalid JSON in config file: {path}")
    if not isinstance(data, dict):
        raise RuntimeError(f"Config file must contain a JSON object: {path}")
    return {str(k): str(v) for k, v in data.items() if v is not None}


def get_zotero_client(config: Optional[ZoteroConfig] = None) -> zotero_lib.Zotero:
    config = config or load_config_from_env()
    return zotero_lib.Zotero(config.user_id, config.library_type, config.api_key)


def _everything(zot: zotero_lib.Zotero, data: Iterable[Dict[str, Any]]):
    if hasattr(zot, "everything"):
        try:
            return zot.everything(data)
        except Exception:
            pass
    return data


def _extract_key_from_write_response(response: Any) -> Optional[str]:
    if isinstance(response, tuple) and response:
        for item in response:
            key = _extract_key_from_write_response(item)
            if key:
                return key
        return None
    if isinstance(response, dict):
        successful = response.get("successful") or response.get("success")
        if isinstance(successful, dict):
            for entry in successful.values():
                if isinstance(entry, dict) and entry.get("key"):
                    return entry["key"]
        if response.get("key"):
            return response["key"]
    if isinstance(response, list) and response:
        for entry in response:
            key = _extract_key_from_write_response(entry)
            if key:
                return key
    return None


def find_item_by_doi(zot: zotero_lib.Zotero, doi: Optional[str]) -> Optional[str]:
    if not doi:
        return None
    query = doi.strip()
    try:
        items = _everything(zot, zot.items(q=query, qmode="everything"))
    except Exception:
        items = _everything(zot, zot.items(q=query))
    for item in items:
        data = item.get("data", {})
        item_doi = data.get("DOI") or data.get("doi")
        if item_doi and item_doi.strip().lower() == query.lower():
            return item.get("key") or data.get("key")
    return None


def ensure_collection_path(
    zot: zotero_lib.Zotero, collection_path: str
) -> Optional[str]:
    cleaned = collection_path.strip().strip("/")
    if not cleaned:
        return None
    try:
        collections = _everything(zot, zot.collections())
    except Exception:
        collections = zot.collections()
    by_key: dict[str, dict[str, Optional[str]]] = {}
    children_by_parent: dict[Optional[str], list[str]] = {}
    for col in collections:
        data = col.get("data", {})
        name = data.get("name")
        parent = _normalize_parent_key(data.get("parentCollection"))
        key = col.get("key") or data.get("key")
        if name and key:
            by_key[key] = {"name": name, "parent": parent}
            children_by_parent.setdefault(parent, []).append(key)

    parts = [part for part in cleaned.split("/") if part]
    parent_candidates: list[Optional[str]] = [None]

    for idx, name in enumerate(parts):
        next_candidates: list[str] = []
        for parent in parent_candidates:
            for child_key in children_by_parent.get(parent, []):
                if by_key.get(child_key, {}).get("name") == name:
                    next_candidates.append(child_key)

        if next_candidates:
            if len(next_candidates) > 1 and idx + 1 < len(parts):
                lookahead = parts[idx + 1]
                filtered = []
                for key in next_candidates:
                    for child_key in children_by_parent.get(key, []):
                        if by_key.get(child_key, {}).get("name") == lookahead:
                            filtered.append(key)
                            break
                if filtered:
                    next_candidates = filtered
            next_candidates = sorted(set(next_candidates))
            parent_candidates = [next_candidates[0]]
            continue

        parent_key = parent_candidates[0] if parent_candidates else None
        key = _create_collection(zot, name, parent_key)
        by_key[key] = {"name": name, "parent": parent_key}
        children_by_parent.setdefault(parent_key, []).append(key)
        parent_candidates = [key]

    return parent_candidates[0] if parent_candidates else None


def _create_collection(
    zot: zotero_lib.Zotero, name: str, parent_key: Optional[str]
) -> str:
    payload: Dict[str, Any] = {"name": name}
    if parent_key:
        payload["parentCollection"] = parent_key
    response = zot.create_collections([payload])
    key = _extract_key_from_write_response(response)
    if not key:
        raise RuntimeError("Failed to create Zotero collection.")
    return key


def _normalize_parent_key(parent: Any) -> Optional[str]:
    if not parent:
        return None
    return str(parent)


def import_bibtex_item(zot: zotero_lib.Zotero, bibtex: str) -> str:
    item = _bibtex_to_item(zot, bibtex)
    response = zot.create_items([item])
    key = _extract_key_from_write_response(response)
    if key:
        return key
    raise RuntimeError("Failed to create Zotero item from BibTeX.")


def _bibtex_to_item(zot: zotero_lib.Zotero, bibtex: str) -> Dict[str, Any]:
    entry = _parse_bibtex_entry(bibtex)
    entry_type = (entry.get("entrytype") or "").lower()
    item_type = _map_entry_type(entry_type)
    template = _get_item_template(zot, item_type)

    item = dict(template)
    creators: list[Dict[str, str]] = []
    creators.extend(_creators_from_bibtex(entry.get("author"), "author"))
    creators.extend(_creators_from_bibtex(entry.get("editor"), "editor"))
    if creators:
        item["creators"] = creators

    date_value = _build_date(entry.get("year"), entry.get("month"))
    if date_value and "date" in item:
        item["date"] = date_value

    _set_if_present(item, "title", entry.get("title"))
    _set_if_present(item, "DOI", entry.get("doi"))
    _set_if_present(item, "url", entry.get("url"))
    _set_if_present(item, "abstractNote", entry.get("abstract"))
    _set_if_present(item, "publisher", entry.get("publisher"))
    _set_if_present(item, "place", entry.get("address"))
    _set_if_present(item, "pages", entry.get("pages"))
    _set_if_present(item, "volume", entry.get("volume"))
    _set_if_present(item, "issue", entry.get("number"))

    if entry_type == "article":
        _set_if_present(item, "publicationTitle", entry.get("journal"))
    else:
        booktitle = entry.get("booktitle")
        if booktitle:
            _set_first_existing(
                item,
                ["proceedingsTitle", "bookTitle", "publicationTitle"],
                booktitle,
            )
    return item


def _parse_bibtex_entry(bibtex: str) -> Dict[str, Any]:
    parser = bibtexparser.bparser.BibTexParser(
        common_strings=True,
        ignore_nonstandard_types=False,
    )
    database = bibtexparser.loads(bibtex, parser=parser)
    if not database.entries:
        raise RuntimeError("BibTeX parse failed: no entries found.")
    entry = database.entries[0]
    normalized: Dict[str, Any] = {}
    for key, value in entry.items():
        if key.lower() in {"entrytype", "id"}:
            normalized[key.lower()] = value
            continue
        if isinstance(value, str):
            normalized[key.lower()] = _clean_value(value)
        else:
            normalized[key.lower()] = value
    return normalized


def _clean_value(value: str) -> str:
    trimmed = value.strip()
    while (
        (trimmed.startswith("{") and trimmed.endswith("}"))
        or (trimmed.startswith('"') and trimmed.endswith('"'))
    ):
        trimmed = trimmed[1:-1].strip()
    return re.sub(r"\s+", " ", trimmed)


def _map_entry_type(entry_type: str) -> str:
    mapping = {
        "article": "journalArticle",
        "inproceedings": "conferencePaper",
        "conference": "conferencePaper",
        "proceedings": "book",
        "incollection": "bookSection",
        "inbook": "bookSection",
        "book": "book",
        "phdthesis": "thesis",
        "mastersthesis": "thesis",
        "techreport": "report",
        "report": "report",
        "unpublished": "manuscript",
        "misc": "document",
    }
    return mapping.get(entry_type, "journalArticle")


def _get_item_template(
    zot: zotero_lib.Zotero, item_type: str
) -> Dict[str, Any]:
    try:
        return zot.item_template(item_type)
    except Exception:
        return zot.item_template("journalArticle")


def _set_if_present(item: Dict[str, Any], key: str, value: Optional[str]) -> None:
    if value and key in item:
        item[key] = value


def _set_first_existing(
    item: Dict[str, Any], candidates: list[str], value: str
) -> None:
    for key in candidates:
        if key in item:
            item[key] = value
            return


def _build_date(year: Optional[str], month: Optional[str]) -> Optional[str]:
    if not year:
        return None
    year = str(year).strip()
    if not month:
        return year
    month_clean = str(month).strip().lower()
    month_map = {
        "jan": 1,
        "feb": 2,
        "mar": 3,
        "apr": 4,
        "may": 5,
        "jun": 6,
        "jul": 7,
        "aug": 8,
        "sep": 9,
        "sept": 9,
        "oct": 10,
        "nov": 11,
        "dec": 12,
    }
    if month_clean.isdigit():
        month_num = int(month_clean)
    else:
        month_key = month_clean[:3]
        month_num = month_map.get(month_key)
    if not month_num:
        return year
    return f"{year}-{month_num:02d}"


def _creators_from_bibtex(raw: Optional[str], creator_type: str) -> list[Dict[str, str]]:
    if not raw:
        return []
    normalized = " ".join(raw.replace("\n", " ").split())
    parts = [p for p in re.split(r"\s+and\s+", normalized) if p.strip()]
    try:
        parts = customization.getnames(parts)
    except Exception:
        pass
    creators: list[Dict[str, str]] = []
    for name in parts:
        cleaned = name.strip()
        if not cleaned:
            continue
        if "," in cleaned:
            last, first = cleaned.split(",", 1)
            creator = {
                "creatorType": creator_type,
                "firstName": first.strip(),
                "lastName": last.strip(),
            }
        else:
            segments = cleaned.split()
            if len(segments) == 1:
                creator = {"creatorType": creator_type, "name": cleaned}
            else:
                creator = {
                    "creatorType": creator_type,
                    "firstName": " ".join(segments[:-1]),
                    "lastName": segments[-1],
                }
        creators.append(creator)
    return creators


def add_item_to_collection(
    zot: zotero_lib.Zotero, item_key: str, collection_key: Optional[str]
) -> None:
    if not collection_key:
        return
    item = zot.item(item_key)
    if isinstance(item, list):
        if not item:
            raise RuntimeError("Item not found when adding to collection.")
        item = item[0]
    data = item.get("data", {})
    collections = set(data.get("collections") or [])
    if collection_key in collections:
        return
    collections.add(collection_key)
    data["collections"] = list(collections)
    item["data"] = data
    if hasattr(zot, "update_item"):
        zot.update_item(item)
    elif hasattr(zot, "update_items"):
        zot.update_items([item])
    else:
        raise RuntimeError("Zotero client does not support item updates.")
