"""Test fixtures for the Microsoft Purview eDiscovery connector.

- Stubs the FortiSOAR connector SDK (including the configuration writer the
  official connectors use to persist auth state).
- Registers the hyphenated connector directory as the importable virtual
  package ``purview_ediscovery``.
- Serves one loopback TLS server as BOTH the Entra ID authority and the
  Graph endpoint:

  * /{tenant}/oauth2/v2.0/token (client credentials grant, with a
    bad-secret switch) and the openid-configuration document
  * Graph v1.0 security namespace under
    /v1.0/security/cases/ediscoveryCases: cases (2 pages via nextLink,
    $filter by status), custodians with applyHold / removeHold / release /
    activate and their userSources / siteSources, noncustodialDataSources
    with the collection applyHold, searches (2 pages via nextLink,
    $expand=lastEstimateStatisticsOperation), additionalSources,
    estimateStatistics / exportResult / purgeData and
    reviewSets/addToReviewSet (202 + Location to the operation resource),
    case operations with $expand=search, PATCH and DELETE of searches,
    close / reopen / delete of cases.

One forced-status switch (STATE.next_status) produces 401 / 403 / 404 / 429
responses for the error-mapping tests, and an evil-location switch makes a
202 Location header point at a foreign host.

The certificate is created by openssl at session start; clients run with
verification disabled. No real network is touched.
"""

from __future__ import annotations

import json
import logging
import os
import ssl
import subprocess
import sys
import tempfile
import threading
import types
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

import pytest

CONNECTOR_DIR = Path(__file__).resolve().parent.parent

saved_configs = []          # every update_connnector_config call


def record_config(name, version, config, config_id):
    saved_configs.append({'connector_name': name, 'connector_version': version,
                          'config_id': config_id,
                          'keys': sorted(config.keys())})

# --- stub the FortiSOAR SDK so the connector imports standalone ----------
if "connectors" not in sys.modules:
    _connectors = types.ModuleType("connectors")
    _connectors.__path__ = []
    _core = types.ModuleType("connectors.core")
    _core.__path__ = []
    _connector_mod = types.ModuleType("connectors.core.connector")

    class ConnectorError(Exception):
        pass

    def get_logger(name):
        return logging.getLogger(name)

    class Connector:
        pass

    _connector_mod.ConnectorError = ConnectorError
    _connector_mod.get_logger = get_logger
    _connector_mod.Connector = Connector
    _core.connector = _connector_mod

    _utils_mod = types.ModuleType("connectors.core.utils")
    _utils_mod.update_connnector_config = record_config
    _core.utils = _utils_mod

    sys.modules["connectors"] = _connectors
    sys.modules["connectors.core"] = _core
    sys.modules["connectors.core.connector"] = _connector_mod
    sys.modules["connectors.core.utils"] = _utils_mod

# --- make the hyphenated dir importable as a package ----------------------
if "purview_ediscovery" not in sys.modules:
    _pkg = types.ModuleType("purview_ediscovery")
    _pkg.__path__ = [str(CONNECTOR_DIR)]
    sys.modules["purview_ediscovery"] = _pkg

TENANT = 'testtenant'
CLIENT_ID = 'purview-app-client-id'
CLIENT_SECRET = 'purview-app-secret'
ACCESS_TOKEN = 'ediscovery-access-token'
T = '2026-01-01T00:00:00Z'   # one timestamp for every fake resource

CASES_PATH = '/v1.0/security/cases/ediscoveryCases'

CASE_ACTIVE = {
    '@odata.type': 'microsoft.graph.security.ediscoveryCase',
    'id': 'case-active', 'displayName': 'Case One',
    'description': 'First case', 'status': 'active', 'externalId': 'EXT-1',
    'createdDateTime': T, 'lastModifiedDateTime': T,
}
CASE_CLOSED = {
    '@odata.type': 'microsoft.graph.security.ediscoveryCase',
    'id': 'case-closed', 'displayName': 'Case Two',
    'description': 'Second case', 'status': 'closed', 'externalId': 'EXT-2',
    'createdDateTime': T, 'lastModifiedDateTime': T, 'closedDateTime': T,
}
CASE_EXTRA = {
    '@odata.type': 'microsoft.graph.security.ediscoveryCase',
    'id': 'case-extra', 'displayName': 'Case Three',
    'description': 'Third case', 'status': 'active',
    'createdDateTime': T, 'lastModifiedDateTime': T,
}
CUSTODIANS = [
    {'id': 'cust-1', 'email': 'alice@example.onmicrosoft.com',
     'displayName': 'Alice A', 'status': 'active', 'holdStatus': 'applied',
     'createdDateTime': T, 'lastModifiedDateTime': T},
    {'id': 'cust-2', 'email': 'bob@example.onmicrosoft.com',
     'displayName': 'Bob B', 'status': 'active', 'holdStatus': 'applied',
     'createdDateTime': T, 'lastModifiedDateTime': T},
    {'id': 'cust-released', 'email': 'carol@example.onmicrosoft.com',
     'displayName': 'Carol C', 'status': 'released', 'holdStatus': 'notApplied',
     'createdDateTime': T, 'lastModifiedDateTime': T, 'releasedDateTime': T},
]
USER_SOURCES = {
    'cust-1': [{'id': 'us-1', 'email': 'alice@example.onmicrosoft.com',
                'displayName': 'Alice mailbox', 'holdStatus': 'applied',
                'includedSources': 'mailbox, site',
                'siteWebUrl': 'https://example-my.sharepoint.com/personal/alice',
                'createdDateTime': T}],
    'cust-2': [],
}
SITE_SOURCES = {
    'cust-1': [{'id': 'ss-1', 'displayName': 'Legal Site',
                'holdStatus': 'applied',
                'site': {'id': 'site-1',
                         'webUrl': 'https://example.sharepoint.com/sites/legal'},
                'createdDateTime': T}],
    'cust-2': [],
}
NONCUSTODIAL = [
    {'id': 'ncds-1', 'status': 'Active', 'holdStatus': 'applied',
     'displayName': 'Shared mailbox', 'createdDateTime': T,
     'lastModifiedDateTime': T,
     'dataSource': {'@odata.type': 'microsoft.graph.security.userSource',
                    'id': 'us-nc-1',
                    'email': 'shared@example.onmicrosoft.com'}},
]
SEARCHES = [
    {'id': 'search-1', 'displayName': 'Search One', 'description': 'First search',
     'contentQuery': 'subject:"Quarterly Financials"', 'dataSourceScopes': 'none',
     'createdDateTime': T, 'lastModifiedDateTime': T},
    {'id': 'search-2', 'displayName': 'Search Two', 'description': 'Second search',
     'contentQuery': 'attachments:virus', 'dataSourceScopes': 'allTenantMailboxes',
     'createdDateTime': T, 'lastModifiedDateTime': T},
    {'id': 'search-3', 'displayName': 'Search Three',
     'contentQuery': 'filename:secret', 'dataSourceScopes': 'none',
     'createdDateTime': T, 'lastModifiedDateTime': T},
]
ESTIMATE_OP = {
    '@odata.type': 'microsoft.graph.security.ediscoveryEstimateOperation',
    'id': 'op-est-1', 'action': 'estimateStatistics', 'status': 'succeeded',
    'percentProgress': 100,
    'statisticsOptions': 'includeRefiners, includeQueryStats, '
                         'includeUnindexedStats, locationsWithoutHits',
    'indexedItemCount': 120, 'indexedItemsSize': 10485760,
    'unindexedItemCount': 3, 'unindexedItemsSize': 4096,
    'mailboxCount': 2, 'siteCount': 1,
    'createdDateTime': T, 'completedDateTime': T,
}
ADD_OP = {
    'id': 'op-add-1', 'action': 'addToReviewSet', 'status': 'succeeded',
    'percentProgress': 100, 'createdDateTime': T, 'completedDateTime': T,
}
PURGE_OP = {
    'id': 'op-purge-1', 'action': 'purgeData', 'status': 'running',
    'percentProgress': 10, 'createdDateTime': T,
}
EXPORT_OP = {
    'id': 'op-export-1', 'action': 'exportResult', 'status': 'succeeded',
    'percentProgress': 100, 'displayName': 'Export One',
    'description': 'First export', 'exportFormat': 'pst',
    'exportLocation': 'responsiveLocations', 'cloudAttachmentVersion': 'latest',
    'documentVersion': 'latest', 'createdDateTime': T, 'completedDateTime': T,
    'exportFileMetadata': [
        {'downloadUrl': 'https://graph.local.test/exports/export-1.zip',
         'fileName': 'export-1.zip', 'size': 20480},
    ],
}
REVIEW_SETS = [
    {'id': 'rs-1', 'displayName': 'Review Set One',
     'createdDateTime': T, 'lastModifiedDateTime': T},
]
OPERATIONS = {
    'op-est-1': dict(ESTIMATE_OP),
    'op-add-1': dict(ADD_OP),
    'op-purge-1': dict(PURGE_OP),
    'op-export-1': dict(EXPORT_OP),
}
_SEARCHES_AS_SHIPPED = json.loads(json.dumps(SEARCHES))   # PATCH tests edit SEARCHES in place

OPERATION_SEARCH = {          # the search relationship of each operation
    'op-est-1': {'id': 'search-1', 'displayName': 'Search One'},
    'op-add-1': {'id': 'search-1', 'displayName': 'Search One'},
    'op-purge-1': {'id': 'search-1', 'displayName': 'Search One'},
    'op-export-1': {'id': 'search-1', 'displayName': 'Search One'},
}


class FakeState:
    def __init__(self):
        self.port = 0
        self.cert_paths = None
        self.reset()

    def reset(self):
        self.requests = []              # (method, path, grant or None)
        self.bodies = []                # (path, parsed json body)
        self.token_hits = 0
        self.bad_secret = False
        self.next_status = None         # forced HTTP error, applied once
        self.evil_location = False
        self.next_dynamic = 0
        self.dynamic_operations = {}
        self.created_custodians = []
        SEARCHES[:] = json.loads(json.dumps(_SEARCHES_AS_SHIPPED))
        self.mail = {                   # mailbox -> messages (any folder but Recoverable Items)
            'alice@example.onmicrosoft.com': [
                {'id': 'msg-a1', 'subject': 'Quarterly Financials', 'parentFolderId': 'inbox-id'},
                {'id': 'msg-a2', 'subject': 'Quarterly Financials', 'parentFolderId': 'sent-id'},
                {'id': 'msg-a3', 'subject': 'Lunch', 'parentFolderId': 'inbox-id'},
            ],
            'bob@example.onmicrosoft.com': [],
        }
        self.mail_searches = []         # (mailbox, $search text, ConsistencyLevel)
        self.applied_holds = []         # (kind, id or ids)
        self.created_user_sources = []
        self.created_site_sources = []
        self.created_noncustodial = []
        self.created_searches = []
        self.bound_custodian_sources = None
        self.created_additional_sources = []
        self.estimate_bodies = []
        self.purge_bodies = []
        self.export_bodies = []
        self.add_to_review_bodies = []
        self.updated_searches = []
        self.deleted = []               # (method, path)
        self.fail_emails = set()        # custodian POSTs answering 404
        self.operation_reads = {}       # operation id -> GET count
        self.flip_after = {}            # operation id -> (status, after N reads)
        self.search_estimates = {}      # search id -> kicked estimate op id


STATE = FakeState()

GRAPH_HOST_LABEL = 'graph.local.test'   # only used inside the token scope


def _op_location(operation_id):
    return 'https://127.0.0.1:{0}{1}/{2}'.format(STATE.port, CASES_PATH,
                                                 'case-active', operation_id)


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        pass

    def _send(self, status, body, content_type='application/json',
              extra_headers=None):
        payload = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header('Content-Type', content_type)
        self.send_header('Content-Length', str(len(payload)))
        for key, value in (extra_headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(payload)

    def _form(self):
        length = int(self.headers.get('Content-Length') or 0)
        raw = self.rfile.read(length).decode()
        return {k: v[0] for k, v in parse_qs(raw).items()}

    def _json(self):
        length = int(self.headers.get('Content-Length') or 0)
        if not length:
            return {}
        try:
            return json.loads(self.rfile.read(length))
        except ValueError:
            return {}

    def _authorized(self):
        return self.headers.get('Authorization') == 'Bearer {0}'.format(ACCESS_TOKEN)

    def _forced_status(self):
        forced, STATE.next_status = STATE.next_status, None
        if not forced:
            return False
        headers = {}
        if forced.get('retry_after'):
            headers['Retry-After'] = str(forced['retry_after'])
        self._send(forced['status'],
                   {'error': {'code': forced['code'],
                              'message': forced['message']}},
                   extra_headers=headers)
        return True

    # --- HTTP verbs -----------------------------------------------------------

    def do_GET(self):
        path = urlparse(self.path).path
        query = parse_qs(urlparse(self.path).query)
        STATE.requests.append((self.command, path, None))
        if path.endswith('/.well-known/openid-configuration'):
            self._openid_configuration()
            return
        if not self._authorized():
            self._send(401, {'error': {'code': 'InvalidAuthenticationToken',
                                       'message': 'Bad token'}})
            return
        if self._forced_status():
            return
        if path == CASES_PATH or path.startswith(CASES_PATH + '/'):
            self._graph_get(path, query)
            return
        if path.startswith('/v1.0/users/') and path.endswith('/messages'):
            self._mail_search(path, query)
            return
        self._send(404, {'error': {'code': 'NotFound',
                                   'message': 'No such endpoint'}})
    def do_POST(self):
        path = urlparse(self.path).path
        grant = None
        body = None
        if path.endswith('/token'):
            body = self._form()
            grant = body.get('grant_type', '')
        STATE.requests.append((self.command, path, grant))
        if path.endswith('/token'):
            self._token_endpoint(body)
            return
        if not self._authorized():
            self._send(401, {'error': {'code': 'InvalidAuthenticationToken',
                                       'message': 'Bad token'}})
            return
        if self._forced_status():
            return
        body = self._json()
        if body:
            STATE.bodies.append((path, body))
        if path != CASES_PATH and not path.startswith(CASES_PATH + '/'):
            self._send(404, {'error': {'code': 'NotFound',
                                       'message': 'No such endpoint'}})
            return
        self._graph_post(path, body)

    def do_PATCH(self):
        path = urlparse(self.path).path
        STATE.requests.append((self.command, path, None))
        if not self._authorized():
            self._send(401, {'error': {'code': 'InvalidAuthenticationToken',
                                       'message': 'Bad token'}})
            return
        if self._forced_status():
            return
        body = self._json()
        STATE.bodies.append((path, body))
        search = self._find_search(path)
        if search is None:
            self._send(404, {'error': {'code': 'NotFound',
                                       'message': 'No such search'}})
            return
        search.update({k: v for k, v in body.items()})
        STATE.updated_searches.append(body)
        self._send(200, search)

    def do_DELETE(self):
        path = urlparse(self.path).path
        STATE.requests.append((self.command, path, None))
        if not self._authorized():
            self._send(401, {'error': {'code': 'InvalidAuthenticationToken',
                                       'message': 'Bad token'}})
            return
        if self._forced_status():
            return
        STATE.deleted.append((self.command, path))
        if path == '{0}/case-active'.format(CASES_PATH) or \
                '/searches/search-1' in path:
            self._send(204, b'', 'application/json')
            return
        self._send(404, {'error': {'code': 'NotFound',
                                   'message': 'No such endpoint'}})

    # --- authority ------------------------------------------------------------

    def _openid_configuration(self):
        base = 'https://127.0.0.1:{0}'.format(STATE.port)
        self._send(200, {
            'issuer': '{0}/{1}/v2.0'.format(base, TENANT),
            'authorization_endpoint': '{0}/{1}/oauth2/v2.0/authorize'.format(
                base, TENANT),
            'token_endpoint': '{0}/{1}/oauth2/v2.0/token'.format(base, TENANT),
            'device_authorization_endpoint':
                '{0}/{1}/oauth2/v2.0/devicecode'.format(base, TENANT),
            'response_types_supported': ['code'],
            'grant_types_supported': ['client_credentials'],
        })

    def _token_endpoint(self, body):
        STATE.token_hits += 1
        if STATE.bad_secret or body.get('client_secret') != CLIENT_SECRET:
            self._send(400, {'error': 'invalid_client',
                             'error_description': 'AADSTS7000215: invalid '
                                                  'client secret'})
            return
        if body.get('grant_type') != 'client_credentials':
            self._send(400, {'error': 'unsupported_grant_type',
                             'error_description': 'Unknown grant'})
            return
        self._send(200, {'access_token': ACCESS_TOKEN, 'token_type': 'Bearer',
                         'expires_in': 3600,
                         'scope': body.get('scope', '')})

    # --- graph: GET -------------------------------------------------------------

    def _find_search(self, path):
        for search in SEARCHES:
            if path == '{0}/case-active/searches/{1}'.format(CASES_PATH,
                                                             search['id']):
                return search
        return None

    def _paged(self, items, query, path):
        offset = 0
        if query.get('$skiptoken'):
            try:
                offset = int(query['$skiptoken'][0])
            except ValueError:
                offset = 0
        window = items[offset:offset + 2]   # fixed two-item pages
        page = {'value': window}
        if offset + len(window) < len(items):
            next_path = '{0}?$skiptoken={1}'.format(path.split('?')[0],
                                                    offset + len(window))
            # a real nextLink carries the expand and filter options along
            for key in ('$expand', '$filter'):
                if query.get(key):
                    next_path += '&{0}={1}'.format(
                        key, quote(query[key][0], safe=''))
            page['@odata.nextLink'] = 'https://127.0.0.1:{0}{1}'.format(
                STATE.port, next_path)
        return page

    def _mail_search(self, path, query):
        mailbox = path[len('/v1.0/users/'):-len('/messages')]
        text = query.get('$search', [''])[0]
        STATE.mail_searches.append((mailbox, text, self.headers.get('ConsistencyLevel')))
        if self.headers.get('ConsistencyLevel') != 'eventual':
            self._send(400, {'error': {'code': 'BadRequest',
                                       'message': '$search needs ConsistencyLevel: eventual'}})
            return
        # the fake matches the quoted subject text of the KQL, as Graph does for subject:"..."
        body = text[1:-1] if text[:1] == '"' and text[-1:] == '"' else text
        needle = body.replace('\\"', '"')
        if ':' in needle:
            needle = needle.split(':', 1)[1].strip('"')
        hits = [m for m in STATE.mail.get(mailbox, []) if needle in m['subject']]
        self._send(200, {'value': hits})

    def _graph_get(self, path, query):
        if path == CASES_PATH:
            cases = [CASE_ACTIVE, CASE_CLOSED, CASE_EXTRA]
            status = query.get('$filter', [''])[0]
            if "status eq" in status and "'" in status:
                wanted = status.split("'")[1]
                cases = [c for c in cases if c['status'] == wanted]
            self._send(200, self._paged(cases, query, path))
            return
        rest = path[len(CASES_PATH) + 1:]
        if rest == 'case-active':
            self._send(200, dict(CASE_ACTIVE))
            return
        if rest.startswith('case-active/'):
            self._case_get(path, rest[len('case-active/'):], query)
            return
        self._send(404, {'error': {'code': 'NotFound',
                                   'message': 'No such case'}})

    def _case_get(self, path, rest, query):
        if rest == 'custodians':
            self._send(200, self._paged(CUSTODIANS, query, path))
            return
        if rest.startswith('custodians/'):
            tail = rest[len('custodians/'):]
            for custodian in CUSTODIANS:
                if tail == custodian['id']:
                    self._send(200, dict(custodian))
                    return
                if tail.startswith(custodian['id'] + '/'):
                    self._sources_get(path, custodian['id'],
                                      tail[len(custodian['id']) + 1:], query)
                    return
            self._send(404, {'error': {'code': 'NotFound',
                                       'message': 'No such custodian'}})
            return
        if rest == 'noncustodialDataSources':
            self._send(200, self._paged(NONCUSTODIAL, query, path))
            return
        if rest == 'searches':
            expand = query.get('$expand', [''])[0]
            page = self._paged(SEARCHES, query, path)
            if 'lastEstimateStatisticsOperation' in expand:
                for search in page['value']:
                    if search['id'] == 'search-1':
                        search['lastEstimateStatisticsOperation'] = \
                            dict(ESTIMATE_OP)
                    elif search['id'] in STATE.search_estimates:
                        operation_id = STATE.search_estimates[search['id']]
                        if operation_id in STATE.dynamic_operations:
                            search['lastEstimateStatisticsOperation'] = \
                                read_operation(operation_id)
            self._send(200, page)
            return
        search = self._find_search('{0}/case-active/{1}'.format(CASES_PATH, rest))
        if search is not None:
            payload = dict(search)
            expand = query.get('$expand', [''])[0]
            if 'lastEstimateStatisticsOperation' in expand \
                    and search['id'] == 'search-1':
                payload['lastEstimateStatisticsOperation'] = dict(ESTIMATE_OP)
            elif 'lastEstimateStatisticsOperation' in expand \
                    and search['id'] in STATE.search_estimates:
                operation_id = STATE.search_estimates[search['id']]
                if operation_id in STATE.dynamic_operations:
                    payload['lastEstimateStatisticsOperation'] = \
                        read_operation(operation_id)
            self._send(200, payload)
            return
        if rest == 'reviewSets':
            self._send(200, self._paged(REVIEW_SETS, query, path))
            return
        if rest.startswith('operations/'):
            operation_id = rest[len('operations/'):]
            if operation_id in OPERATIONS or \
                    operation_id in STATE.dynamic_operations:
                self._send(200, read_operation(operation_id))
                return
            self._send(404, {'error': {'code': 'NotFound',
                                       'message': 'No such operation'}})
            return
        if rest == 'operations':
            expand = query.get('$expand', [''])[0]
            items = []
            for operation_id, operation in list(OPERATIONS.items()) + \
                    list(STATE.dynamic_operations.items()):
                item = dict(operation)
                if 'search' in expand:
                    item['search'] = dict(OPERATION_SEARCH.get(operation_id)
                                          or STATE.operation_search_of(operation_id)
                                          or {})
                items.append(item)
            self._send(200, self._paged(items, query, path))
            return
        self._send(404, {'error': {'code': 'NotFound',
                                   'message': 'No such endpoint'}})

    def _sources_get(self, path, custodian_id, collection, query):
        if collection == 'userSources':
            self._send(200, self._paged(USER_SOURCES.get(custodian_id, []),
                                        query, path))
            return
        if collection == 'siteSources':
            self._send(200, self._paged(SITE_SOURCES.get(custodian_id, []),
                                        query, path))
            return
        self._send(404, {'error': {'code': 'NotFound',
                                   'message': 'No such collection'}})

    # --- graph: POST --------------------------------------------------------------

    def _case_post(self, rest, body):
        if rest == '':
            created = {'@odata.type': 'microsoft.graph.security.ediscoveryCase',
                       'id': 'case-new', 'displayName': body.get('displayName'),
                       'description': body.get('description', ''),
                       'status': 'active', 'createdDateTime': T,
                       'lastModifiedDateTime': T}
            self._send(201, created)
            return
        if rest == 'case-active/close' or rest == 'case-active/reopen':
            self._send(204, b'', 'application/json')
            return
        if rest == 'case-active/custodians':
            if body.get('email') in STATE.fail_emails:
                self._send(404, {'error': {'code': 'NotFound',
                                           'message': 'No such mailbox'}})
                return
            created = {'id': 'cust-new', 'email': body.get('email'),
                       'displayName': 'New Custodian', 'status': 'active',
                       'holdStatus': 'notApplied', 'createdDateTime': T,
                       'lastModifiedDateTime': T}
            STATE.created_custodians.append(body)
            self._send(201, created)
            return
        if rest.startswith('case-active/custodians/'):
            self._custodian_post(rest[len('case-active/custodians/'):], body)
            return
        if rest == 'case-active/noncustodialDataSources':
            created = {'id': 'ncds-new', 'status': 'Active',
                       'holdStatus': 'notApplied', 'createdDateTime': T,
                       'lastModifiedDateTime': T,
                       'dataSource': body.get('dataSource')}
            STATE.created_noncustodial.append(body)
            self._send(201, created)
            return
        if rest == 'case-active/noncustodialDataSources/applyHold':
            STATE.applied_holds.append(('noncustodial', body.get('ids')))
            self._send(202, b'', 'application/json')
            return
        if rest == 'case-active/searches':
            created = {'id': 'search-new', 'displayName': body.get('displayName'),
                       'description': body.get('description', ''),
                       'contentQuery': body.get('contentQuery', ''),
                       'dataSourceScopes': body.get('dataSourceScopes', 'none'),
                       'createdDateTime': T, 'lastModifiedDateTime': T}
            STATE.created_searches.append(body)
            STATE.bound_custodian_sources = body.get('custodianSources@odata.bind')
            self._send(201, created)
            return
        if rest.startswith('case-active/searches/'):
            self._search_post(rest[len('case-active/searches/'):], body)
            return
        if rest == 'case-active/reviewSets':
            created = {'id': 'rs-new', 'displayName': body.get('displayName'),
                       'createdDateTime': T, 'lastModifiedDateTime': T}
            self._send(201, created)
            return
        if rest.startswith('case-active/reviewSets/'):
            self._review_set_post(rest[len('case-active/reviewSets/'):], body)
            return
        self._send(404, {'error': {'code': 'NotFound',
                                   'message': 'No such endpoint'}})

    def _custodian_post(self, tail, body):
        parts = tail.split('/')
        custodian_id = parts[0]
        action = parts[1] if len(parts) > 1 else ''
        known_ids = [custodian['id'] for custodian in CUSTODIANS] + ['cust-new']
        if custodian_id not in known_ids:
            self._send(404, {'error': {'code': 'NotFound',
                                       'message': 'No such custodian'}})
            return
        if action == 'applyHold':
            STATE.applied_holds.append(('custodian', custodian_id))
            self._send(202, b'', 'application/json')
            return
        if action == 'removeHold':
            STATE.applied_holds.append(('custodian-remove', custodian_id))
            self._send(202, b'', 'application/json')
            return
        if action == 'release':
            STATE.applied_holds.append(('custodian-release', custodian_id))
            self._send(204, b'', 'application/json')
            return
        if action == 'activate':
            STATE.applied_holds.append(('custodian-activate', custodian_id))
            self._send(204, b'', 'application/json')
            return
        if action == 'userSources':
            created = {'id': 'us-new', 'email': body.get('email'),
                       'displayName': 'New user source',
                       'holdStatus': 'notApplied',
                       'includedSources': 'mailbox, site',
                       'createdDateTime': T}
            STATE.created_user_sources.append(body)
            self._send(201, created)
            return
        if action == 'siteSources':
            created = {'id': 'ss-new', 'displayName': 'New site source',
                       'holdStatus': 'notApplied', 'site': body.get('site'),
                       'createdDateTime': T}
            STATE.created_site_sources.append(body)
            self._send(201, created)
            return
        self._send(404, {'error': {'code': 'NotFound',
                                   'message': 'No such custodian action'}})

    def _search_post(self, tail, body):
        parts = tail.split('/')
        search_id = parts[0]
        action = parts[1] if len(parts) > 1 else ''
        if action == 'additionalSources':
            STATE.next_dynamic += 1
            created = {'id': 'asrc-{0}'.format(STATE.next_dynamic),
                       '@odata.type': body.get('@odata.type'),
                       'email': body.get('email'), 'site': body.get('site'),
                       'holdStatus': 'notApplied', 'createdDateTime': T}
            STATE.created_additional_sources.append(body)
            self._send(201, created)
            return
        if action == 'estimateStatistics':
            operation_id = 'op-est-{0}'.format(STATE.next_dynamic + 10)
            STATE.next_dynamic += 1
            STATE.dynamic_operations[operation_id] = {
                'id': operation_id, 'action': 'estimateStatistics',
                'status': 'running', 'percentProgress': 0,
                'statisticsOptions': body.get('statisticsOptions'),
                'createdDateTime': T}
            STATE.estimate_bodies.append(body)
            STATE.search_estimates[search_id] = operation_id
            self._send(202, b'', 'application/json',
                       extra_headers={'Location': self._operation_location(
                           'case-active', operation_id)})
            return
        if action == 'exportResult':
            STATE.export_bodies.append(body)
            self._send(202, b'', 'application/json',
                       extra_headers={'Location': self._operation_location(
                           'case-active', 'op-export-1')})
            return
        if action == 'purgeData':
            STATE.purge_bodies.append(body)
            self._send(202, b'', 'application/json',
                       extra_headers={'Location': self._operation_location(
                           'case-active', 'op-purge-1')})
            return
        self._send(404, {'error': {'code': 'NotFound',
                                   'message': 'No such search action'}})

    def _review_set_post(self, tail, body):
        parts = tail.split('/')
        review_set_id = parts[0]
        action = parts[1] if len(parts) > 1 else ''
        if review_set_id != 'rs-1' or action != 'addToReviewSet':
            self._send(404, {'error': {'code': 'NotFound',
                                       'message': 'No such review set action'}})
            return
        STATE.add_to_review_bodies.append(body)
        self._send(202, b'', 'application/json',
                   extra_headers={'Location': self._operation_location(
                       'case-active', 'op-add-1')})

    def _operation_location(self, case_id, operation_id):
        location = 'https://127.0.0.1:{0}{1}/{2}/operations/{3}'.format(
            STATE.port, CASES_PATH, case_id, operation_id)
        if STATE.evil_location:
            STATE.evil_location = False
            location = 'https://evil.example.com{0}/{1}/operations/{2}'.format(
                CASES_PATH, case_id, operation_id)
        return location

    def _graph_post(self, path, body):
        self._case_post(path[len(CASES_PATH) + 1:], body)


# dynamic operations need their search relationship for $expand=search
def _operation_search_of(self, operation_id):
    for operation_id_known, search in list(OPERATION_SEARCH.items()):
        if operation_id_known == operation_id:
            return search
    if operation_id.startswith('op-est-') and operation_id != 'op-est-1':
        return {'id': 'search-1', 'displayName': 'Search One'}
    return None


def read_operation(operation_id):
    """A copy of an operation resource, counting every read of it.

    ``STATE.flip_after[operation_id] = (status, n)`` turns the operation to
    that status (and, for an estimate, fills the statistics fields) on the
    n-th read - direct or through a search expansion - so the wait
    operations can be driven over the loopback server without sleeping.
    """
    operation = STATE.dynamic_operations.get(operation_id) \
        or OPERATIONS.get(operation_id)
    if operation is None:
        return None
    reads = STATE.operation_reads.get(operation_id, 0) + 1
    STATE.operation_reads[operation_id] = reads
    payload = dict(operation)
    flip = STATE.flip_after.get(operation_id)
    if flip and reads >= flip[1] and payload.get('status') != flip[0]:
        payload['status'] = flip[0]
        if flip[0] == 'succeeded':
            payload['percentProgress'] = 100
            payload['completedDateTime'] = T
            if payload.get('action') == 'estimateStatistics':
                payload.update({'indexedItemCount': 42,
                                'indexedItemsSize': 5242880,
                                'unindexedItemCount': 2,
                                'unindexedItemsSize': 2048,
                                'mailboxCount': 2, 'siteCount': 0})
    return payload


FakeState.operation_search_of = _operation_search_of


@pytest.fixture(scope='session')
def tls_server():
    workdir = tempfile.mkdtemp(prefix='purview-ediscovery-tests-')
    key = os.path.join(workdir, 'key.pem')
    cert = os.path.join(workdir, 'cert.pem')
    subprocess.run(['openssl', 'req', '-x509', '-newkey', 'rsa:2048',
                    '-keyout', key, '-out', cert, '-days', '2', '-nodes',
                    '-subj', '/CN=127.0.0.1'],
                   check=True, capture_output=True)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    server.socket = context.wrap_socket(server.socket, server_side=True)
    STATE.port = server.server_address[1]
    STATE.cert_paths = (key, cert)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield STATE
    server.shutdown()
    server.server_close()


@pytest.fixture()
def fake(tls_server):
    tls_server.reset()
    saved_configs.clear()
    return tls_server


@pytest.fixture()
def config(fake):
    port = STATE.port
    return {
        'tenant_id': TENANT,
        'client_id': CLIENT_ID,
        'client_secret': CLIENT_SECRET,
        'authority_host': 'https://127.0.0.1:{0}'.format(port),
        'graph_host': 'https://127.0.0.1:{0}'.format(port),
        'verify_ssl': False,
        'timeout': '15',
    }


@pytest.fixture()
def connector_info():
    return {'connector_name': 'microsoft-purview-ediscovery-v2',
            'connector_version': '2.0.0', 'config_id': 'cfg-123'}


def make_client(config, connector_info=None, **overrides):
    merged = dict(config)
    merged.update(overrides)
    from purview_ediscovery.connections import EdiscoveryClient
    return EdiscoveryClient(merged, connector_info)


# ---- build-time gates: repo root on the path, fsrpb reference store ------------

# ``typed/`` and ``playbooks/`` live at the repo root, next to the connector modules.
if str(CONNECTOR_DIR) not in sys.path:
    sys.path.insert(0, str(CONNECTOR_DIR))

import sqlite3  # noqa: E402


@pytest.fixture(scope="session")
def db_path(tmp_path_factory) -> Path:
    """The fsrpb reference store the scenario compile gates run against.

    ``FSRPB_DB`` names the store (for example the framework checkout's
    ``data/fsr_reference.db``). It is copied through a read-only SQLite backup,
    so a test run can never write to the source file. Unset or missing, the
    tests that need it skip; the rest of the suite does not depend on it.
    """
    raw = os.environ.get("FSRPB_DB", "")
    source = Path(raw).expanduser() if raw else None
    if source is None or not source.is_file():
        pytest.skip("FSRPB_DB must name an fsrpb reference store (fsr_reference.db)")
    dest = tmp_path_factory.mktemp("fsrpb") / "fsr_reference.db"
    src = sqlite3.connect(f"file:{source}?mode=ro", uri=True)
    try:
        dst = sqlite3.connect(str(dest))
        try:
            src.backup(dst)
        finally:
            dst.close()
    finally:
        src.close()
    return dest
