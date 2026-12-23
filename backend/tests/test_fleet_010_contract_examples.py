"""Executable response examples. SQL outcomes are scripted; routing/serialization are real.

The SQL decision paths run separately in PGlite and the private PostgreSQL harness.
"""
import json
from pathlib import Path
import re

import pytest

from tests.test_fleet_follow_ups import bin_root, child
from tests.test_fleet_operations_api import M1_KEY, client, key, sdb  # noqa: F401

ROOT = Path(__file__).resolve().parents[2]
CASES = json.loads((ROOT / "docs/member2/MIGRATION_010_CONTRACT_EXAMPLES.json").read_text(encoding="utf8"))


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["name"])
def test_documented_response_matches_the_real_route(client, sdb, case):
    result = case["rpc_result"]
    if result is not None:
        if not result["ok"]:
            sql = (ROOT / "supabase/migrations/010_member2_smart_bin_request_identity.sql").read_text(encoding="utf8")
            message = re.search(r"fleet_fail\('" + result["code"] + r"', '([^']+)'", sql).group(1)
            assert result["message"] == message
        sdb.script("fleet_create_request", result)
    if case["setup"] == "one_open_one_cancelled":
        root = bin_root(sdb)
        child(sdb, root, "CANCELLED")
        child(sdb, root, "OPEN")
    response = client.request(case["method"], case["path"], json=case["payload"], headers=key(M1_KEY))
    assert response.status_code == case["http_status"]
    assert response.json() == case["response"]
    if case["http_status"] == 422:
        assert sdb.calls == []
