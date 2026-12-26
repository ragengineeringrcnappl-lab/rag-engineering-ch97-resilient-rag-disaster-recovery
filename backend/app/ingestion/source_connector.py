"""Source connectors. The fixture connector reads the synthetic airline corpus from disk and
stands in for the maintenance document system, the operations playbook repository and the
airport operations intranet. The fault hook lets chaos experiments make the connector fail.
"""

from __future__ import annotations

import json
from pathlib import Path


class FixtureSourceConnector:
    """Reads synthetic documents from a JSON fixture. Documents carry `acl` roles and a `source_system`."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)

    def fetch_documents(self) -> list[dict]:
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        documents = raw["documents"]
        for doc in documents:
            missing = {"doc_id", "title", "source_system", "acl", "effective_date", "text"} - set(doc)
            if missing:
                raise ValueError(f"document {doc.get('doc_id', '?')} is missing {sorted(missing)}")
        return documents

    def corpus_version(self) -> str:
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        return raw.get("corpus_version", "unknown")

    def acl_version(self) -> str:
        raw = json.loads(self.path.read_text(encoding="utf-8"))
        return raw.get("acl_version", "unknown")
