"""Operation handlers for the Microsoft Purview eDiscovery connector.

Every handler is a plain function ``(config, params, connector_info=None, **_)``
returning a JSON-serializable dict, raising ConnectorError on failure. All
Graph paths live under the v1.0 security namespace:

    {graph_host}/v1.0/security/cases/ediscoveryCases/...
"""

from __future__ import annotations

import json
import time

from .connections import (API_REQUEST_METHODS, API_VERSION, CASE_STATUSES, DATA_SOURCE_SCOPES,
                          EXPORT_FORMATS,
                          EXPORT_LOCATIONS, EXPORT_VERSIONS, PURGE_AREAS,
                          PURGE_TYPES, SITE_SOURCE_TYPE, STATISTICS_OPTIONS,
                          USER_SOURCE_TYPE, EdiscoveryClient, api_request_body,
                          api_request_query, api_request_target, bool_param,
                          csv_values, enum_value, int_param, optional_text,
                          segment, web_url)
from connectors.core.connector import ConnectorError

DEFAULT_STATISTICS_OPTIONS = ('includeRefiners,includeQueryStats,'
                              'includeUnindexedStats,locationsWithoutHits')


def _client(config, connector_info=None):
    return EdiscoveryClient(config, connector_info)


# --- health -------------------------------------------------------------------

def health_check(config, params=None, connector_info=None, **_):
    """Acquire a token and read one case; the cheapest authenticated call."""
    client = _client(config, connector_info)
    client.list_all(client.base_path, limit=1)
    return {'status': 'success'}


def _check_health(config, connector_info=None, **_):
    return health_check(config, {}, connector_info=connector_info)


# --- cases ----------------------------------------------------------------------

def list_cases(config, params, connector_info=None, **_):
    """List eDiscovery cases, optionally filtered by status, paged by nextLink."""
    client = _client(config, connector_info)
    query = {}
    status = optional_text(params.get('status'), 'Status').lower()
    if status:
        if status not in CASE_STATUSES:
            raise ConnectorError('Status must be one of: {0} (got {1!r})'.format(
                ', '.join(CASE_STATUSES), status))
        query['$filter'] = "status eq '{0}'".format(status)
    limit = int_param(params.get('limit'), None, 'Limit')
    if limit is not None:
        query['$top'] = min(limit, 1000)
    return client.list_all(client.base_path, query, limit=limit)


def create_case(config, params, connector_info=None, **_):
    """Create an eDiscovery case (displayName required, description optional)."""
    client = _client(config, connector_info)
    display_name = optional_text(params.get('display_name'), 'Display Name')
    if not display_name:
        raise ConnectorError('Display Name is required')
    body = {'displayName': display_name}
    description = optional_text(params.get('description'), 'Description')
    if description:
        body['description'] = description
    return client.execute('POST', client.base_path, json_body=body)


def get_case(config, params, connector_info=None, **_):
    """Read one eDiscovery case by id."""
    client = _client(config, connector_info)
    return client.execute('GET', client.case_path(params.get('case_id')))


def close_case(config, params, connector_info=None, **_):
    """Close an eDiscovery case."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    result = client.execute('POST', '{0}/close'.format(client.case_path(case_id)))
    result['case_id'] = case_id
    return result


def reopen_case(config, params, connector_info=None, **_):
    """Reopen a closed eDiscovery case."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    result = client.execute('POST', '{0}/reopen'.format(client.case_path(case_id)))
    result['case_id'] = case_id
    return result


def delete_case(config, params, connector_info=None, **_):
    """Delete an eDiscovery case."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    result = client.execute('DELETE', client.case_path(case_id))
    result['case_id'] = case_id
    return result


# --- custodians -------------------------------------------------------------------

def create_custodian(config, params, connector_info=None, **_):
    """Add a custodian to a case, then start the hold when asked.

    The Graph v1.0 create-custodian call accepts only the custodian's email;
    Apply Hold To Sources (default true) issues the explicit applyHold action
    for the new custodian right after it is created.
    """
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    email = optional_text(params.get('email'), 'Email')
    if not email or '@' not in email:
        raise ConnectorError("Email must be the custodian's SMTP address")
    apply_hold = bool_param(params.get('apply_hold_to_sources'), default=True)
    custodian = client.execute(
        'POST', '{0}/custodians'.format(client.case_path(case_id)),
        json_body={'email': email})
    result = {'custodian': custodian, 'hold_applied': False}
    if apply_hold:
        custodian_id = segment((custodian or {}).get('id'), 'Custodian ID')
        client.execute('POST', '{0}/custodians/{1}/applyHold'.format(
            client.case_path(case_id), custodian_id))
        result['hold_applied'] = True
    return result


def list_custodians(config, params, connector_info=None, **_):
    """List the custodians of a case, paged by nextLink."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    return client.list_all('{0}/custodians'.format(client.case_path(case_id)))


def get_custodian(config, params, connector_info=None, **_):
    """Read one custodian of a case."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    custodian_id = segment(params.get('custodian_id'), 'Custodian ID')
    return client.execute('GET', '{0}/custodians/{1}'.format(
        client.case_path(case_id), custodian_id))


def release_custodian(config, params, connector_info=None, **_):
    """Release a custodian from a case (removes holds and case association)."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    custodian_id = segment(params.get('custodian_id'), 'Custodian ID')
    return client.call_action('POST', '{0}/custodians/{1}/release'.format(
        client.case_path(case_id), custodian_id))


def activate_custodian(config, params, connector_info=None, **_):
    """Re-activate a released custodian."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    custodian_id = segment(params.get('custodian_id'), 'Custodian ID')
    return client.call_action('POST', '{0}/custodians/{1}/activate'.format(
        client.case_path(case_id), custodian_id))


def _hold_action(config, params, action, connector_info):
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    custodian_ids = csv_values(params.get('custodian_ids'), 'Custodian IDs')
    succeeded = []
    failed = []
    first_error = None
    for custodian_id in custodian_ids:
        try:
            path = '{0}/custodians/{1}/{2}'.format(
                client.case_path(case_id), segment(custodian_id, 'Custodian ID'),
                action)
            client.execute('POST', path)
            succeeded.append(custodian_id)
        except ConnectorError as error:
            failed.append({'id': custodian_id, 'error': str(error)})
            first_error = first_error or error
    if failed and not succeeded:
        raise first_error
    return {'requested': len(custodian_ids), 'succeeded': succeeded,
            'failed': failed}


def create_custodians(config, params, connector_info=None, **_):
    """Add every email in the CSV as a custodian of the case.

    Idempotent per email: the case's existing custodians are matched by
    address first, so a re-run reports those as 'exists' instead of failing
    on the duplicate. One email failing never aborts the batch - every
    failure is captured on its own result row.
    """
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    emails = csv_values(params.get('emails'), 'Emails')
    apply_hold = bool_param(params.get('apply_hold_to_sources'), default=True)
    existing = client.list_all('{0}/custodians'.format(client.case_path(case_id)))
    existing_by_email = {}
    for custodian in existing['items']:
        address = (custodian or {}).get('email')
        if isinstance(address, str) and address.strip():
            existing_by_email[address.strip().lower()] = custodian
    results = []
    custodian_ids = []
    for email in emails:
        if '@' not in email:
            results.append({'email': email, 'custodian_id': None,
                            'status': 'failed',
                            'error': "Email must be the custodian's SMTP "
                                     'address'})
            continue
        match = existing_by_email.get(email.lower())
        if match is not None:
            custodian_id = (match or {}).get('id')
            results.append({'email': email, 'custodian_id': custodian_id,
                            'status': 'exists'})
            if custodian_id:
                custodian_ids.append(str(custodian_id))
            continue
        try:
            custodian = client.execute(
                'POST', '{0}/custodians'.format(client.case_path(case_id)),
                json_body={'email': email})
            custodian_id = (custodian or {}).get('id')
            result = {'email': email, 'custodian_id': custodian_id,
                      'status': 'created'}
            if apply_hold and custodian_id:
                try:
                    client.execute('POST', '{0}/custodians/{1}/applyHold'.format(
                        client.case_path(case_id),
                        segment(custodian_id, 'Custodian ID')))
                except ConnectorError as hold_error:
                    result['warning'] = 'custodian created but applyHold ' \
                                        'failed: {0}'.format(hold_error)
            results.append(result)
            if custodian_id:
                custodian_ids.append(str(custodian_id))
        except ConnectorError as error:
            results.append({'email': email, 'custodian_id': None,
                            'status': 'failed', 'error': str(error)})
    return {'case_id': case_id, 'requested': len(emails),
            'created_count': sum(1 for r in results if r['status'] == 'created'),
            'exists_count': sum(1 for r in results if r['status'] == 'exists'),
            'failed_count': sum(1 for r in results if r['status'] == 'failed'),
            'results': results,
            'custodian_ids': ','.join(custodian_ids)}


def apply_hold(config, params, connector_info=None, **_):
    """Start applying hold to each listed custodian, one applyHold call per id."""
    return _hold_action(config, params, 'applyHold', connector_info)


def remove_hold(config, params, connector_info=None, **_):
    """Start removing hold from each listed custodian, one removeHold call per id."""
    return _hold_action(config, params, 'removeHold', connector_info)


# --- custodian data sources ---------------------------------------------------

def create_custodian_user_source(config, params, connector_info=None, **_):
    """Add the custodian's mailbox and OneDrive as a userSource."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    custodian_id = segment(params.get('custodian_id'), 'Custodian ID')
    email = optional_text(params.get('email'), 'Email')
    if not email or '@' not in email:
        raise ConnectorError('Email must be the SMTP address of the custodian '
                             'mailbox')
    return client.execute(
        'POST', '{0}/custodians/{1}/userSources'.format(
            client.case_path(case_id), custodian_id),
        json_body={'@odata.type': USER_SOURCE_TYPE, 'email': email})


def create_custodian_site_source(config, params, connector_info=None, **_):
    """Add a SharePoint site as one of the custodian's siteSources."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    custodian_id = segment(params.get('custodian_id'), 'Custodian ID')
    site_url = web_url(params.get('site_web_url'), 'Site Web URL')
    return client.execute(
        'POST', '{0}/custodians/{1}/siteSources'.format(
            client.case_path(case_id), custodian_id),
        json_body={'@odata.type': SITE_SOURCE_TYPE,
                   'site': {'webUrl': site_url}})


def list_custodian_user_sources(config, params, connector_info=None, **_):
    """List the userSources (mailbox and OneDrive) of a custodian."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    custodian_id = segment(params.get('custodian_id'), 'Custodian ID')
    return client.list_all('{0}/custodians/{1}/userSources'.format(
        client.case_path(case_id), custodian_id))


def list_custodian_site_sources(config, params, connector_info=None, **_):
    """List the siteSources (SharePoint sites) of a custodian."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    custodian_id = segment(params.get('custodian_id'), 'Custodian ID')
    return client.list_all('{0}/custodians/{1}/siteSources'.format(
        client.case_path(case_id), custodian_id))


# --- non-custodial data sources -------------------------------------------------

def create_noncustodial_data_source(config, params, connector_info=None, **_):
    """Add a mailbox (email) or SharePoint site (site_web_url) without a custodian.

    Exactly one of Email or Site Web URL must be provided. When Apply Hold To
    Source is true (default), the explicit applyHold action is issued for the
    new data source.
    """
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    email = optional_text(params.get('email'), 'Email')
    site_url = optional_text(params.get('site_web_url'), 'Site Web URL')
    if bool(email) == bool(site_url):
        raise ConnectorError('Provide exactly one of Email or Site Web URL')
    if email:
        if '@' not in email:
            raise ConnectorError('Email must be an SMTP address')
        data_source = {'@odata.type': USER_SOURCE_TYPE, 'email': email}
    else:
        data_source = {'@odata.type': SITE_SOURCE_TYPE,
                       'site': {'webUrl': web_url(site_url, 'Site Web URL')}}
    source = client.execute(
        'POST', '{0}/noncustodialDataSources'.format(client.case_path(case_id)),
        json_body={'dataSource': data_source})
    result = {'noncustodial_data_source': source, 'hold_applied': False}
    if bool_param(params.get('apply_hold_to_source'), default=True):
        source_id = segment((source or {}).get('id'), 'Data Source ID')
        client.execute('POST', '{0}/noncustodialDataSources/applyHold'.format(
            client.case_path(case_id)),
            json_body={'ids': [source_id]})
        result['hold_applied'] = True
    return result


def list_noncustodial_data_sources(config, params, connector_info=None, **_):
    """List the non-custodial data sources of a case, paged by nextLink."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    return client.list_all('{0}/noncustodialDataSources'.format(
        client.case_path(case_id)))


# --- searches ---------------------------------------------------------------------

def _search_body(params, for_update=False):
    body = {}
    display_name = optional_text(params.get('display_name'), 'Display Name')
    if display_name:
        body['displayName'] = display_name
    elif not for_update:
        raise ConnectorError('Display Name is required')
    description = optional_text(params.get('description'), 'Description')
    if description:
        body['description'] = description
    content_query = optional_text(params.get('content_query'), 'Content Query')
    if content_query:
        body['contentQuery'] = content_query
    scope = enum_value(params.get('data_source_scopes'), DATA_SOURCE_SCOPES,
                       'Data Source Scopes', default='none')
    if scope and scope != 'none':
        body['dataSourceScopes'] = scope
    return body


def _additional_sources(value):
    """A list of dataSource dicts from a JSON array string or a list."""
    if value in (None, '', 'null'):
        return []
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            raise ConnectorError('Additional Sources must be a JSON array such as '
                                 '[{"type": "user", "email": "user@contoso.example"}]')
    if not isinstance(value, list):
        raise ConnectorError('Additional Sources must be a JSON array')
    sources = []
    for index, entry in enumerate(value):
        if not isinstance(entry, dict):
            raise ConnectorError('Additional Sources entry {0} must be an '
                                 'object'.format(index))
        kind = str(entry.get('type') or '').strip().lower()
        if kind == 'user':
            email = optional_text(entry.get('email'), 'Additional Sources email')
            if not email or '@' not in email:
                raise ConnectorError('Additional Sources entry {0}: email must be '
                                     'an SMTP address'.format(index))
            sources.append({'@odata.type': USER_SOURCE_TYPE, 'email': email})
        elif kind == 'site':
            sources.append({'@odata.type': SITE_SOURCE_TYPE,
                            'site': {'webUrl': web_url(
                                entry.get('site_web_url') or entry.get('webUrl'),
                                'Additional Sources site_web_url')}})
        else:
            raise ConnectorError('Additional Sources entry {0}: type must be '
                                 '"user" or "site"'.format(index))
    return sources


def _custodian_source_binds(client, case_id, custodian_ids):
    """odata.bind URLs for every userSource and siteSource of the custodians."""
    binds = []
    for custodian_id in custodian_ids:
        custodian_id = segment(custodian_id, 'Custodian ID')
        for collection in ('userSources', 'siteSources'):
            listing = client.list_all('{0}/custodians/{1}/{2}'.format(
                client.case_path(case_id), custodian_id, collection))
            for source in listing['items']:
                source_id = segment(source.get('id'), 'Data Source ID')
                binds.append(client.absolute(client.case_path(
                    case_id, 'custodians', custodian_id, collection, source_id)))
    return binds


def create_search(config, params, connector_info=None, **_):
    """Create an eDiscovery search in a case.

    Custodian IDs are expanded to each custodian's existing userSources and
    siteSources (their mailboxes, OneDrives and sites) and bound through
    custodianSources@odata.bind. Additional Sources entries are added to the
    search through the additionalSources collection after creation.
    """
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    body = _search_body(params)
    custodian_ids = csv_values(params.get('custodian_ids'), 'Custodian IDs')
    binds = _custodian_source_binds(client, case_id, custodian_ids) \
        if custodian_ids else []
    if binds:
        body['custodianSources@odata.bind'] = binds
    search = client.execute('POST', '{0}/searches'.format(
        client.case_path(case_id)), json_body=body)
    result = {'search': search, 'additional_sources': []}
    search_id = segment((search or {}).get('id'), 'Search ID')
    for source in _additional_sources(params.get('additional_sources')):
        created = client.execute(
            'POST', '{0}/searches/{1}/additionalSources'.format(
                client.case_path(case_id), search_id),
            json_body=source)
        result['additional_sources'].append(created)
    return result


def update_search(config, params, connector_info=None, **_):
    """Update the name, description, query or scopes of an existing search."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    search_id = segment(params.get('search_id'), 'Search ID')
    body = _search_body(params, for_update=True)
    if not body:
        raise ConnectorError('Provide at least one of Display Name, Description, '
                             'Content Query or Data Source Scopes to update')
    return client.execute('PATCH', '{0}/searches/{1}'.format(
        client.case_path(case_id), search_id), json_body=body)


def list_searches(config, params, connector_info=None, **_):
    """List the searches of a case, paged by nextLink up to Limit."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    return client.list_all('{0}/searches'.format(client.case_path(case_id)),
                           limit=int_param(params.get('limit'), None, 'Limit'))


def get_search(config, params, connector_info=None, **_):
    """Read one search, expanding lastEstimateStatisticsOperation when present."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    search_id = segment(params.get('search_id'), 'Search ID')
    return client.execute('GET', '{0}/searches/{1}'.format(
        client.case_path(case_id), search_id),
        query={'$expand': 'lastEstimateStatisticsOperation'})


def delete_search(config, params, connector_info=None, **_):
    """Delete a search from a case."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    search_id = segment(params.get('search_id'), 'Search ID')
    return client.execute('DELETE', '{0}/searches/{1}'.format(
        client.case_path(case_id), search_id))


# --- estimates and case operations ------------------------------------------------

def run_estimate_statistics(config, params, connector_info=None, **_):
    """Run estimate statistics on a search and return the created operation."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    search_id = segment(params.get('search_id'), 'Search ID')
    raw = optional_text(params.get('statistics_options'),
                        'Statistics Options') or DEFAULT_STATISTICS_OPTIONS
    options = []
    for part in raw.replace(',', ', ').split(','):
        option = part.strip()
        if not option:
            continue
        if option not in STATISTICS_OPTIONS:
            raise ConnectorError('Statistics Options must be a comma-separated '
                                 'list drawn from: {0} (got {1!r})'.format(
                                     ', '.join(STATISTICS_OPTIONS), option))
        options.append(option)
    return client.call_action(
        'POST', '{0}/searches/{1}/estimateStatistics'.format(
            client.case_path(case_id), search_id),
        json_body={'statisticsOptions': ', '.join(options)})


def get_search_statistics(config, params, connector_info=None, **_):
    """Read the last estimate statistics of a search (counts and sizes)."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    search_id = segment(params.get('search_id'), 'Search ID')
    search = client.execute('GET', '{0}/searches/{1}'.format(
        client.case_path(case_id), search_id),
        query={'$expand': 'lastEstimateStatisticsOperation'})
    operation = (search or {}).get('lastEstimateStatisticsOperation')
    statistics = {}
    if isinstance(operation, dict):
        for field in ('indexedItemCount', 'indexedItemsSize',
                      'unindexedItemCount', 'unindexedItemsSize',
                      'mailboxCount', 'siteCount'):
            if field in operation:
                statistics[field] = operation[field]
    return {'case_id': case_id, 'search_id': search_id,
            'estimated': bool(operation),
            'operation': operation,
            'lastEstimateStatistics': statistics or None}


TERMINAL_OPERATION_STATUSES = ('succeeded', 'failed')


def _wait_budget(params, timeout_default, timeout_label):
    timeout_seconds = int_param(params.get('timeout_seconds'), timeout_default,
                                timeout_label)
    poll_seconds = int_param(params.get('poll_seconds'), 10, 'Poll Seconds')
    if timeout_seconds < 1:
        raise ConnectorError('{0} must be at least 1'.format(timeout_label))
    if poll_seconds < 1:
        raise ConnectorError('Poll Seconds must be at least 1')
    return timeout_seconds, poll_seconds


def _operation_terminal_error(operation_id, operation) -> ConnectorError:
    return ConnectorError(
        'Case operation {0} ({1}) finished with status failed: an eDiscovery '
        'action did not complete. Inspect the operation through List Case '
        'Operations and re-run the action. Last reported progress: '
        '{2}%'.format(operation_id, (operation or {}).get('action') or 'unknown',
                      (operation or {}).get('percentProgress')))


def wait_for_operation(config, params, connector_info=None, **_):
    """Poll one case operation until it succeeds or fails.

    Long-running eDiscovery actions (purge, export, estimate, add to review
    set) answer 202 with an operation resource whose status moves from
    running to succeeded or failed. This polls GET
    cases/{id}/operations/{id} every Poll Seconds until a terminal status,
    the Timeout Seconds budget runs out, or the operation fails.
    """
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    operation_id = segment(params.get('operation_id'), 'Operation ID')
    timeout_seconds, poll_seconds = _wait_budget(params, 240, 'Timeout Seconds')
    path = '{0}/operations/{1}'.format(client.case_path(case_id), operation_id)
    started = time.monotonic()
    polls = 0
    while True:
        operation = client.execute('GET', path)
        polls += 1
        status = (operation or {}).get('status')
        if status in TERMINAL_OPERATION_STATUSES:
            if status == 'failed':
                raise _operation_terminal_error(operation_id, operation)
            return {'case_id': case_id, 'operation_id': operation_id,
                    'elapsed_seconds': round(time.monotonic() - started, 1),
                    'polls': polls, 'operation': operation}
        if time.monotonic() - started >= timeout_seconds:
            raise ConnectorError(
                'Case operation {0} did not finish within {1}s (last status: '
                '{2}, percentProgress {3}); keep polling through List Case '
                'Operations and re-run wait_for_operation'.format(
                    operation_id, timeout_seconds, status,
                    (operation or {}).get('percentProgress')))
        time.sleep(poll_seconds)


def wait_for_search_statistics(config, params, connector_info=None, **_):
    """Estimate a search when needed, then wait for the statistics.

    When the search has no lastEstimateStatisticsOperation yet, one
    estimateStatistics action is started (the connector's default statistics
    options). The search is then polled - through the
    lastEstimateStatisticsOperation expansion - until the estimate operation
    reaches succeeded or failed, or the Timeout Seconds budget runs out.
    Returns the indexed and unindexed item counts and sizes plus the mailbox
    and site counts the estimate reported.
    """
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    search_id = segment(params.get('search_id'), 'Search ID')
    timeout_seconds, poll_seconds = _wait_budget(params, 300, 'Timeout Seconds')
    search_path = '{0}/searches/{1}'.format(client.case_path(case_id), search_id)

    def read_search():
        return client.execute('GET', search_path,
                              query={'$expand': 'lastEstimateStatisticsOperation'})

    started = time.monotonic()
    kicked = False
    operation = (read_search() or {}).get('lastEstimateStatisticsOperation')
    if operation is not None and not isinstance(operation, dict):
        raise ConnectorError('Search {0} returned a non-object '
                             'lastEstimateStatisticsOperation'.format(search_id))
    if operation is None:
        client.call_action(
            'POST', '{0}/searches/{1}/estimateStatistics'.format(
                client.case_path(case_id), search_id),
            json_body={'statisticsOptions': DEFAULT_STATISTICS_OPTIONS})
        kicked = True
        operation = None
    while not (isinstance(operation, dict)
               and operation.get('status') in TERMINAL_OPERATION_STATUSES):
        if time.monotonic() - started >= timeout_seconds:
            raise ConnectorError(
                'Search {0} statistics did not finish within {1}s (last '
                'status: {2}); the estimate may still be running - keep '
                'polling through Get Search Statistics'.format(
                    search_id, timeout_seconds,
                    operation.get('status') if isinstance(operation, dict)
                    else 'no estimateStatistics operation yet'))
        time.sleep(poll_seconds)
        operation = (read_search() or {}).get('lastEstimateStatisticsOperation')
    if isinstance(operation, dict) and operation.get('status') == 'failed':
        raise _operation_terminal_error(str(operation.get('id') or search_id),
                                        operation)
    statistics = {}
    for field in ('indexedItemCount', 'indexedItemsSize',
                  'unindexedItemCount', 'unindexedItemsSize',
                  'mailboxCount', 'siteCount'):
        if field in operation:
            statistics[field] = operation[field]
    return {'case_id': case_id, 'search_id': search_id, 'estimated': True,
            'kicked': kicked,
            'elapsed_seconds': round(time.monotonic() - started, 1),
            'operation': operation,
            'lastEstimateStatistics': statistics or None}


def list_case_operations(config, params, connector_info=None, **_):
    """List the long-running operations of a case.

    Graph v1.0 case operations do not expose their search relationship (the
    $expand=search navigation is rejected by the service), so a Search ID
    filter cannot be applied server-side and is refused rather than silently
    ignored.
    """
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    search_id = optional_text(params.get('search_id'), 'Search ID')
    if search_id:
        raise ConnectorError('Search ID filtering is not available: Graph v1.0 '
                             'case operations do not expose their search, so '
                             'list the case operations without a Search ID')
    return client.list_all('{0}/operations'.format(client.case_path(case_id)))


# --- review sets --------------------------------------------------------------------

def create_review_set(config, params, connector_info=None, **_):
    """Create a review set in a case."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    display_name = optional_text(params.get('display_name'), 'Display Name')
    if not display_name:
        raise ConnectorError('Display Name is required')
    return client.execute('POST', '{0}/reviewSets'.format(
        client.case_path(case_id)), json_body={'displayName': display_name})


def list_review_sets(config, params, connector_info=None, **_):
    """List the review sets of a case, paged by nextLink."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    return client.list_all('{0}/reviewSets'.format(client.case_path(case_id)))


def add_to_review_set(config, params, connector_info=None, **_):
    """Add the results of a search to a review set; returns the operation."""
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    search_id = segment(params.get('search_id'), 'Search ID')
    review_set_id = segment(params.get('review_set_id'), 'Review Set ID')
    return client.call_action(
        'POST', '{0}/reviewSets/{1}/addToReviewSet'.format(
            client.case_path(case_id), review_set_id),
        json_body={'search': {'id': search_id}})


# --- export and purge -------------------------------------------------------------

def export_result(config, params, connector_info=None, **_):
    """Export the results of an estimated search; returns the export operation.

    The operation carries exportFileMetadata (downloadUrl, fileName, size for
    every export file) once the export has completed.
    """
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    search_id = segment(params.get('search_id'), 'Search ID')
    display_name = optional_text(params.get('display_name'), 'Display Name')
    if not display_name:
        raise ConnectorError('Display Name is required')
    body = {
        'displayName': display_name,
        'exportFormat': enum_value(params.get('export_format'), EXPORT_FORMATS,
                                   'Export Format', default='pst'),
        'cloudAttachmentVersion': enum_value(
            params.get('cloud_attachment_version'), EXPORT_VERSIONS,
            'Cloud Attachment Version', default='latest'),
        'documentVersion': enum_value(params.get('document_version'),
                                      EXPORT_VERSIONS, 'Document Version',
                                      default='latest'),
        'exportLocation': enum_value(params.get('export_location'),
                                     EXPORT_LOCATIONS, 'Export Location',
                                     default='responsiveLocations'),
        # required by the exportResult action; the connector always exports
        # the search hits with no additional options
        'exportCriteria': 'searchHits',
        'additionalOptions': 'none',
    }
    description = optional_text(params.get('description'), 'Description')
    if description:
        body['description'] = description
    return client.call_action(
        'POST', '{0}/searches/{1}/exportResult'.format(
            client.case_path(case_id), search_id), json_body=body)


def purge_data(config, params, connector_info=None, **_):
    """Purge mailbox items or Teams messages matched by a search.

    This is a destructive action: permanentlyDelete removes the items beyond
    recovery, recoverable moves them to the recoverable items folder. Teams
    messages are permanently deleted for both purge types (per Microsoft
    documentation), and at most 100 items per location are purged.
    """
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    search_id = segment(params.get('search_id'), 'Search ID')
    body = {
        'purgeType': enum_value(params.get('purge_type'), PURGE_TYPES,
                                'Purge Type'),
        'purgeAreas': enum_value(params.get('purge_areas'), PURGE_AREAS,
                                 'Purge Areas'),
    }
    return client.call_action(
        'POST', '{0}/searches/{1}/purgeData'.format(
            client.case_path(case_id), search_id), json_body=body)


RESIDUAL_MESSAGE_LIMIT = 50


def residual_copies(config, params, connector_info=None, **_):
    """Count the mail copies a search still matches outside Recoverable Items.

    Run after a purge. The search's content query is run against each
    custodian's mailbox through the Graph messages search, which covers the
    mail folders a user can see (Inbox and the others) and not the recoverable
    items folders, so a copy the purge moved is not counted and a copy the purge
    left in place is. Graph's $search needs ConsistencyLevel: eventual. A copy
    that is not indexed yet is not found, so a zero count is not proof of
    removal on its own. Per custodian: the count of matching messages (up to 50
    per mailbox) and the total.
    """
    client = _client(config, connector_info)
    case_id = segment(params.get('case_id'), 'Case ID')
    search_id = segment(params.get('search_id'), 'Search ID')
    search = client.execute('GET', '{0}/searches/{1}'.format(
        client.case_path(case_id), search_id))
    content_query = optional_text((search or {}).get('contentQuery'),
                                  'Content Query')
    if not content_query:
        raise ConnectorError('Search {0} has no content query to check '
                             'residual copies with'.format(search_id))
    search_text = '"{0}"'.format(content_query.replace('"', '\\"'))
    custodians = client.list_all('{0}/custodians'.format(client.case_path(case_id)))
    results = []
    for custodian in custodians['items']:
        email = optional_text(custodian.get('email'), 'Custodian email')
        if not email:
            continue
        segment(email, 'Custodian email')
        page = client.execute(
            'GET', '/{0}/users/{1}/messages'.format(API_VERSION, email),
            query={'$search': search_text, '$select': 'id,parentFolderId',
                   '$top': RESIDUAL_MESSAGE_LIMIT},
            headers={'ConsistencyLevel': 'eventual'})
        matches = (page or {}).get('value') or []
        results.append({'custodian_id': custodian.get('id'), 'email': email,
                        'residual_copies': len(matches)})
    return {'case_id': case_id, 'search_id': search_id,
            'content_query': content_query, 'custodians': results,
            'residual_total': sum(r['residual_copies'] for r in results)}


# --- generic Graph pass-through -------------------------------------------------

def execute_api_request(config, params, connector_info=None, **_):
    """Call one eDiscovery Graph endpoint and return its status and body.

    Every check runs before the request is sent: the method must be GET, POST,
    PATCH or DELETE; the path must lie under /v1.0/security/cases (relative,
    or an absolute URL on the configured Graph host only); Query must be a
    JSON object of scalars; Body is only sent with POST or PATCH. HTTP error
    answers are returned with ok=false rather than raised, so a playbook can
    branch on the status code; transport failures still raise.
    """
    client = _client(config, connector_info)
    method = str(params.get('method') or 'GET').strip().upper()
    if method not in API_REQUEST_METHODS:
        raise ConnectorError('Method must be one of: {0} (got {1!r})'.format(
            ', '.join(API_REQUEST_METHODS), method))
    path, url_query = api_request_target(params.get('path'), client.graph_host)
    query = dict(url_query)
    query.update(api_request_query(params.get('query')))
    body = api_request_body(params.get('body'), method)
    response = client.request(method, path, query=query or None,
                              json_body=body)
    try:
        payload = response.json() if response.content else None
    except ValueError:
        payload = response.text[:10000]
    location = response.headers.get('Location')
    return {'method': method, 'path': path,
            'status_code': response.status_code,
            'ok': 200 <= response.status_code < 300,
            'location': location, 'body': payload}


operations = {
    'health_check': health_check,
    'list_cases': list_cases,
    'create_case': create_case,
    'get_case': get_case,
    'close_case': close_case,
    'reopen_case': reopen_case,
    'delete_case': delete_case,
    'create_custodian': create_custodian,
    'create_custodians': create_custodians,
    'list_custodians': list_custodians,
    'get_custodian': get_custodian,
    'release_custodian': release_custodian,
    'activate_custodian': activate_custodian,
    'apply_hold': apply_hold,
    'remove_hold': remove_hold,
    'create_custodian_user_source': create_custodian_user_source,
    'create_custodian_site_source': create_custodian_site_source,
    'list_custodian_user_sources': list_custodian_user_sources,
    'list_custodian_site_sources': list_custodian_site_sources,
    'create_noncustodial_data_source': create_noncustodial_data_source,
    'list_noncustodial_data_sources': list_noncustodial_data_sources,
    'create_search': create_search,
    'update_search': update_search,
    'list_searches': list_searches,
    'get_search': get_search,
    'delete_search': delete_search,
    'run_estimate_statistics': run_estimate_statistics,
    'get_search_statistics': get_search_statistics,
    'wait_for_search_statistics': wait_for_search_statistics,
    'residual_copies': residual_copies,
    'wait_for_operation': wait_for_operation,
    'list_case_operations': list_case_operations,
    'create_review_set': create_review_set,
    'list_review_sets': list_review_sets,
    'add_to_review_set': add_to_review_set,
    'export_result': export_result,
    'purge_data': purge_data,
    'execute_api_request': execute_api_request,
}
