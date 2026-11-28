#!/usr/bin/env python3
"""Live branch runs for the EDiscovery Multi Mailbox Search and Triage playbook.

Triggers the installed playbook once per branch on the appliance with pyfsr
(trigger with top-level env inputs, as the UI does), answers the analyst gate
through manual_input.answer when the run pauses at it, and records each run's
pk and the outcome the run's Summarize Run step wrote. Probe mail for the
destructive branches is sent by this run and matches only its own token.

Branch outcomes (playbook outcome variable): purged_recoverable,
purged_permanent, purged_with_residual, exported, no_action, no_hits.

Appends to scratch/live-branch-runs.json (local, never tracked). The tracked
docs/live-record.json gets one row per branch: branch, status, run pk, outcome.

Usage (from the Miscellaneous checkout):
  envrun fortisoar/scratch/.env.m365 -- <pyfsr-python> -W ignore \
      ~/PycharmProjects/ConnectorsV2/microsoft-purview-ediscovery/tools/purview_branches.py [branch ...]
"""

from __future__ import annotations

import json
import os
import pathlib
import secrets
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import purview_sweep as ls  # noqa: E402

PLAYBOOK_NAME = 'EDiscovery Multi Mailbox Search and Triage'
LOCAL = ls.MISC / 'fortisoar/scratch/live-branch-runs.json'
RESULTS = []


def playbook_uuid(c):
    """The copy whose uuid is the repo's playbook uuid (its connector steps run 2.0.1).

    The box can hold an older copy of the same playbook under another uuid; its
    connector steps resolve to the older connector version, so it is never used.
    """
    want = json.loads((ls.REPO / 'playbooks' / 'playbooks.json').read_text())['data'][0]['workflows'][0]['uuid']
    r = c.get('/api/3/workflows?name=%s&$limit=50' % PLAYBOOK_NAME.replace(' ', '%20'))
    for m in r.get('hydra:member', []):
        if m.get('name') == PLAYBOOK_NAME and m['@id'].rsplit('/', 1)[-1] == want:
            return want
    raise SystemExit('the repo playbook uuid is not installed on the box')


def find_key(obj, key):
    if isinstance(obj, dict):
        if key in obj and obj[key] not in (None, ''):
            return obj[key]
        for v in obj.values():
            found = find_key(v, key)
            if found is not None:
                return found
    elif isinstance(obj, list):
        for v in obj:
            found = find_key(v, key)
            if found is not None:
                return found
    return None


def run_branch(c, pb, name, inputs, gate_option=None, probe_token=None, wait_index=0,
               expect=None):
    """Trigger one branch; answer the analyst gate when it pauses; return the run record."""
    if probe_token:
        ls.send_probe(probe_token, probe_token)
    if wait_index:
        time.sleep(wait_index)
    resp = c.playbooks.trigger(pb, env=inputs)
    task_id = resp.task_ids[0]
    answered = None
    deadline = time.time() + 1800
    status = 'Running'
    while time.time() < deadline:
        pending = c.manual_input.pending_for_run(task_id) or []
        if not pending:
            tree = c.playbooks.run_tree(task_id)
            for ch in getattr(tree, 'children', []) or []:
                if getattr(ch, 'task_id', None):
                    pending = c.manual_input.pending_for_run(ch.task_id) or []
                    if pending:
                        break
        if pending and gate_option and answered is None:
            mi = pending[0]
            mi_id = mi.id if hasattr(mi, 'id') else mi.get('id')
            c.manual_input.answer(input_id=mi_id, option=gate_option)
            answered = gate_option
            print('  gate answered: %s' % gate_option, flush=True)
        elif pending and answered is None and not gate_option:
            raise SystemExit('unexpected analyst gate on a preselected branch')
        try:
            tree = c.playbooks.run_tree(task_id)
        except Exception:
            tree = None
        st = getattr(tree, 'status', None) if tree else None
        if st and str(st).lower() in ('finished', 'failed', 'completed', 'success', 'error'):
            status = str(st)
            break
        time.sleep(10)
    run_pk = getattr(tree, 'pk', None) if tree else None
    env = c.playbooks.run_env(task_id)
    dumped = env.model_dump() if hasattr(env, 'model_dump') else env
    outcome = find_key(dumped, 'outcome')
    rec = {'branch': name, 'run_pk': run_pk, 'status': status, 'outcome': outcome,
           'expected': expect, 'gate_answer': answered,
           'residual_total': find_key(dumped, 'residual_copies'),
           'indexed_items': find_key(dumped, 'indexed_items'),
           'unindexed_items': find_key(dumped, 'unindexed_items'),
           'total_items': find_key(dumped, 'total_items')}
    RESULTS.append(rec)
    print(json.dumps(rec, default=str), flush=True)
    # Two driver processes can share the log: merge by run pk rather than overwrite.
    prior = json.loads(LOCAL.read_text()) if LOCAL.exists() else []
    prior = [p for p in prior if p.get('run_pk') != run_pk]
    LOCAL.write_text(json.dumps(prior + [rec], indent=2, default=str) + '\n')
    return rec


def inputs_for(case, search, kql, purge='none', approver='soc-oncall@example.test',
               upns=None, incident_id=''):
    return {'approver': approver, 'case_name': case, 'user_upns': upns or ls.alicia(),
            'kql_query': kql, 'search_display_name': search, 'purge_choice': purge,
            'incident_id': incident_id}


def main(argv):
    from pyfsr.instances import InstanceRegistry
    c = InstanceRegistry.load().client('159')
    c.timeout = 900
    pb = playbook_uuid(c)
    print('playbook uuid resolved', flush=True)
    tag = 'SOCScratch-ed-' + secrets.token_hex(3)
    wanted = set(argv)

    def want(n):
        return not wanted or n in wanted

    # Each destructive branch uses a fresh probe token that only its own run matches.
    def kql_for(t):
        return 'subject:"%s"' % t

    if want('purged_recoverable'):
        t = tag + '-soft'
        run_branch(c, pb, 'purged_recoverable (preselected soft)',
                   inputs_for(tag + '-R1', tag + '-R1-s', kql_for(t), purge='soft'),
                   probe_token=t, wait_index=240, expect='purged_recoverable')
    if want('purged_recoverable_settled'):
        # Soft purge after the probe has settled (both copies indexed), so no unindexed copy stays.
        t = tag + '-settled'
        run_branch(c, pb, 'purged_recoverable (preselected soft, probe settled 15 min)',
                   inputs_for(tag + '-R11', tag + '-R11-s', kql_for(t), purge='soft'),
                   probe_token=t, wait_index=900, expect='purged_recoverable')
    if want('purged_permanent'):
        t = tag + '-hard'
        run_branch(c, pb, 'purged_permanent (preselected hard)',
                   inputs_for(tag + '-R2', tag + '-R2-s', kql_for(t), purge='hard'),
                   probe_token=t, wait_index=240, expect='purged_permanent')
    if want('purged_with_residual'):
        # Probe A is indexed before the run so the estimate sees a hit; probe B is sent
        # just before the run so its copy is still unindexed when the purge runs (the P-1
        # cause). The purge removes the indexed copy, the unindexed copy stays in the Inbox.
        t = tag + '-resid'
        ls.send_probe(t + '-A', t)
        time.sleep(240)
        ls.send_probe(t + '-B', t)
        run_branch(c, pb, 'purged_with_residual (hard; probe B unindexed at the purge)',
                   inputs_for(tag + '-R3', tag + '-R3-s', '"%s"' % t, purge='hard'),
                   probe_token=None, wait_index=0, expect='purged_with_residual')
    if want('exported'):
        t = tag + '-export'
        run_branch(c, pb, 'exported (preselected export)',
                   inputs_for(tag + '-R4', tag + '-R4-s', kql_for(t), purge='export'),
                   probe_token=t, wait_index=240, expect='exported')
    if want('no_action'):
        t = tag + '-noact'
        run_branch(c, pb, 'no_action (analyst gate: no action)',
                   inputs_for(tag + '-R5', tag + '-R5-s', kql_for(t)),
                   gate_option='no action', probe_token=t, wait_index=240, expect='no_action')
    if want('gate_export'):
        t = tag + '-gexp'
        run_branch(c, pb, 'exported (analyst gate: export)',
                   inputs_for(tag + '-R6', tag + '-R6-s', kql_for(t)),
                   gate_option='export', probe_token=t, wait_index=240, expect='exported')
    if want('gate_soft'):
        t = tag + '-gsoft'
        run_branch(c, pb, 'purged_recoverable (analyst gate: soft purge)',
                   inputs_for(tag + '-R7', tag + '-R7-s', kql_for(t)),
                   gate_option='soft purge', probe_token=t, wait_index=240,
                   expect='purged_recoverable')
    if want('gate_hard'):
        t = tag + '-ghard'
        run_branch(c, pb, 'purged_permanent (analyst gate: hard purge)',
                   inputs_for(tag + '-R8', tag + '-R8-s', kql_for(t)),
                   gate_option='hard purge', probe_token=t, wait_index=240,
                   expect='purged_permanent')
    if want('no_hits'):
        run_branch(c, pb, 'no_hits (query matches nothing)',
                   inputs_for(tag + '-R9', tag + '-R9-s', kql_for(tag + '-nohit')),
                   expect='no_hits')
    if want('adopt'):
        # Adopt Case: the sweep's case (found by display name). Adopt Search: a search this
        # run creates in that case beforehand, so the playbook finds it and keeps it.
        sweep_case = os.environ['SWEEP_TAG'] + '-A'
        adopt_search = tag + '-ADOPT'
        case_id = None
        cases = c.connectors.execute(ls.CONNECTOR, 'list_cases', version=ls.VERSION,
                                     params={'limit': 1000})
        case_id = ls._find_named_id(cases.get('data'), sweep_case)
        pre = c.connectors.execute(ls.CONNECTOR, 'create_search', version=ls.VERSION, params={
            'case_id': case_id, 'display_name': adopt_search,
            'content_query': 'subject:"%s-adopt"' % tag,
            'data_source_scopes': 'allCaseCustodians'})
        print('  pre-created adopt search: ok=%s' % bool(getattr(pre, 'ok', False)), flush=True)
        run_branch(c, pb, 'adopt case + adopt search (existing names)',
                   inputs_for(sweep_case, adopt_search, kql_for(tag + '-adopt')),
                   expect='no_hits')
    if want('recheck'):
        t = tag + '-recheck'
        run_branch(c, pb, 'recheck index path (probe sent immediately before the estimate)',
                   inputs_for(tag + '-R10', tag + '-R10-s', kql_for(t)),
                   gate_option='no action', probe_token=t, wait_index=0,
                   expect='no_action or no_hits')
    print('branch runs recorded: %d' % len(RESULTS), flush=True)
    merge_tracked()


def merge_tracked():
    """Rewrite the branch rows of docs/live-record.json from the local run log (no timestamps)."""
    tracked = ls.TRACKED
    rows = json.loads(tracked.read_text()) if tracked.exists() else []
    rows = [r for r in rows if not str(r.get('op', '')).startswith('playbook:')]
    runs = json.loads(LOCAL.read_text()) if LOCAL.exists() else []
    for rec in runs:
        rows.append({'op': 'playbook:' + PLAYBOOK_NAME, 'version': ls.VERSION,
                     'status': rec['status'], 'ref': 'run %s' % rec['run_pk'],
                     'outcome': 'branch %s: %s' % (rec['branch'], rec['outcome'])})
    for r in rows:
        r['outcome'] = ls._sanitise(str(r.get('outcome', '')))
    tracked.write_text(json.dumps(rows, indent=2) + '\n')
    print('tracked rows: %d' % len(rows), flush=True)


if __name__ == '__main__':
    if sys.argv[1:] == ['--merge']:
        merge_tracked()
    else:
        main(sys.argv[1:])
