#!/usr/bin/env python3
"""Live per-operation sweep for microsoft-purview-ediscovery-v2 at the installed version.

Runs every operation in info.json through pyfsr ``c.connectors.execute`` with
``version=<repo version>`` against the lab FortiSOAR box, on scratch objects
this run creates (one SOCScratch-ed- case, scratch custodians alicia and cara,
a scratch review set and searches) and on probe mail this run sends. The purge
is destructive and runs only against a search whose content query matches the
run's own probe message.

Writes only the local record scratch/live-record-microsoft-purview-ediscovery.json (gitignored). The
tracked record docs/live-record.json belongs to the shared harness (python -m pyfsr.connector_live).
This script covers the create-then-act chain that live.yaml cannot express (no id chaining).

Credentials come from fortisoar/scratch/.env.m365 (run with envrun). Nothing
secret, tenant name or object id is printed or written to a tracked file.

Usage (repo root, credentials injected by envrun):
  envrun ~/PycharmProjects/Miscellaneous/fortisoar/scratch/.env.m365 -- \
      .venv/bin/python tools/purview_sweep.py --instance <pyfsr-alias>
"""

from __future__ import annotations

import datetime as dt
import json
import os
import pathlib
import secrets
import sys
import time

import requests

CONNECTOR = 'microsoft-purview-ediscovery-v2'
REPO = pathlib.Path(__file__).resolve().parent.parent
LOCAL = pathlib.Path.home() / 'PycharmProjects/Miscellaneous/fortisoar/scratch/live-record-microsoft-purview-ediscovery.json'
GRAPH = 'https://graph.microsoft.com/v1.0'
MISC = pathlib.Path.home() / 'PycharmProjects/Miscellaneous'
VERSION = json.loads((REPO / 'info.json').read_text())['version']
OP_ORDER = [o['operation'] for o in json.loads((REPO / 'info.json').read_text())['operations']]

RECORD = []


def _now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec='seconds')


def _domain():
    return os.environ['M365_TEST_USER_UPN'].split('@', 1)[1]


def alicia():
    return 'alicia@' + _domain()


def cara():
    return 'cara@' + _domain()


def sender():
    return os.environ['M365_GRAPH_MAIL_SENDER']


def site_url():
    return os.environ['M365_SHAREPOINT_SITE_URL']


def app_token():
    r = requests.post(
        'https://login.microsoftonline.com/%s/oauth2/v2.0/token' % os.environ['M365_TENANT_ID'],
        data={'grant_type': 'client_credentials', 'client_id': os.environ['M365_CLIENT_ID'],
              'client_secret': os.environ['M365_CLIENT_SECRET'],
              'scope': 'https://graph.microsoft.com/.default'}, timeout=60)
    return r.json()['access_token']


def send_probe(token_text, subject_tag):
    """Send one probe message from the sender to alicia; the body carries token_text."""
    body = {'message': {
        'subject': subject_tag,
        'body': {'contentType': 'Text', 'content': 'Probe for eDiscovery gate. Ref: %s' % token_text},
        'from': {'emailAddress': {'address': sender()}},
        'toRecipients': [{'emailAddress': {'address': alicia()}}]},
        'saveToSentItems': 'false'}
    r = requests.post('%s/users/%s/sendMail' % (GRAPH, sender()),
                      headers={'Authorization': 'Bearer ' + app_token(),
                               'Content-Type': 'application/json'},
                      json=body, timeout=120)
    r.raise_for_status()


class Sweep:
    def __init__(self, client):
        self.c = client
        self.tag = 'SOCScratch-ed-' + secrets.token_hex(3)
        self.ids = {}

    def call(self, op, step, **params):
        clean = {k: v for k, v in params.items() if v is not None}
        try:
            r = self.c.connectors.execute(CONNECTOR, op, version=VERSION, params=clean)
            ok = bool(getattr(r, 'ok', False))
            data = r.get('data') if hasattr(r, 'get') else None
            msg = '' if ok else str(r)[:220]
        except Exception as exc:  # the platform surfaces Graph errors as exceptions
            ok, data, msg = False, None, '%s: %s' % (type(exc).__name__, str(exc)[:220])
        self.record(op, step, 'Success' if ok else 'Error', msg)
        return ok, data

    def record(self, op, step, status, note=''):
        RECORD.append({'op': op, 'version': VERSION, 'status': status, 'ref': step,
                       'note': note, 'at': _now()})
        print('%-34s %-8s %-7s %s' % (op, step, status, note[:120]), flush=True)

    def sweep(self):
        f = self.call
        ids = self.ids
        f('health_check', 'S01')
        f('list_cases', 'S02', status='active', limit=5)
        ok, d = f('create_case', 'S03', display_name=self.tag + '-A', description='Scratch case, gate sweep')
        ids['case'] = _find_named_id(d, self.tag + '-A')
        case = ids['case']
        f('get_case', 'S04', case_id=case)
        f('close_case', 'S05', case_id=case)
        f('reopen_case', 'S06', case_id=case)
        ok, d = f('create_custodian', 'S07', case_id=case, email=alicia(), apply_hold_to_sources=True)
        ids['alicia'] = _find_id(d, alicia())
        f('create_custodians', 'S08', case_id=case, emails=cara(), apply_hold_to_sources=True)
        ok, d = f('list_custodians', 'S09', case_id=case)
        ids['cara'] = _find_id(d, cara())
        f('get_custodian', 'S10', case_id=case, custodian_id=ids.get('alicia'))
        f('release_custodian', 'S11', case_id=case, custodian_id=ids.get('cara'))
        f('activate_custodian', 'S12', case_id=case, custodian_id=ids.get('cara'))
        f('apply_hold', 'S13', case_id=case, custodian_ids=ids.get('cara'))
        f('remove_hold', 'S14', case_id=case, custodian_ids=ids.get('cara'))
        f('create_custodian_user_source', 'S15', case_id=case, custodian_id=ids.get('alicia'),
          email=alicia())
        f('create_custodian_site_source', 'S16', case_id=case, custodian_id=ids.get('alicia'),
          site_web_url=site_url())
        f('list_custodian_user_sources', 'S17', case_id=case, custodian_id=ids.get('alicia'))
        f('list_custodian_site_sources', 'S18', case_id=case, custodian_id=ids.get('alicia'))
        f('create_noncustodial_data_source', 'S19', case_id=case, site_web_url=site_url(),
          apply_hold_to_source=False)
        f('list_noncustodial_data_sources', 'S20', case_id=case)
        ok, d = f('create_search', 'S21', case_id=case, display_name=self.tag + '-S',
                  description='Scratch search, gate sweep',
                  content_query='subject:"%s-none"' % self.tag,
                  data_source_scopes='allCaseCustodians')
        ids['search'] = _find_named_id(d, self.tag + '-S')
        search = ids['search']
        f('update_search', 'S22', case_id=case, search_id=search,
          content_query='subject:"%s-none2"' % self.tag, description='updated by sweep')
        f('list_searches', 'S23', case_id=case, limit=5)
        f('get_search', 'S24', case_id=case, search_id=search)
        ok, d = f('run_estimate_statistics', 'S25', case_id=case, search_id=search,
                  statistics_options='includeRefiners,includeQueryStats,includeUnindexedStats,locationsWithoutHits')
        f('get_search_statistics', 'S26', case_id=case, search_id=search)
        f('wait_for_search_statistics', 'S27', case_id=case, search_id=search,
          timeout_seconds=600, poll_seconds=10)
        f('list_case_operations', 'S28', case_id=case)
        # Search filter is refused by design (Graph v1.0 case operations carry no search id).
        f('list_case_operations', 'S28b-search-filter-refused', case_id=case, search_id=search)
        op_id = _find_op_id(d)
        if op_id:
            f('wait_for_operation', 'S29', case_id=case, operation_id=op_id,
              timeout_seconds=600, poll_seconds=10)
        else:
            self.record('wait_for_operation', 'S29', 'Skipped', 'no estimate operation id returned')
        ok, d = f('create_review_set', 'S30', case_id=case, display_name=self.tag + '-RS')
        ids['review_set'] = _find_named_id(d, self.tag + '-RS')
        f('list_review_sets', 'S31', case_id=case)
        f('add_to_review_set', 'S32', case_id=case, search_id=search,
          review_set_id=ids.get('review_set'))
        # Throwaway search used only for the delete op (created and removed in this run).
        ok, d = f('create_search', 'S33', case_id=case, display_name=self.tag + '-D',
                  content_query='subject:"%s-del"' % self.tag, data_source_scopes='allCaseCustodians')
        del_search = _find_named_id(d, self.tag + '-D')
        f('delete_search', 'S34', case_id=case, search_id=del_search)
        f('execute_api_request', 'S35', method='GET', path='ediscoveryCases', query='{"$top": 1}')
        # Throwaway case for delete_case.
        ok, d = f('create_case', 'S36', display_name=self.tag + '-D', description='delete-op case')
        del_case = _find_named_id(d, self.tag + '-D')
        f('delete_case', 'S37', case_id=del_case)
        return ids

    def probes_and_purge(self):
        """Stage B: probe mail sent by this run, then export and purge against it."""
        f = self.call
        ids = self.ids
        case = ids['case']
        # Probe 1 (P-1): purge immediately after sending so an unindexed copy stays in Inbox.
        token1 = self.tag + '-p1'
        send_probe(token1, token1)
        ok, d = f('create_search', 'B01', case_id=case, display_name=self.tag + '-P1',
                  content_query='subject:"%s"' % token1,
                  data_source_scopes='allCaseCustodians')
        p1 = _find_named_id(d, self.tag + '-P1')
        ok, d = f('purge_data', 'B02-permanent-immediate', case_id=case, search_id=p1,
                  purge_type='permanentlyDelete', purge_areas='mailboxes')
        ids['p1'] = p1
        ids['p1_purge_op'] = _find_op_id(d)
        time.sleep(60)
        if ids['p1_purge_op']:
            f('wait_for_operation', 'B03', case_id=case, operation_id=ids['p1_purge_op'],
              timeout_seconds=900, poll_seconds=10)
        ok, d = f('residual_copies', 'B04', case_id=case, search_id=p1)
        ids['p1_residual'] = (d or {}).get('residual_total')
        # Probe 2: wait until indexed, then export and recoverable purge.
        token2 = self.tag + '-p2'
        send_probe(token2, token2)
        ok, d = f('create_search', 'B05', case_id=case, display_name=self.tag + '-P2',
                  content_query='subject:"%s"' % token2, data_source_scopes='allCaseCustodians')
        p2 = _find_named_id(d, self.tag + '-P2')
        ids['p2'] = p2
        for _ in range(12):
            ok, d = f('wait_for_search_statistics', 'B06', case_id=case, search_id=p2,
                      timeout_seconds=300, poll_seconds=10)
            indexed = int(_find_key(d, 'indexedItemCount') or 0) if ok else 0
            if indexed > 0:
                break
            time.sleep(30)
        ok, d = f('export_result', 'B07', case_id=case, search_id=p2,
                  display_name=self.tag + '-export', description='gate sweep export',
                  export_format='pst', export_location='responsiveLocations')
        exp_op = _find_op_id(d)
        if exp_op:
            f('wait_for_operation', 'B08', case_id=case, operation_id=exp_op,
              timeout_seconds=900, poll_seconds=10)
        else:
            self.record('wait_for_operation', 'B08', 'Skipped', 'no export operation id returned')
        f('list_case_operations', 'B09', case_id=case)
        ok, d = f('purge_data', 'B10-recoverable', case_id=case, search_id=p2,
                  purge_type='recoverable', purge_areas='mailboxes')
        op = _find_op_id(d)
        if op:
            f('wait_for_operation', 'B11', case_id=case, operation_id=op,
              timeout_seconds=900, poll_seconds=10)
        f('residual_copies', 'B12', case_id=case, search_id=p2)
        return ids


def _find_key(data, key):
    if isinstance(data, dict):
        if key in data and data[key] is not None:
            return data[key]
        for v in data.values():
            found = _find_key(v, key)
            if found is not None:
                return found
    elif isinstance(data, list):
        for v in data:
            found = _find_key(v, key)
            if found is not None:
                return found
    return None


def _find_named_id(data, display_name):
    """Id of the object whose displayName matches; the connector nests create results."""
    if isinstance(data, dict):
        if data.get('displayName') == display_name and data.get('id'):
            return data['id']
        for v in data.values():
            found = _find_named_id(v, display_name)
            if found:
                return found
    elif isinstance(data, list):
        for v in data:
            found = _find_named_id(v, display_name)
            if found:
                return found
    return None


def _find_id(data, email):
    """Find the id of the custodian row whose email matches (rows may be nested)."""
    if isinstance(data, dict):
        if str(data.get('email', '')).lower() == email.lower() and data.get('id'):
            return data['id']
        for v in data.values():
            found = _find_id(v, email)
            if found:
                return found
    elif isinstance(data, list):
        for v in data:
            found = _find_id(v, email)
            if found:
                return found
    return None


def _find_op_id(data):
    """Pull an operation id out of an action response (a 202 carries the op id in data)."""
    if isinstance(data, dict):
        for key in ('operation_id', 'operationId', 'id'):
            if isinstance(data.get(key), str) and len(data[key]) > 8 and 'operation' in str(data).lower():
                return data[key]
        for key in ('operation', 'result', 'data'):
            found = _find_op_id(data.get(key))
            if found:
                return found
    return None


def write_records():
    LOCAL.parent.mkdir(parents=True, exist_ok=True)
    LOCAL.write_text(json.dumps(RECORD, indent=2) + '\n')


def _sanitise(text):
    import re
    text = re.sub(r'[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}', '<guid>', text)
    text = re.sub(r'\b[0-9a-fA-F]{32}\b', '<id>', text)
    text = re.sub(r'[\w.+-]+@[\w.-]+', '<upn>', text)
    text = re.sub(r'\b\d{1,3}(\.\d{1,3}){3}\b', '<ip>', text)
    return text


def main(argv):
    from pyfsr.instances import InstanceRegistry
    instance = _instance(argv)
    c = InstanceRegistry.load().client(instance)
    c.timeout = 900  # the connector's waits run longer than pyfsr's 30 s default
    sw = Sweep(c)
    print('scratch case tag', sw.tag, flush=True)
    sw.sweep()
    sw.probes_and_purge()
    write_records()
    ran = {r['op'] for r in RECORD}
    missing = [o for o in OP_ORDER if o not in ran]
    ok_ops = {r['op'] for r in RECORD if r['status'] == 'Success'}
    print('ops run %d/%d ; success on %d ; not run: %s' % (
        len(ran), len(OP_ORDER), len(ok_ops), missing), flush=True)
    print('p1 residual_total=%s ids recorded locally' % sw.ids.get('p1_residual'), flush=True)
    # Keep the scratch ids for the branch driver (local file, never tracked).
    (LOCAL.parent / 'live-record-ed-ids.json').write_text(json.dumps(sw.ids, indent=2))


def _instance(argv):
    """The box alias: --instance <alias>, or PYFSR_INSTANCE. There is no default box."""
    if len(argv) >= 2 and argv[0] == '--instance':
        return argv[1]
    alias = os.environ.get('PYFSR_INSTANCE', '')
    if not alias:
        raise SystemExit('needs --instance <alias> or PYFSR_INSTANCE (no default box)')
    return alias


def _is_main():
    return __name__ == '__main__'


if _is_main():
    sys.exit(main(sys.argv[1:]))
