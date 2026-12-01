#!/usr/bin/env python3
"""Seed the Purview eDiscovery live test: one scratch case, two custodians, two searches, idempotently.

Writes scratch/seed.json (gitignored) for the live harness. The file holds case, custodian and search
IDs and UPNs from the lab tenant, so it never goes into tracked files. Re-running changes nothing that
already exists: each object is found by its display name or address first and created only when missing.

Usage (through make, which loads the app credentials with envrun):
    make seed INSTANCE=<pyfsr-alias> LIVE_ENV=<envrun file>

Environment:
    PYFSR_INSTANCE / --instance    box alias (required; no default box)
    M365_TEST_USER_UPN             any test user UPN; its domain is the test domain for alicia and cara
    PURVIEW_CONFIG                 configuration name on the box (default "M365 Lab")
    PURVIEW_PROTECTED_PREFIXES     comma-separated UPN prefixes never written to (bob is always protected)

The seed writes to two lab custodians only (alicia and cara). A protected prefix is refused outright.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
SEED = REPO / "scratch" / "seed.json"
CONN = "microsoft-purview-ediscovery-v2"
CASE_NAME = "fsr-live-scratch-case"
SEARCH_NAME = "fsr-live-scratch-search"
ADOPT_SEARCH_NAME = "fsr-live-scratch-adopt-search"
SEARCH_KQL = 'subject:"fsr-live-scratch-none"'
ADOPT_KQL = 'subject:"fsr-live-scratch-adopt-none"'
APPROVER = "soc-oncall@example.test"
ALWAYS_PROTECTED = ("bob",)


def _data(client, op: str, params: dict, config: str | None):
    out = client.connectors.execute(CONN, op, version=client.connectors.resolve_version(CONN),
                                    config=config, params=params)
    status = getattr(out, "status", None)
    if str(status or "Success").lower() != "success":
        raise SystemExit("seed refused: %s returned %s" % (op, getattr(out, "message", None) or status))
    return getattr(out, "data", out)


def _find(data, key: str, want: str, field: str):
    """Id of the first nested row whose ``field`` matches ``want`` (case-insensitive)."""
    if isinstance(data, dict):
        if str(data.get(field, "")).lower() == want.lower() and data.get("id"):
            return data["id"]
        for v in data.values():
            found = _find(v, key, want, field)
            if found:
                return found
    elif isinstance(data, list):
        for v in data:
            found = _find(v, key, want, field)
            if found:
                return found
    return None


def _has_row(data) -> bool:
    """True when the response holds at least one row with an id."""
    if isinstance(data, dict):
        if data.get("id"):
            return True
        return any(_has_row(v) for v in data.values())
    if isinstance(data, list):
        return any(_has_row(v) for v in data)
    return False


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--instance", default=os.environ.get("PYFSR_INSTANCE", ""))
    args = ap.parse_args(argv)
    if not args.instance:
        ap.error("needs --instance or PYFSR_INSTANCE (no default box)")
    upn_any = os.environ.get("M365_TEST_USER_UPN", "")
    if "@" not in upn_any:
        print("seed: set M365_TEST_USER_UPN (its domain is the test domain)", file=sys.stderr)
        return 2
    domain = upn_any.split("@", 1)[1]
    protected = [p.lower() for p in os.environ.get("PURVIEW_PROTECTED_PREFIXES", "").split(",") if p]
    protected += list(ALWAYS_PROTECTED)
    config = os.environ.get("PURVIEW_CONFIG", "M365 Lab")
    alicia, cara = "alicia@" + domain, "cara@" + domain
    for upn in (alicia, cara):
        if any(upn.lower().startswith(p) for p in protected):
            print("seed refused: a custodian is a protected account", file=sys.stderr)
            return 2

    from pyfsr.instances import InstanceRegistry

    client = InstanceRegistry.load().client(args.instance)
    if not client.connectors.resolve_config(CONN, config):
        print("seed: configuration %r is not on the box (create it first, see README)" % config,
              file=sys.stderr)
        return 2

    cases = _data(client, "list_cases", {"limit": 1000}, config)
    case_id = _find(cases, "case", CASE_NAME, "displayName")
    if not case_id:
        created = _data(client, "create_case", {
            "display_name": CASE_NAME, "description": "Scratch case for the live harness"}, config)
        case_id = _find(created, "case", CASE_NAME, "displayName")
    if not case_id:
        print("seed: could not resolve the scratch case", file=sys.stderr)
        return 1

    custodians = _data(client, "list_custodians", {"case_id": case_id}, config)
    ids = {}
    for label, upn in (("alicia", alicia), ("cara", cara)):
        cid = _find(custodians, label, upn, "email")
        if not cid:
            made = _data(client, "create_custodian", {
                "case_id": case_id, "email": upn, "apply_hold_to_sources": True}, config)
            cid = _find(made, label, upn, "email")
        if not cid:
            print("seed: could not resolve custodian %s" % label, file=sys.stderr)
            return 1
        ids[label] = cid

    # The playbook adds mailbox sources only for custodians it adds itself, so a custodian seeded
    # earlier needs its mailbox source here, or a search over the case has no data source.
    sources = _data(client, "list_custodian_user_sources",
                    {"case_id": case_id, "custodian_id": ids["alicia"]}, config)
    if not _has_row(sources):
        _data(client, "create_custodian_user_source", {
            "case_id": case_id, "custodian_id": ids["alicia"], "email": alicia}, config)

    searches = _data(client, "list_searches", {"case_id": case_id, "limit": 1000}, config)
    search_ids = {}
    for label, name, kql in (("search", SEARCH_NAME, SEARCH_KQL),
                             ("adopt", ADOPT_SEARCH_NAME, ADOPT_KQL)):
        sid = _find(searches, label, name, "displayName")
        if not sid:
            made = _data(client, "create_search", {
                "case_id": case_id, "display_name": name, "description": "Scratch search for the live harness",
                "content_query": kql, "data_source_scopes": "allCaseCustodians"}, config)
            sid = _find(made, label, name, "displayName")
        if not sid:
            print("seed: could not resolve search %s" % label, file=sys.stderr)
            return 1
        search_ids[label] = sid

    seed = json.loads(SEED.read_text(encoding="utf-8")) if SEED.is_file() else {}
    seed.update({
        "case_name": CASE_NAME,
        "case_id": case_id,
        "alicia_upn": alicia,
        "alicia_custodian_id": ids["alicia"],
        "cara_custodian_id": ids["cara"],
        "cara_upn": cara,
        "search_id": search_ids["search"],
        "search_kql": SEARCH_KQL,
        "adopt_search_name": ADOPT_SEARCH_NAME,
        "approver": APPROVER,
    })
    SEED.parent.mkdir(parents=True, exist_ok=True)
    SEED.write_text(json.dumps(seed, indent=2) + "\n", encoding="utf-8")
    print("seeded %s (scratch case, two custodians, two searches)" % SEED)
    return 0


if __name__ == "__main__":
    sys.exit(main())
