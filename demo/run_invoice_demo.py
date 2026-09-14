#!/usr/bin/env python3
"""Run the two-invoice synthetic demo against a local plugin API."""
from __future__ import annotations

import json
import sys
from pathlib import Path
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parent
URL = "http://127.0.0.1:8133/api/invoice-exceptions/analyze"


def post(payload: dict) -> dict:
    request = Request(
        URL,
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urlopen(request, timeout=10) as response:
        return json.load(response)


def main() -> int:
    first = post(json.loads((ROOT / "synthetic_invoice_1.json").read_text()))
    second = post(json.loads((ROOT / "synthetic_invoice_2.json").read_text()))
    print(json.dumps({
        "first": {
            "case_id": first["id"],
            "classification": first["classification"],
            "status": first["status"],
        },
        "second": {
            "case_id": second["id"],
            "classification": second["classification"],
            "status": second["status"],
            "matched_fields": second["matched_fields"],
            "prior_source": second["matched_invoice"]["source_ref"],
            "summary": second["summary"],
            "required_approval_role": second["required_approval_role"],
        },
    }, indent=2))
    return 0 if second["classification"] == "exact_duplicate" else 1


if __name__ == "__main__":
    sys.exit(main())
