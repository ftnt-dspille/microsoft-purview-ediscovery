#!/usr/bin/env python3
"""Per-run probe mail for the Purview eDiscovery live branches (run before the harness by make live).

The destructive branches (soft purge, hard purge, export) must match only mail this run sent, so this
hook sends one probe per branch to the test custodian, waits once for the index, and writes a fresh run
tag and the probe subjects into scratch/seed.json. live.yaml reads them as ${seed:...} placeholders.
A purge then removes only the probe of its own run. The hook never touches the box.

Usage (through make, with the app credentials loaded by envrun):
    make live INSTANCE=<pyfsr-alias> LIVE_ENV=<envrun file>

Environment:
    M365_TENANT_ID, M365_CLIENT_ID, M365_CLIENT_SECRET   app registration (never printed)
    M365_GRAPH_MAIL_SENDER                               mailbox the probe is sent from
    M365_TEST_USER_UPN                                   test domain (alicia is the recipient)
    PURVIEW_PROBE_WAIT                                   seconds to wait for indexing (default 300)
"""
from __future__ import annotations

import json
import os
import secrets
import sys
import time
from pathlib import Path

import requests

REPO = Path(__file__).resolve().parents[1]
SEED = REPO / "scratch" / "seed.json"
GRAPH = "https://graph.microsoft.com/v1.0"
PROBES = {"tok_soft": "soft", "tok_hard": "hard", "tok_export": "export"}


def _token() -> str:
    r = requests.post(
        "https://login.microsoftonline.com/%s/oauth2/v2.0/token" % os.environ["M365_TENANT_ID"],
        data={"grant_type": "client_credentials", "client_id": os.environ["M365_CLIENT_ID"],
              "client_secret": os.environ["M365_CLIENT_SECRET"],
              "scope": "https://graph.microsoft.com/.default"}, timeout=60)
    r.raise_for_status()
    return r.json()["access_token"]


def _send(token: str, sender: str, recipient: str, subject: str) -> None:
    body = {"message": {
        "subject": subject,
        "body": {"contentType": "Text", "content": "Probe for the live harness. Ref: %s" % subject},
        "from": {"emailAddress": {"address": sender}},
        "toRecipients": [{"emailAddress": {"address": recipient}}]},
        "saveToSentItems": "false"}
    r = requests.post("%s/users/%s/sendMail" % (GRAPH, sender),
                      headers={"Authorization": "Bearer " + token, "Content-Type": "application/json"},
                      json=body, timeout=120)
    r.raise_for_status()


def main() -> int:
    sender = os.environ.get("M365_GRAPH_MAIL_SENDER", "")
    upn = os.environ.get("M365_TEST_USER_UPN", "")
    if not sender or "@" not in upn:
        print("live_probe: set M365_GRAPH_MAIL_SENDER and M365_TEST_USER_UPN", file=sys.stderr)
        return 2
    if not SEED.is_file():
        print("live_probe: run make seed first (no %s)" % SEED, file=sys.stderr)
        return 2
    alicia = "alicia@" + upn.split("@", 1)[1]
    seed = json.loads(SEED.read_text(encoding="utf-8"))
    run_tag = "fsr-live-" + secrets.token_hex(3)
    token = _token()
    for key, label in PROBES.items():
        subject = "%s-%s" % (run_tag, label)
        _send(token, sender, alicia, subject)
        seed[key] = subject
    seed["run_tag"] = run_tag
    SEED.write_text(json.dumps(seed, indent=2) + "\n", encoding="utf-8")
    wait = int(os.environ.get("PURVIEW_PROBE_WAIT", "300"))
    print("live_probe: sent %d probes; waiting %d s for the index" % (len(PROBES), wait), flush=True)
    time.sleep(wait)
    return 0


if __name__ == "__main__":
    sys.exit(main())
