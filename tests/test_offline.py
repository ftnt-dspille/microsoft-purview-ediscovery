"""Offline tests for the Microsoft Purview eDiscovery connector.

Runs against a loopback TLS server that plays both the Entra ID authority
and the Graph v1.0 security namespace, so the real MSAL library performs a
real client-credentials token request without touching the network.
"""

from __future__ import annotations

import ast
import json
import re
from pathlib import Path

import pytest
from conftest import (CASE_ACTIVE, CASES_PATH, CLIENT_ID, STATE,
                      CLIENT_SECRET, CONNECTOR_DIR, TENANT, saved_configs)

from purview_ediscovery.auth import GraphAuth, authority_for_graph_host, persist
from purview_ediscovery.connections import (CASE_STATUSES, DATA_SOURCE_SCOPES,
                                            EdiscoveryClient, ConnectorError,
                                            check_location_url, csv_values,
                                            enum_value, segment, web_url)
from purview_ediscovery.operations import operations


def run(config, name, params=None, connector_info=None):
    return operations[name](config, params or {}, connector_info=connector_info)


# --- structural ------------------------------------------------------------

def test_info_json_and_operations_agree():
    info = json.loads((CONNECTOR_DIR / 'info.json').read_text())
    declared = {op['operation'] for op in info['operations']}
    assert declared == set(operations), 'info.json and operations.py disagree'
    assert info['name'] == 'microsoft-purview-ediscovery-v2'
    # Never pin the version: it must have a release-notes section and be the
    # newest one in release_notes.md.
    notes = (CONNECTOR_DIR / 'release_notes.md').read_text()
    headings = re.findall(r'^## (\d+\.\d+\.\d+)', notes, re.M)
    assert info['version'] in headings and headings[0] == info['version']
    assert info['publisher'] == 'Fortinet'
    annotations = {op['annotation'] for op in info['operations']}
    assert annotations == declared, 'every annotation must equal the operation'
    health = next(op for op in info['operations']
                  if op['operation'] == 'health_check')
    assert health['parameters'] == []
    secret_fields = [field for field in info['configuration']['fields']
                     if field['name'] == 'client_secret']
    assert secret_fields[0]['type'] == 'password'


def test_client_boundary_methods_exist():
    """Every EdiscoveryClient method called from operations.py exists."""
    source = (CONNECTOR_DIR / 'operations.py').read_text()
    tree = ast.parse(source)
    called = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) \
                and isinstance(node.func.value, ast.Name) \
                and node.func.value.id == 'client':
            called.add(node.func.attr)
    missing = sorted(c for c in called
                     if not callable(getattr(EdiscoveryClient, c, None)))
    assert not missing, 'operations.py calls missing methods: {0}'.format(missing)


# --- authentication ------------------------------------------------------------

def test_health_check_end_to_end(config, fake):
    result = run(config, 'health_check')
    assert result == {'status': 'success'}
    assert any(grant == 'client_credentials' for _, _, grant in fake.requests)
    tops = [path for _, path, _ in fake.requests if path == CASES_PATH]
    assert tops, 'health check reads the cases collection'


def test_missing_configuration_is_rejected(config):
    with pytest.raises(ConnectorError) as tenant_error:
        GraphAuth(dict(config, tenant_id=''))
    assert 'Tenant ID' in str(tenant_error.value)
    with pytest.raises(ConnectorError) as client_error:
        GraphAuth(dict(config, client_id=''))
    assert 'Client ID' in str(client_error.value)
    with pytest.raises(ConnectorError) as secret_error:
        GraphAuth(dict(config, client_secret=''))
    assert 'Client Secret' in str(secret_error.value)


def test_token_endpoint_error_is_reported(config, fake):
    STATE = fake
    STATE.bad_secret = True
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'health_check')
    assert 'Authentication failed' in str(excinfo.value)
    assert 'invalid_client' in str(excinfo.value)


def test_token_is_cached_through_the_connector_config(config, fake,
                                                      connector_info):
    first = run(config, 'list_cases', {}, connector_info)
    assert first['count'] >= 1
    assert fake.token_hits == 1
    assert config.get('msal_token_cache'), 'the cache must be persisted'
    assert saved_configs, 'the platform writer must be called'
    assert saved_configs[0]['connector_name'] == 'microsoft-purview-ediscovery-v2'
    second = run(config, 'get_case', {'case_id': 'case-active'}, connector_info)
    assert second['id'] == 'case-active'
    # the serialized MSAL cache travelled through the connector configuration,
    # so the follow-up operation signs in without any new token request
    assert fake.token_hits == 1


def test_persist_without_connector_info_is_memory_only(config):
    updates = {'msal_token_cache': '{"x": 1}'}
    persist(config, None, updates)
    assert config['msal_token_cache'] == '{"x": 1}'
    assert saved_configs == []


def test_persist_calls_the_platform_writer(config, connector_info, monkeypatch):
    import purview_ediscovery.auth as auth_module
    calls = []
    monkeypatch.setattr(auth_module, 'update_connnector_config',
                        lambda *a, **k: calls.append(a))
    auth_module.persist(config, connector_info, {'msal_token_cache': '{}'})
    assert len(calls) == 1
    name, version, saved, config_id = calls[0]
    assert name == 'microsoft-purview-ediscovery-v2'
    assert version == '2.0.0'
    assert config_id == 'cfg-123'
    assert saved['msal_token_cache'] == '{}'


def test_authority_follows_national_cloud_graph_hosts(config):
    auth = GraphAuth(dict(config, graph_host='https://graph.microsoft.us',
                          authority_host=''))
    assert auth.authority.startswith('https://login.microsoftonline.us/')
    auth = GraphAuth(dict(config, graph_host='https://graph.microsoft.com',
                          authority_host=''))
    assert auth.authority.startswith('https://login.microsoftonline.com/')
    assert auth.scope == 'https://graph.microsoft.com/.default'
    auth = GraphAuth(dict(config, graph_host='graph.microsoft.com',
                          authority_host=''))
    assert auth.graph_host == 'graph.microsoft.com'


# --- cases -----------------------------------------------------------------

def test_list_cases_follows_next_link(config, fake):
    result = run(config, 'list_cases', {'limit': 10})
    assert [case['id'] for case in result['items']] == \
        ['case-active', 'case-closed', 'case-extra']
    assert result['count'] == 3
    assert result['next_link'] is None


def test_list_cases_stops_at_limit(config, fake):
    result = run(config, 'list_cases', {'limit': 2})
    assert result['count'] == 2
    assert result['next_link'], 'more pages remain beyond the limit'


def test_list_cases_status_filter(config, fake):
    result = run(config, 'list_cases', {'status': 'closed'})
    assert [case['id'] for case in result['items']] == ['case-closed']
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'list_cases', {'status': 'bogus'})
    assert 'Status must be one of' in str(excinfo.value)


def test_create_get_close_reopen_delete_case(config, fake):
    created = run(config, 'create_case', {'display_name': 'New Case',
                                          'description': 'From a playbook'})
    assert created['id'] == 'case-new'
    assert created['displayName'] == 'New Case'
    case = run(config, 'get_case', {'case_id': 'case-active'})
    assert case == CASE_ACTIVE
    closed = run(config, 'close_case', {'case_id': 'case-active'})
    assert closed['status'] == 'success' and closed['case_id'] == 'case-active'
    reopened = run(config, 'reopen_case', {'case_id': 'case-active'})
    assert reopened['status'] == 'success'
    deleted = run(config, 'delete_case', {'case_id': 'case-active'})
    assert deleted['status'] == 'success'
    assert ('DELETE', '{0}/case-active'.format(CASES_PATH)) in fake.deleted
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'create_case', {})
    assert 'Display Name is required' in str(excinfo.value)


def test_id_segments_reject_path_characters(config, fake):
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'get_case', {'case_id': 'case-active/../../secret'})
    assert 'resource id' in str(excinfo.value)
    with pytest.raises(ConnectorError):
        run(config, 'get_case', {'case_id': ''})
    with pytest.raises(ConnectorError):
        run(config, 'get_search', {'case_id': 'case-active',
                                   'search_id': 'search-1?x=1'})


# --- error mapping ----------------------------------------------------------

@pytest.mark.parametrize('forced,expected_fragment', [
    ({'status': 401, 'code': 'InvalidAuthenticationToken',
      'message': 'Expired token'}, 'Authentication failed (HTTP 401'),
    ({'status': 403, 'code': 'Authorization_RequestDenied',
      'message': 'Insufficient privileges'}, 'Forbidden (HTTP 403'),
    ({'status': 404, 'code': 'ResourceNotFound',
      'message': 'case not found'}, 'Not found (HTTP 404'),
    ({'status': 429, 'code': 'throttled', 'message': 'too many requests',
      'retry_after': '30'}, 'Rate limited (HTTP 429'),
])
def test_graph_error_mapping(config, fake, forced, expected_fragment):
    fake.next_status = dict(forced)
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'get_case', {'case_id': 'case-active'})
    message = str(excinfo.value)
    assert expected_fragment in message
    if forced['status'] == 403:
        assert 'eDiscovery.Read.All' in message
    if forced['status'] == 404:
        assert 'does not exist' in message
    if forced['status'] == 429:
        assert 'Retry after 30 seconds' in message


# --- custodians ----------------------------------------------------------------

def test_create_custodian_applies_hold_by_default(config, fake):
    result = run(config, 'create_custodian',
                 {'case_id': 'case-active',
                  'email': 'dave@contoso.onmicrosoft.com'})
    assert result['custodian']['id'] == 'cust-new'
    assert result['custodian']['email'] == 'dave@contoso.onmicrosoft.com'
    assert result['hold_applied'] is True
    assert ('custodian', 'cust-new') in fake.applied_holds
    assert fake.created_custodians[0] == \
        {'email': 'dave@contoso.onmicrosoft.com'}


def test_create_custodian_without_hold(config, fake):
    result = run(config, 'create_custodian',
                 {'case_id': 'case-active',
                  'email': 'dave@contoso.onmicrosoft.com',
                  'apply_hold_to_sources': False})
    assert result['hold_applied'] is False
    assert fake.applied_holds == []
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'create_custodian', {'case_id': 'case-active',
                                         'email': 'not-an-address'})
    assert 'SMTP' in str(excinfo.value)


def test_list_and_get_custodians(config, fake):
    listing = run(config, 'list_custodians', {'case_id': 'case-active'})
    assert listing['count'] == 3
    custodian = run(config, 'get_custodian',
                    {'case_id': 'case-active', 'custodian_id': 'cust-1'})
    assert custodian['email'] == 'alice@contoso.onmicrosoft.com'
    assert custodian['holdStatus'] == 'applied'


def test_apply_and_remove_hold_over_a_csv(config, fake):
    result = run(config, 'apply_hold',
                 {'case_id': 'case-active',
                  'custodian_ids': 'cust-1, cust-2 ,cust-released'})
    assert result['requested'] == 3
    assert result['succeeded'] == ['cust-1', 'cust-2', 'cust-released']
    assert result['failed'] == []
    held = [entry for entry in fake.applied_holds if entry[0] == 'custodian']
    assert held == [('custodian', 'cust-1'), ('custodian', 'cust-2'),
                    ('custodian', 'cust-released')]
    removed = run(config, 'remove_hold',
                  {'case_id': 'case-active', 'custodian_ids': 'cust-1'})
    assert removed['succeeded'] == ['cust-1']
    assert ('custodian-remove', 'cust-1') in fake.applied_holds


def test_apply_hold_reports_single_failures(config, fake):
    result = run(config, 'apply_hold',
                 {'case_id': 'case-active',
                  'custodian_ids': 'cust-1, cust-missing'})
    assert result['succeeded'] == ['cust-1']
    assert len(result['failed']) == 1
    assert result['failed'][0]['id'] == 'cust-missing'
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'apply_hold',
            {'case_id': 'case-active', 'custodian_ids': 'cust-missing'})
    assert 'No such custodian' in str(excinfo.value) or \
        'Not found' in str(excinfo.value)
    with pytest.raises(ConnectorError) as empty:
        run(config, 'apply_hold', {'case_id': 'case-active', 'custodian_ids': ', ,'})
    assert 'at least one value' in str(empty.value)


def test_release_and_activate_custodian(config, fake):
    released = run(config, 'release_custodian',
                   {'case_id': 'case-active', 'custodian_id': 'cust-released'})
    assert released['status'] == 'success'
    assert ('custodian-release', 'cust-released') in fake.applied_holds
    activated = run(config, 'activate_custodian',
                    {'case_id': 'case-active', 'custodian_id': 'cust-released'})
    assert activated['status'] == 'success'
    assert ('custodian-activate', 'cust-released') in fake.applied_holds


def test_create_custodians_bulk_creates_and_holds(config, fake):
    result = run(config, 'create_custodians',
                 {'case_id': 'case-active',
                  'emails': 'dave@contoso.onmicrosoft.com, '
                            'erin@contoso.onmicrosoft.com'})
    assert result['requested'] == 2
    assert result['created_count'] == 2
    assert result['exists_count'] == 0 and result['failed_count'] == 0
    assert [row['status'] for row in result['results']] == \
        ['created', 'created']
    assert result['custodian_ids'] == 'cust-new,cust-new'
    assert [row['email'] for row in fake.created_custodians] == \
        ['dave@contoso.onmicrosoft.com', 'erin@contoso.onmicrosoft.com']
    held = [entry for entry in fake.applied_holds if entry[0] == 'custodian']
    assert held == [('custodian', 'cust-new'), ('custodian', 'cust-new')]


def test_create_custodians_matches_existing_custodians(config, fake):
    result = run(config, 'create_custodians',
                 {'case_id': 'case-active',
                  'emails': 'alice@contoso.onmicrosoft.com, '
                            'dave@contoso.onmicrosoft.com'})
    statuses = {row['email']: row['status'] for row in result['results']}
    assert statuses['alice@contoso.onmicrosoft.com'] == 'exists'
    assert statuses['dave@contoso.onmicrosoft.com'] == 'created'
    assert result['exists_count'] == 1 and result['created_count'] == 1
    ids = result['custodian_ids'].split(',')
    assert 'cust-1' in ids and 'cust-new' in ids
    assert 'alice@contoso.onmicrosoft.com' not in \
        [row['email'] for row in fake.created_custodians], \
        'an existing custodian must not be created again'


def test_create_custodians_captures_per_item_failures(config, fake):
    fake.fail_emails.add('ghost@contoso.onmicrosoft.com')
    result = run(config, 'create_custodians',
                 {'case_id': 'case-active',
                  'emails': 'dave@contoso.onmicrosoft.com, '
                            'ghost@contoso.onmicrosoft.com, not-an-address'})
    assert result['created_count'] == 1 and result['failed_count'] == 2
    by_email = {row['email']: row for row in result['results']}
    ghost = by_email['ghost@contoso.onmicrosoft.com']
    assert ghost['status'] == 'failed' and ghost['custodian_id'] is None
    assert 'Not found' in ghost['error']
    bad = by_email['not-an-address']
    assert bad['status'] == 'failed' and 'SMTP' in bad['error']
    assert by_email['dave@contoso.onmicrosoft.com']['status'] == 'created'
    assert result['custodian_ids'] == 'cust-new', \
        'a failed address contributes no id'


def test_create_custodians_without_hold_and_empty_csv(config, fake):
    result = run(config, 'create_custodians',
                 {'case_id': 'case-active',
                  'emails': 'dave@contoso.onmicrosoft.com',
                  'apply_hold_to_sources': False})
    assert result['created_count'] == 1
    assert fake.applied_holds == [], 'no hold without the checkbox'
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'create_custodians',
            {'case_id': 'case-active', 'emails': ', ,'})
    assert 'at least one value' in str(excinfo.value)


def test_custodian_sources(config, fake):
    user_source = run(config, 'create_custodian_user_source',
                      {'case_id': 'case-active', 'custodian_id': 'cust-1',
                       'email': 'erin@contoso.onmicrosoft.com'})
    assert user_source['id'] == 'us-new'
    assert fake.created_user_sources[0] == {
        '@odata.type': 'microsoft.graph.security.userSource',
        'email': 'erin@contoso.onmicrosoft.com'}
    site_source = run(config, 'create_custodian_site_source',
                      {'case_id': 'case-active', 'custodian_id': 'cust-1',
                       'site_web_url': 'https://contoso.sharepoint.com/sites/finance'})
    assert site_source['id'] == 'ss-new'
    assert fake.created_site_sources[0] == {
        '@odata.type': 'microsoft.graph.security.siteSource',
        'site': {'webUrl': 'https://contoso.sharepoint.com/sites/finance'}}
    user_sources = run(config, 'list_custodian_user_sources',
                       {'case_id': 'case-active', 'custodian_id': 'cust-1'})
    assert [source['id'] for source in user_sources['items']] == ['us-1']
    site_sources = run(config, 'list_custodian_site_sources',
                       {'case_id': 'case-active', 'custodian_id': 'cust-1'})
    assert [source['id'] for source in site_sources['items']] == ['ss-1']
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'create_custodian_site_source',
            {'case_id': 'case-active', 'custodian_id': 'cust-1',
             'site_web_url': 'ftp://not-https'})
    assert 'https site URL' in str(excinfo.value)


# --- non-custodial data sources -----------------------------------------------

def test_create_noncustodial_data_source_email(config, fake):
    result = run(config, 'create_noncustodial_data_source',
                 {'case_id': 'case-active',
                  'email': 'shared@contoso.onmicrosoft.com'})
    assert result['noncustodial_data_source']['id'] == 'ncds-new'
    assert result['hold_applied'] is True
    created = fake.created_noncustodial[0]
    assert created['dataSource']['@odata.type'] == \
        'microsoft.graph.security.userSource'
    assert created['dataSource']['email'] == 'shared@contoso.onmicrosoft.com'
    assert ('noncustodial', ['ncds-new']) in fake.applied_holds


def test_create_noncustodial_data_source_site(config, fake):
    result = run(config, 'create_noncustodial_data_source',
                 {'case_id': 'case-active',
                  'site_web_url': 'https://contoso.sharepoint.com/sites/design',
                  'apply_hold_to_source': False})
    assert result['hold_applied'] is False
    created = fake.created_noncustodial[0]
    assert created['dataSource']['@odata.type'] == \
        'microsoft.graph.security.siteSource'
    assert created['dataSource']['site']['webUrl'] == \
        'https://contoso.sharepoint.com/sites/design'
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'create_noncustodial_data_source',
            {'case_id': 'case-active',
             'email': 'shared@contoso.onmicrosoft.com',
             'site_web_url': 'https://contoso.sharepoint.com/sites/design'})
    assert 'exactly one' in str(excinfo.value)
    with pytest.raises(ConnectorError) as missing:
        run(config, 'create_noncustodial_data_source', {'case_id': 'case-active'})
    assert 'exactly one' in str(missing.value)


def test_list_noncustodial_data_sources(config, fake):
    listing = run(config, 'list_noncustodial_data_sources',
                  {'case_id': 'case-active'})
    assert [source['id'] for source in listing['items']] == ['ncds-1']


# --- searches -------------------------------------------------------------------

def test_create_search_minimal(config, fake):
    result = run(config, 'create_search',
                 {'case_id': 'case-active', 'display_name': 'Bare Search'})
    assert result['search']['id'] == 'search-new'
    assert result['additional_sources'] == []
    created = fake.created_searches[0]
    assert created['displayName'] == 'Bare Search'
    assert 'custodianSources@odata.bind' not in created
    assert 'dataSourceScopes' not in created


def test_create_search_full(config, fake):
    additional = json.dumps([
        {'type': 'user', 'email': 'frank@contoso.onmicrosoft.com'},
        {'type': 'site', 'site_web_url': 'https://contoso.sharepoint.com/sites/hr'},
    ])
    result = run(config, 'create_search', {
        'case_id': 'case-active',
        'display_name': 'Wide Search',
        'description': 'Everything relevant',
        'content_query': 'subject:"Quarterly Financials"',
        'data_source_scopes': 'allTenantMailboxes',
        'additional_sources': additional,
        'custodian_ids': 'cust-1, cust-2',
    })
    assert result['search']['id'] == 'search-new'
    created = fake.created_searches[0]
    assert created['contentQuery'] == 'subject:"Quarterly Financials"'
    assert created['dataSourceScopes'] == 'allTenantMailboxes'
    binds = fake.bound_custodian_sources
    assert '{0}/case-active/custodians/cust-1/userSources/us-1'.format(
        CASES_PATH) in binds[0]
    assert '{0}/case-active/custodians/cust-1/siteSources/ss-1'.format(
        CASES_PATH) in binds[1]
    assert len(binds) == 2, 'cust-2 has no sources yet, so it binds nothing'
    assert len(result['additional_sources']) == 2
    assert result['additional_sources'][0]['email'] == \
        'frank@contoso.onmicrosoft.com'
    assert fake.created_additional_sources[1]['site']['webUrl'] == \
        'https://contoso.sharepoint.com/sites/hr'


def test_create_search_validates_additional_sources(config, fake):
    with pytest.raises(ConnectorError) as bad_json:
        run(config, 'create_search',
            {'case_id': 'case-active', 'display_name': 'S',
             'additional_sources': 'not-json'})
    assert 'JSON array' in str(bad_json.value)
    with pytest.raises(ConnectorError) as bad_type:
        run(config, 'create_search',
            {'case_id': 'case-active', 'display_name': 'S',
             'additional_sources': '[{"type": "group", "email": "x"}]'})
    assert 'type must be' in str(bad_type.value)
    with pytest.raises(ConnectorError) as bad_url:
        run(config, 'create_search',
            {'case_id': 'case-active', 'display_name': 'S',
             'additional_sources': '[{"type": "site", "site_web_url": "nope"}]'})
    assert 'https site URL' in str(bad_url.value)


def test_update_search(config, fake):
    updated = run(config, 'update_search',
                  {'case_id': 'case-active', 'search_id': 'search-1',
                   'content_query': 'subject:virus', 'data_source_scopes': 'none'})
    assert updated['contentQuery'] == 'subject:virus'
    assert fake.updated_searches[-1] == {'contentQuery': 'subject:virus'}
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'update_search', {'case_id': 'case-active',
                                      'search_id': 'search-1'})
    assert 'at least one' in str(excinfo.value)


def test_list_searches_follows_next_link(config, fake):
    result = run(config, 'list_searches', {'case_id': 'case-active',
                                           'limit': 10})
    assert [search['id'] for search in result['items']] == \
        ['search-1', 'search-2', 'search-3']
    paged = run(config, 'list_searches', {'case_id': 'case-active', 'limit': 2})
    assert paged['count'] == 2 and paged['next_link']


def test_get_and_delete_search(config, fake):
    search = run(config, 'get_search', {'case_id': 'case-active',
                                        'search_id': 'search-1'})
    assert search['lastEstimateStatisticsOperation']['id'] == 'op-est-1'
    bare = run(config, 'get_search', {'case_id': 'case-active',
                                      'search_id': 'search-2'})
    assert 'lastEstimateStatisticsOperation' not in bare
    deleted = run(config, 'delete_search', {'case_id': 'case-active',
                                            'search_id': 'search-1'})
    assert deleted['status'] == 'success'
    assert any(method == 'DELETE' and path.endswith('/searches/search-1')
               for method, path in fake.deleted)


# --- estimates and case operations -----------------------------------------------

def test_run_estimate_statistics(config, fake):
    result = run(config, 'run_estimate_statistics',
                 {'case_id': 'case-active', 'search_id': 'search-1'})
    assert result['action'] == 'estimateStatistics'
    assert result['status'] == 'running'
    assert result['statisticsOptions'] == ('includeRefiners, includeQueryStats, '
                                           'includeUnindexedStats, '
                                           'locationsWithoutHits')
    assert fake.estimate_bodies == [{'statisticsOptions': result[
        'statisticsOptions']}]


def test_run_estimate_statistics_custom_options(config, fake):
    result = run(config, 'run_estimate_statistics',
                 {'case_id': 'case-active', 'search_id': 'search-1',
                  'statistics_options': 'includeQueryStats, advancedIndexing'})
    assert result['statisticsOptions'] == \
        'includeQueryStats, advancedIndexing'
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'run_estimate_statistics',
            {'case_id': 'case-active', 'search_id': 'search-1',
             'statistics_options': 'includeRefiners, bogus'})
    assert 'Statistics Options must be' in str(excinfo.value)


def test_get_search_statistics(config, fake):
    result = run(config, 'get_search_statistics',
                 {'case_id': 'case-active', 'search_id': 'search-1'})
    assert result['estimated'] is True
    assert result['lastEstimateStatistics'] == {
        'indexedItemCount': 120, 'indexedItemsSize': 10485760,
        'unindexedItemCount': 3, 'unindexedItemsSize': 4096,
        'mailboxCount': 2, 'siteCount': 1}
    assert result['operation']['status'] == 'succeeded'
    assert result['operation']['percentProgress'] == 100


def test_get_search_statistics_without_estimate(config, fake):
    result = run(config, 'get_search_statistics',
                 {'case_id': 'case-active', 'search_id': 'search-2'})
    assert result['estimated'] is False
    assert result['lastEstimateStatistics'] is None


class _FakeClock:
    """A monotonic clock whose sleep advances it one poll interval at a
    time, so the wait operations run deterministically with no waiting."""

    def __init__(self):
        self.now = 0.0

    def monotonic(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds


@pytest.fixture()
def fake_clock(monkeypatch):
    import purview_ediscovery.operations as ops_module
    clock = _FakeClock()
    monkeypatch.setattr(ops_module.time, 'monotonic', clock.monotonic)
    monkeypatch.setattr(ops_module.time, 'sleep', clock.sleep)
    return clock


def test_wait_for_operation_returns_finished_operation_immediately(config, fake, fake_clock):
    # fake_clock: on the real clock the first call's warm-up (~0.1 s when this
    # test runs alone) rounds elapsed_seconds to 0.1 and the test flakes.
    result = run(config, 'wait_for_operation',
                 {'case_id': 'case-active', 'operation_id': 'op-add-1'})
    assert result['operation']['status'] == 'succeeded'
    assert result['operation']['action'] == 'addToReviewSet'
    assert result['polls'] == 1
    assert result['elapsed_seconds'] == 0.0
    assert fake.operation_reads.get('op-add-1') == 1


def test_wait_for_operation_succeeds_after_polls(config, fake, fake_clock):
    fake.flip_after['op-purge-1'] = ('succeeded', 3)
    result = run(config, 'wait_for_operation',
                 {'case_id': 'case-active', 'operation_id': 'op-purge-1',
                  'timeout_seconds': 60, 'poll_seconds': 10})
    assert result['operation']['status'] == 'succeeded'
    assert result['operation']['percentProgress'] == 100
    assert result['polls'] == 3
    assert result['elapsed_seconds'] == 20.0


def test_wait_for_operation_reports_failure(config, fake, fake_clock):
    fake.flip_after['op-purge-1'] = ('failed', 2)
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'wait_for_operation',
            {'case_id': 'case-active', 'operation_id': 'op-purge-1',
             'timeout_seconds': 60, 'poll_seconds': 10})
    assert 'finished with status failed' in str(excinfo.value)
    assert 'purgeData' in str(excinfo.value)


def test_wait_for_operation_times_out(config, fake, fake_clock):
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'wait_for_operation',
            {'case_id': 'case-active', 'operation_id': 'op-purge-1',
             'timeout_seconds': 30, 'poll_seconds': 10})
    assert 'did not finish within 30s' in str(excinfo.value)
    assert 'running' in str(excinfo.value)


def test_wait_budget_validation(config, fake):
    with pytest.raises(ConnectorError) as zero:
        run(config, 'wait_for_operation',
            {'case_id': 'case-active', 'operation_id': 'op-purge-1',
             'timeout_seconds': 0})
    assert 'must be at least 1' in str(zero.value)
    with pytest.raises(ConnectorError) as not_a_number:
        run(config, 'wait_for_operation',
            {'case_id': 'case-active', 'operation_id': 'op-purge-1',
             'poll_seconds': 'soon'})
    assert 'must be a whole number' in str(not_a_number.value)


def test_wait_for_search_statistics_uses_the_recent_estimate(config, fake):
    result = run(config, 'wait_for_search_statistics',
                 {'case_id': 'case-active', 'search_id': 'search-1'})
    assert result['kicked'] is False
    assert result['estimated'] is True
    assert result['lastEstimateStatistics'] == {
        'indexedItemCount': 120, 'indexedItemsSize': 10485760,
        'unindexedItemCount': 3, 'unindexedItemsSize': 4096,
        'mailboxCount': 2, 'siteCount': 1}
    assert result['operation']['status'] == 'succeeded'
    assert fake.estimate_bodies == [], \
        'a recent succeeded estimate must not be re-run'


def test_wait_for_search_statistics_kicks_and_polls(config, fake, fake_clock):
    fake.flip_after['op-est-10'] = ('succeeded', 2)
    result = run(config, 'wait_for_search_statistics',
                 {'case_id': 'case-active', 'search_id': 'search-2'})
    assert result['kicked'] is True
    assert result['operation']['id'] == 'op-est-10'
    assert result['operation']['status'] == 'succeeded'
    assert result['lastEstimateStatistics']['indexedItemCount'] == 42
    assert result['lastEstimateStatistics']['mailboxCount'] == 2
    assert fake.estimate_bodies == [{
        'statisticsOptions': 'includeRefiners,includeQueryStats,'
                             'includeUnindexedStats,locationsWithoutHits'}]
    assert fake.search_estimates.get('search-2') == 'op-est-10'


def test_wait_for_search_statistics_times_out(config, fake, fake_clock):
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'wait_for_search_statistics',
            {'case_id': 'case-active', 'search_id': 'search-3',
             'timeout_seconds': 30, 'poll_seconds': 10})
    assert 'Search search-3 statistics did not finish within 30s' \
        in str(excinfo.value)
    assert 'running' in str(excinfo.value)


def test_list_case_operations(config, fake):
    listing = run(config, 'list_case_operations', {'case_id': 'case-active'})
    assert listing['count'] == 4
    actions = {operation['action'] for operation in listing['items']}
    assert actions == {'estimateStatistics', 'addToReviewSet', 'purgeData',
                       'exportResult'}
    # Graph v1.0 case operations expose no search relationship, so a Search ID
    # filter is refused instead of silently listing every operation.
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'list_case_operations',
            {'case_id': 'case-active', 'search_id': 'search-1'})
    assert 'Search ID filtering is not available' in str(excinfo.value)


# --- review sets -------------------------------------------------------------------

def test_review_sets(config, fake):
    created = run(config, 'create_review_set',
                  {'case_id': 'case-active', 'display_name': 'Fresh Set'})
    assert created['id'] == 'rs-new'
    listing = run(config, 'list_review_sets', {'case_id': 'case-active'})
    assert [review_set['id'] for review_set in listing['items']] == ['rs-1']
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'create_review_set', {'case_id': 'case-active'})
    assert 'Display Name is required' in str(excinfo.value)


def test_add_to_review_set(config, fake):
    result = run(config, 'add_to_review_set',
                 {'case_id': 'case-active', 'search_id': 'search-1',
                  'review_set_id': 'rs-1'})
    assert result['id'] == 'op-add-1'
    assert result['action'] == 'addToReviewSet'
    assert result['status'] == 'succeeded'
    assert fake.add_to_review_bodies == [{'search': {'id': 'search-1'}}]


# --- export and purge -----------------------------------------------------------

def test_export_result(config, fake):
    result = run(config, 'export_result', {
        'case_id': 'case-active', 'search_id': 'search-1',
        'display_name': 'Export Two', 'description': 'For counsel',
        'export_format': 'msg', 'cloud_attachment_version': 'recent100',
        'document_version': 'all', 'export_location': 'nonresponsiveLocations',
    })
    assert result['id'] == 'op-export-1'
    assert result['action'] == 'exportResult'
    files = result['exportFileMetadata']
    assert files[0]['fileName'] == 'export-1.zip'
    assert files[0]['downloadUrl'].startswith('https://')
    assert files[0]['size'] == 20480
    body = fake.export_bodies[0]
    assert body['displayName'] == 'Export Two'
    assert body['description'] == 'For counsel'
    assert body['exportFormat'] == 'msg'
    assert body['cloudAttachmentVersion'] == 'recent100'
    assert body['documentVersion'] == 'all'
    assert body['exportLocation'] == 'nonresponsiveLocations'
    assert body['exportCriteria'] == 'searchHits'
    assert body['additionalOptions'] == 'none'


def test_export_result_defaults_and_validation(config, fake):
    run(config, 'export_result',
        {'case_id': 'case-active', 'search_id': 'search-1',
         'display_name': 'Default Export'})
    body = fake.export_bodies[-1]
    assert body['exportFormat'] == 'pst'
    assert body['cloudAttachmentVersion'] == 'latest'
    assert body['documentVersion'] == 'latest'
    assert body['exportLocation'] == 'responsiveLocations'
    with pytest.raises(ConnectorError) as format_error:
        run(config, 'export_result',
            {'case_id': 'case-active', 'search_id': 'search-1',
             'display_name': 'X', 'export_format': 'eml'})
    assert 'Export Format must be one of' in str(format_error.value)
    with pytest.raises(ConnectorError) as name_error:
        run(config, 'export_result', {'case_id': 'case-active',
                                      'search_id': 'search-1'})
    assert 'Display Name is required' in str(name_error.value)


def test_purge_data(config, fake):
    result = run(config, 'purge_data',
                 {'case_id': 'case-active', 'search_id': 'search-1',
                  'purge_type': 'permanentlyDelete', 'purge_areas': 'mailboxes'})
    assert result['id'] == 'op-purge-1'
    assert result['action'] == 'purgeData'
    assert result['status'] == 'running'
    assert fake.purge_bodies == [
        {'purgeType': 'permanentlyDelete', 'purgeAreas': 'mailboxes'}]


def test_purge_data_validation(config, fake):
    with pytest.raises(ConnectorError) as purge_type:
        run(config, 'purge_data',
            {'case_id': 'case-active', 'search_id': 'search-1',
             'purge_type': 'softDelete', 'purge_areas': 'mailboxes'})
    assert 'Purge Type must be one of' in str(purge_type.value)
    with pytest.raises(ConnectorError) as purge_areas:
        run(config, 'purge_data',
            {'case_id': 'case-active', 'search_id': 'search-1',
             'purge_type': 'recoverable', 'purge_areas': 'onedrive'})
    assert 'Purge Areas must be one of' in str(purge_areas.value)
    with pytest.raises(ConnectorError) as required:
        run(config, 'purge_data', {'case_id': 'case-active',
                                   'search_id': 'search-1'})
    assert 'Purge Type is required' in str(required.value)
    assert fake.purge_bodies == [], 'no purge may start from invalid input'


# --- location guard ------------------------------------------------------------

def test_foreign_location_is_refused(config, fake):
    fake.evil_location = True
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'run_estimate_statistics',
            {'case_id': 'case-active', 'search_id': 'search-1'})
    assert 'points at' in str(excinfo.value)
    assert 'evil.example.com' in str(excinfo.value)


# --- helpers ---------------------------------------------------------------------

def test_csv_enum_segment_and_url_helpers():
    assert csv_values('a, b ,, c', 'Custodian IDs') == ['a', 'b', 'c']
    with pytest.raises(ConnectorError):
        csv_values('  ', 'Custodian IDs')
    with pytest.raises(ConnectorError):
        csv_values(['a'], 'Custodian IDs')
    assert enum_value('pst', ('pst', 'msg'), 'Export Format') == 'pst'
    with pytest.raises(ConnectorError):
        enum_value('nope', ('pst', 'msg'), 'Export Format')
    assert enum_value(None, ('pst', 'msg'), 'Export Format', default='pst') == 'pst'
    assert segment('case-1', 'Case ID') == 'case-1'
    assert web_url('contoso.sharepoint.com/sites/legal', 'Site') == \
        'https://contoso.sharepoint.com/sites/legal'
    with pytest.raises(ConnectorError):
        web_url('https://contoso.sharepoint.com', 'Site')
    assert check_location_url(
        'https://graph.microsoft.com/v1.0/a?b=c', 'graph.microsoft.com') == \
        '/v1.0/a?b=c'
    with pytest.raises(ConnectorError):
        check_location_url('https://evil.example.com/v1.0/a', 'graph.microsoft.com')
    with pytest.raises(ConnectorError):
        check_location_url('', 'graph.microsoft.com')


def test_status_constants_match_the_info_json_options():
    info = json.loads((CONNECTOR_DIR / 'info.json').read_text())
    status_options = next(
        parameter['options'] for operation in info['operations']
        if operation['operation'] == 'list_cases'
        for parameter in operation['parameters'] if parameter['name'] == 'status')
    assert set(status_options) == set(CASE_STATUSES)
    scope_options = next(
        parameter['options'] for operation in info['operations']
        if operation['operation'] == 'create_search'
        for parameter in operation['parameters']
        if parameter['name'] == 'data_source_scopes')
    assert set(scope_options) == set(DATA_SOURCE_SCOPES)


# --- generic Graph pass-through (execute_api_request, 1.0.2) -------------------

def test_execute_api_request_get_returns_status_and_body(config, fake):
    result = run(config, 'execute_api_request', {
        'method': 'GET', 'path': 'ediscoveryCases/case-active',
        'query': '{"$select": "id,displayName"}'})
    assert result['status_code'] == 200 and result['ok'] is True
    assert result['path'] == CASES_PATH + '/case-active'
    assert result['body']['id'] == 'case-active'
    assert result['location'] is None


def test_execute_api_request_absolute_url_on_the_graph_host(config, fake):
    url = 'https://127.0.0.1:{0}{1}/case-active?$select=id'.format(STATE.port, CASES_PATH)
    result = run(config, 'execute_api_request', {'method': 'GET', 'path': url})
    assert result['status_code'] == 200
    assert result['path'] == CASES_PATH + '/case-active'


def test_execute_api_request_returns_http_errors_without_raising(config, fake):
    fake.next_status = {'status': 404, 'code': 'ResourceNotFound',
                        'message': 'case not found'}
    result = run(config, 'execute_api_request',
                 {'method': 'GET', 'path': 'ediscoveryCases/missing'})
    assert result['status_code'] == 404
    assert result['ok'] is False
    assert result['body']['error']['code'] == 'ResourceNotFound'


def test_execute_api_request_post_sends_the_json_body(config, fake):
    result = run(config, 'execute_api_request', {
        'method': 'POST', 'path': 'ediscoveryCases',
        'body': '{"displayName": "scratch-api-request"}'})
    assert result['status_code'] in (200, 201)
    assert result['ok'] is True


@pytest.mark.parametrize('params,fragment', [
    ({'method': 'PUT', 'path': 'ediscoveryCases'}, 'Method must be one of'),
    ({'method': 'GET', 'path': ''}, 'Path is required'),
    ({'method': 'GET', 'path': '../../users'}, 'must not contain'),
    ({'method': 'GET', 'path': 'ediscoveryCases/../../users'}, 'must not contain'),
    ({'method': 'GET', 'path': 'ediscoveryCases/%2e%2e/x'}, 'must not contain'),
    ({'method': 'GET', 'path': 'ediscoveryCases?$top=1'}, 'must not carry a query'),
    ({'method': 'GET', 'path': 'ediscoveryCases/a#b'}, 'must not carry a query'),
    ({'method': 'GET', 'path': 'https://evil.example.com/v1.0/security/cases/x'},
     'points at'),
    ({'method': 'GET', 'path': 'http://127.0.0.1/v1.0/security/cases/x'},
     'must be an https URL'),
    ({'method': 'GET', 'path': 'ediscoveryCases/x', 'query': '[1, 2]'},
     'Query must be a JSON object'),
    ({'method': 'GET', 'path': 'ediscoveryCases/x', 'query': '{"$top": [1]}'},
     'must be a string, number or boolean'),
    ({'method': 'GET', 'path': 'ediscoveryCases/x', 'body': '{"a": 1}'},
     'only sent with POST or PATCH'),
    ({'method': 'POST', 'path': 'ediscoveryCases', 'body': '{not json'},
     'Body must be valid JSON'),
])
def test_execute_api_request_refuses_before_any_call(config, fake, params, fragment):
    before = len(STATE.requests)
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'execute_api_request', params)
    assert fragment in str(excinfo.value)
    assert len(STATE.requests) == before, 'a refused request must not reach the server'


def test_execute_api_request_absolute_path_must_stay_in_the_namespace(config, fake):
    url = 'https://127.0.0.1:{0}/v1.0/users'.format(STATE.port)
    before = len(STATE.requests)
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'execute_api_request', {'method': 'GET', 'path': url})
    assert 'lie under' in str(excinfo.value)
    assert len(STATE.requests) == before


def test_api_request_target_helper_shapes():
    from purview_ediscovery.connections import api_request_target
    assert api_request_target('ediscoveryCases/x', 'graph.example.com') == (
        CASES_PATH + '/x', {})
    assert api_request_target('/ediscoveryCases/x/', 'graph.example.com') == (
        CASES_PATH + '/x', {})
    assert api_request_target('https://graph.example.com/v1.0/security/cases/a?$top=2',
                              'graph.example.com') == ('/v1.0/security/cases/a', {'$top': '2'})


def test_graph_401_unknown_error_reads_as_a_missing_case(config, fake):
    """Live finding (1.0.2): Graph answers a deleted or unknown case id with
    401 UnknownError. That is not a credential failure, so the message must not
    blame the token; the real 401 (InvalidAuthenticationToken) keeps its text."""
    fake.next_status = {'status': 401, 'code': 'UnknownError', 'message': 'Unknown'}
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'get_case', {'case_id': 'case-active'})
    message = str(excinfo.value)
    assert 'Not found or not accessible (HTTP 401 UnknownError)' in message
    assert 'does not exist in this tenant' in message
    assert 'being deleted' in message
    assert 'Authentication failed' not in message


def test_residual_copies_counts_each_custodian(config, fake):
    result = run(config, 'residual_copies',
                 {'case_id': 'case-active', 'search_id': 'search-1'})
    assert result['content_query'] == 'subject:"Quarterly Financials"'
    by_email = {c['email']: c['residual_copies'] for c in result['custodians']}
    assert by_email['alice@contoso.onmicrosoft.com'] == 2
    assert by_email['bob@contoso.onmicrosoft.com'] == 0
    assert result['residual_total'] == 2
    assert fake.mail_searches, 'the mailbox search must have been sent'
    for mailbox, text, consistency in fake.mail_searches:
        assert consistency == 'eventual'
        assert text == '"subject:\\"Quarterly Financials\\""'


def test_residual_copies_moved_copy_is_not_counted(config, fake):
    # A purge that moved the copy out of the mail folders leaves nothing to find.
    fake.mail['alice@contoso.onmicrosoft.com'] = [
        {'id': 'msg-a3', 'subject': 'Lunch', 'parentFolderId': 'inbox-id'}]
    result = run(config, 'residual_copies',
                 {'case_id': 'case-active', 'search_id': 'search-1'})
    assert result['residual_total'] == 0
    assert all(c['residual_copies'] == 0 for c in result['custodians'])


def test_residual_copies_needs_the_search_query(config, fake, monkeypatch):
    from purview_ediscovery import operations as ops_module

    def no_query(self, path, query=None, json_body=None, headers=None):
        return {'id': 'search-x', 'contentQuery': ''}

    monkeypatch.setattr(ops_module.EdiscoveryClient, 'execute', no_query)
    with pytest.raises(ConnectorError) as excinfo:
        run(config, 'residual_copies',
            {'case_id': 'case-active', 'search_id': 'search-x'})
    assert 'has no content query' in str(excinfo.value)
