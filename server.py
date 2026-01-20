from __future__ import annotations

import json
import logging
import os
import sys
import traceback
from pathlib import Path
from typing import Any, Dict, Optional

from dblp import download_bibtex, extract_bibtex_key, extract_doi, save_bibtex
from zotero import (
    add_item_to_collection,
    ensure_collection_path,
    find_item_by_doi,
    get_zotero_client,
    import_bibtex_item,
)

SERVER_NAME = "zotero-connector"
SERVER_VERSION = "0.1.0"
TEMP_DIR = Path(__file__).resolve().parent / "temp_bibitems"
LOG_LEVEL = os.getenv("ZOTERO_LOG_LEVEL", "INFO").upper()

logging.basicConfig(
    level=LOG_LEVEL,
    format="%(asctime)s %(levelname)s %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("zotero-connector")


def _send(payload: Dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(payload, ensure_ascii=True) + "\n")
    sys.stdout.flush()


def _error_response(request_id: Any, code: int, message: str) -> Dict[str, Any]:
    return {"jsonrpc": "2.0", "id": request_id, "error": {"code": code, "message": message}}


def _tool_list() -> Dict[str, Any]:
    return {
        "tools": [
            {
                "name": "add_dblp_entry",
                "description": "Fetch DBLP BibTeX and add it to Zotero.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "dblp_url": {"type": "string"},
                        "collection_path": {"type": "string"},
                    },
                    "required": ["dblp_url", "collection_path"],
                },
            }
        ]
    }


def _handle_add_dblp_entry(arguments: Dict[str, Any]) -> Dict[str, Any]:
    dblp_url = arguments.get("dblp_url")
    collection_path = arguments.get("collection_path", "")
    if not dblp_url:
        raise ValueError("dblp_url is required.")

    logger.info("Fetching DBLP BibTeX: %s", dblp_url)
    bibtex = download_bibtex(dblp_url)
    bibtex_key = extract_bibtex_key(bibtex)
    saved_path = save_bibtex(bibtex, bibtex_key, TEMP_DIR)
    doi = extract_doi(bibtex)
    logger.info("BibTeX key: %s", bibtex_key)
    logger.info("Saved BibTeX: %s", saved_path)
    logger.info("DOI: %s", doi or "N/A")

    zot = get_zotero_client()
    existing_key = find_item_by_doi(zot, doi)
    if existing_key:
        logger.info("Found existing Zotero item for DOI: %s", existing_key)
        return {
            "zotero_item_key": existing_key,
            "bibtex_key": bibtex_key,
            "created": False,
        }

    collection_key = ensure_collection_path(zot, collection_path)
    logger.info("Collection key: %s", collection_key or "None")
    item_key = import_bibtex_item(zot, bibtex)
    logger.info("Imported Zotero item: %s", item_key)
    add_item_to_collection(zot, item_key, collection_key)
    return {"zotero_item_key": item_key, "bibtex_key": bibtex_key, "created": True}


def _handle_call(params: Dict[str, Any]) -> Dict[str, Any]:
    name = params.get("name")
    arguments = params.get("arguments") or {}
    if name == "add_dblp_entry":
        result = _handle_add_dblp_entry(arguments)
        return {"content": [{"type": "text", "text": json.dumps(result)}], "isError": False}
    raise ValueError(f"Unknown tool: {name}")


def _handle_message(message: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    method = message.get("method")
    request_id = message.get("id")
    if method:
        logger.info("Received method: %s", method)
    if method == "initialize":
        result = {
            "protocolVersion": message.get("params", {}).get("protocolVersion", "2024-11-05"),
            "capabilities": {"tools": {}},
            "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
        }
        return {"jsonrpc": "2.0", "id": request_id, "result": result}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": request_id, "result": _tool_list()}
    if method == "tools/call":
        try:
            result = _handle_call(message.get("params") or {})
            return {"jsonrpc": "2.0", "id": request_id, "result": result}
        except Exception as exc:
            return {
                "jsonrpc": "2.0",
                "id": request_id,
                "result": {
                    "content": [{"type": "text", "text": f"{exc}"}],
                    "isError": True,
                },
            }
    if method == "ping":
        return {"jsonrpc": "2.0", "id": request_id, "result": {"pong": True}}
    if request_id is not None:
        return _error_response(request_id, -32601, "Method not found")
    return None


def main() -> None:
    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            message = json.loads(line)
        except json.JSONDecodeError:
            _send(_error_response(None, -32700, "Invalid JSON"))
            continue
        try:
            response = _handle_message(message)
            if response is not None:
                _send(response)
        except Exception:
            _send(
                _error_response(
                    message.get("id"),
                    -32000,
                    "Server error: " + traceback.format_exc().splitlines()[-1],
                )
            )


if __name__ == "__main__":
    main()
