"""Microsoft Graph client for the Microsoft Purview eDiscovery connector.

Every call carries a Bearer token acquired through auth.GraphAuth and targets
the v1.0 security namespace under the configured Graph host:

    https://{graph_host}/v1.0/security/cases/ediscoveryCases/...

Collection responses follow @odata.nextLink up to the requested limit.
202 Accepted action responses carry a Location header that points at the
created long-running operation; the Location is only followed when it points
at the same Graph host.
"""

from __future__ import annotations

import json
from urllib.parse import parse_qsl, unquote, urlparse

import requests
from connectors.core.connector import ConnectorError, get_logger

from .auth import GraphAuth

logger = get_logger('microsoft-purview-ediscovery-v2')

API_VERSION = 'v1.0'
CASES_PATH = '/{0}/security/cases/ediscoveryCases'.format(API_VERSION)
MAX_PAGES = 100
DEFAULT_LIMIT = 100
MAX_LIMIT = 1000

USER_SOURCE_TYPE = 'microsoft.graph.security.userSource'
SITE_SOURCE_TYPE = 'microsoft.graph.security.siteSource'

CASE_STATUSES = ('active', 'pendingDelete', 'closing', 'closed')
DATA_SOURCE_SCOPES = ('none', 'allTenantMailboxes', 'allTenantSites',
                      'allCaseCustodians', 'allCaseNoncustodialDataSources')
STATISTICS_OPTIONS = ('includeRefiners', 'includeQueryStats', 'includeUnindexedStats',
                      'advancedIndexing', 'locationsWithoutHits')
EXPORT_FORMATS = ('pst', 'msg')
EXPORT_VERSIONS = ('latest', 'recent10', 'recent100', 'all')
EXPORT_LOCATIONS = ('responsiveLocations', 'nonresponsiveLocations')
PURGE_TYPES = ('permanentlyDelete', 'recoverable')
PURGE_AREAS = ('mailboxes', 'teamsMessages')


def csv_values(value, label: str) -> list:
    """A list of trimmed non-empty entries from a comma-separated string."""
    if value in (None, '', 'null'):
        return []
    if not isinstance(value, str):
        raise ConnectorError('{0} must be a comma-separated string'.format(label))
    values = [part.strip() for part in value.split(',')]
    values = [part for part in values if part]
    if not values:
        raise ConnectorError('{0} must contain at least one value'.format(label))
    return values


def enum_value(value, allowed, label: str, default=None) -> str:
    """A validated single-choice string, or an error listing the choices."""
    if value in (None, '', 'null'):
        if default is None:
            raise ConnectorError('{0} is required; allowed values: {1}'.format(
                label, ', '.join(allowed)))
        return default
    value = str(value).strip()
    if value not in allowed:
        raise ConnectorError('{0} must be one of: {1} (got {2!r})'.format(
            label, ', '.join(allowed), value))
    return value


def bool_param(value, default=False) -> bool:
    if value in (None, '', 'null'):
        return default
    if isinstance(value, bool):
        return value
    return str(value).strip().lower() in ('true', '1', 'yes')


def int_param(value, default, label: str = 'Limit') -> int:
    if value in (None, '', 'null'):
        return default
    try:
        return int(value)
    except (TypeError, ValueError):
        raise ConnectorError('{0} must be a whole number, got {1!r}'.format(label, value))


def segment(value, label: str) -> str:
    """A resource id that is safe to place in a URL path segment."""
    value = str(value or '').strip()
    if not value:
        raise ConnectorError('{0} is required'.format(label))
    bad = ('/', '\\', '?', '#', ' ', '%2f', '%2F')
    if any(mark in value for mark in bad) or '..' in value:
        raise ConnectorError('{0} must be a resource id without path or query '
                             'characters'.format(label))
    return value


def optional_text(value, label: str) -> str:
    """A trimmed string parameter that may be empty."""
    if value in (None, 'null'):
        return ''
    if not isinstance(value, str):
        raise ConnectorError('{0} must be text'.format(label))
    return value.strip()


def web_url(value, label: str) -> str:
    """An https site URL such as https://example.sharepoint.com/sites/legal."""
    url = optional_text(value, label)
    parsed = urlparse(url if '://' in url else 'https://{0}'.format(url))
    if parsed.scheme != 'https' or not parsed.netloc or not parsed.path \
            or parsed.path == '/':
        raise ConnectorError('{0} must be an https site URL such as '
                             'https://example.sharepoint.com/sites/legal'.format(label))
    return '{0}://{1}{2}'.format(parsed.scheme, parsed.netloc, parsed.path)


def check_location_url(location: str, graph_host: str) -> str:
    """The path and query of a Location or nextLink URL, only when it points
    at the configured Graph host."""
    location = str(location or '').strip()
    if not location:
        raise ConnectorError('Empty nextLink or Location URL')
    parsed = urlparse(location)
    if parsed.netloc.lower() != graph_host.lower():
        raise ConnectorError('URL points at {0!r}, not the configured Graph '
                             'host; refusing to follow it'.format(parsed.netloc))
    if parsed.scheme and parsed.scheme != 'https':
        raise ConnectorError('The URL must be an https URL')
    return parsed.path + ('?' + parsed.query if parsed.query else '')


API_REQUEST_METHODS = ('GET', 'POST', 'PATCH', 'DELETE')
API_REQUEST_NAMESPACE = '/v1.0/security/cases'
_UNSAFE_PATH_CHARS = ('\\', '?', '#', ' ')


def api_request_target(value, graph_host: str):
    """The Graph path and any query carried by an Execute API Request path.

    The path is either relative to the eDiscovery namespace
    (/v1.0/security/cases), for example ediscoveryCases/<id>/searches, or an
    absolute https URL on the configured Graph host whose path lies under the
    same namespace. Anything else - another host, another namespace, dot
    segments, a query or fragment in a relative path - is refused before any
    request is sent.
    """
    raw = str(value or '').strip()
    if not raw:
        raise ConnectorError('Path is required, for example ediscoveryCases/<case-id>')
    query = {}
    if '://' in raw:
        parsed = urlparse(raw)
        if parsed.scheme != 'https':
            raise ConnectorError('An absolute Path must be an https URL')
        if parsed.netloc.lower() != graph_host.lower():
            raise ConnectorError('Path URL points at {0!r}, not the configured Graph '
                                 'host; refusing to call it'.format(parsed.netloc))
        if parsed.fragment:
            raise ConnectorError('Path must not carry a fragment')
        path = parsed.path
        if parsed.query:
            query = dict(parse_qsl(parsed.query, keep_blank_values=True))
        if not (path == API_REQUEST_NAMESPACE or path.startswith(API_REQUEST_NAMESPACE + '/')):
            raise ConnectorError('Path must lie under {0} on the Graph host'.format(
                API_REQUEST_NAMESPACE))
    else:
        if any(mark in raw for mark in _UNSAFE_PATH_CHARS):
            raise ConnectorError('Path must not carry a query, fragment, space or '
                                 'backslash; pass query values in Query')
        suffix = raw.lstrip('/')
        path = '{0}/{1}'.format(API_REQUEST_NAMESPACE, suffix)
    segments = [part for part in unquote(path).split('/')]
    if any(part in ('.', '..') for part in segments) or '//' in path:
        raise ConnectorError('Path must not contain . or .. segments or empty segments')
    if any(ord(ch) < 32 for ch in path):
        raise ConnectorError('Path must not contain control characters')
    return path.rstrip('/') or path, query


def api_request_query(value) -> dict:
    """A JSON object (or dict) of Graph query options, scalar values only."""
    if value in (None, '', 'null'):
        return {}
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            raise ConnectorError('Query must be a JSON object such as '
                                 '{"$top": 5}')
    if not isinstance(value, dict):
        raise ConnectorError('Query must be a JSON object')
    query = {}
    for key, item in value.items():
        if not isinstance(key, str) or not key:
            raise ConnectorError('Query option names must be non-empty text')
        if isinstance(item, bool):
            query[key] = 'true' if item else 'false'
        elif isinstance(item, (int, float, str)):
            query[key] = item
        else:
            raise ConnectorError('Query option {0!r} must be a string, number or '
                                 'boolean'.format(key))
    return query


def api_request_body(value, method: str):
    """The JSON body of an Execute API Request call (POST and PATCH only)."""
    if value in (None, '', 'null'):
        return None
    if method not in ('POST', 'PATCH'):
        raise ConnectorError('Body is only sent with POST or PATCH, not {0}'.format(method))
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            raise ConnectorError('Body must be valid JSON')
    return value


class EdiscoveryClient:
    """Bearer-token client for the Graph v1.0 eDiscovery API."""

    def __init__(self, config: dict, connector_info: dict = None):
        self.auth = GraphAuth(config)
        self.verify_ssl = self.auth.verify_ssl
        self.timeout = self.auth.timeout
        self.connector_info = connector_info
        self.session = requests.Session()

    @property
    def graph_host(self) -> str:
        return self.auth.graph_host

    @property
    def base_path(self) -> str:
        return CASES_PATH

    def case_path(self, case_id: str, *parts: str) -> str:
        path = '{0}/{1}'.format(self.base_path, segment(case_id, 'Case ID'))
        for part in parts:
            path = '{0}/{1}'.format(path, segment(part, 'Resource ID'))
        return path

    def absolute(self, path: str) -> str:
        return 'https://{0}{1}'.format(self.graph_host, path)

    def _bearer(self) -> str:
        token = self.auth.acquire_token(self.connector_info)
        return 'Bearer {0}'.format(token['access_token'])

    def request(self, method: str, path: str, query: dict = None,
                json_body=None, headers: dict = None) -> requests.Response:
        full_url = self.absolute(path)
        headers = dict(headers or {}, **{
            'Authorization': self._bearer(),
            'Accept': 'application/json',
        })
        kwargs = {'params': query, 'headers': headers,
                  'timeout': self.timeout, 'verify': self.verify_ssl}
        if json_body is not None:
            kwargs['json'] = json_body
        try:
            return self.session.request(method.upper(), full_url, **kwargs)
        except requests.RequestException as error:
            raise ConnectorError('{0} {1} failed: {2}'.format(method.upper(),
                                                              full_url, error))

    def _error(self, method: str, path: str, response) -> str:
        try:
            payload = response.json()
        except ValueError:
            return '{0} {1} returned HTTP {2}: {3}'.format(
                method, path, response.status_code, response.text[:200])
        error = payload.get('error') if isinstance(payload, dict) else None
        code = ''
        message = ''
        if isinstance(error, dict):
            code = error.get('code', '')
            message = error.get('message', '')
        elif isinstance(error, str):
            code = error
        detail = '{0} {1} returned HTTP {2} {3}: {4}'.format(
            method, path, response.status_code, code, message) \
            if (code or message) else '{0} {1} returned HTTP {2}: {3}'.format(
                method, path, response.status_code, json.dumps(payload)[:300])
        if response.status_code == 401 and code == 'UnknownError':
            # Graph answers a case id that does not exist (or was deleted) with
            # this 401 rather than a 404, so it is not a credential problem.
            return 'Not found or not accessible (HTTP 401 UnknownError): Graph ' \
                   'returns this for a case id that does not exist in this tenant, ' \
                   'or one that is being deleted. Credentials are fine when other ' \
                   'calls succeed. Detail: {0}'.format(message or 'none')
        if response.status_code == 401:
            return 'Authentication failed (HTTP 401 {0}): the access token was ' \
                   'rejected. Check Tenant ID, Client ID and Client Secret, and ' \
                   'that the app registration has eDiscovery permissions granted. ' \
                   'Detail: {1}'.format(code, message)
        if response.status_code == 403:
            return 'Forbidden (HTTP 403 {0}): the app lacks eDiscovery.Read.All / ' \
                   'eDiscovery.ReadWrite.All with admin consent, or the signed-in ' \
                   'context lacks a Purview eDiscovery role. Detail: {1}'.format(
                       code, message)
        if response.status_code == 404:
            return 'Not found (HTTP 404 {0}): the requested case, search, custodian ' \
                   'or other resource id does not exist in this tenant. ' \
                   'Detail: {1}'.format(code, message)
        if response.status_code == 429:
            retry_after = response.headers.get('Retry-After', '')
            suffix = ' Retry after {0} seconds.'.format(retry_after) \
                if retry_after else ''
            return 'Rate limited (HTTP 429 {0}): Graph is throttling this ' \
                   'application.{1} Detail: {2}'.format(code, suffix, message)
        return detail

    def execute(self, method: str, path: str, query: dict = None,
                json_body=None, headers: dict = None):
        """One Graph call; parsed JSON for 2xx, a result dict for 204."""
        response = self.request(method, path, query=query, json_body=json_body,
                                headers=headers)
        if response.status_code >= 400:
            raise ConnectorError(self._error(method.upper(), path, response))
        if response.status_code == 204 or not response.content:
            return {'status_code': response.status_code, 'status': 'success'}
        try:
            return response.json()
        except ValueError:
            return {'status_code': response.status_code,
                    'response_text': response.text[:10000]}

    def list_all(self, path: str, query: dict = None, limit: int = None) -> dict:
        """A collection merged across @odata.nextLink pages, up to limit."""
        try:
            limit = int(limit) if limit is not None else None
        except (TypeError, ValueError):
            raise ConnectorError('Limit must be a whole number, got {0!r}'.format(limit))
        if limit is not None:
            if limit < 1:
                raise ConnectorError('Limit must be at least 1')
            limit = min(limit, MAX_LIMIT)
            query = dict(query or {})
            query.setdefault('$top', limit)
        items = []
        next_link = None
        path_or_url = path
        pages = 0
        while pages < MAX_PAGES:
            response = self.request('GET', path_or_url, query=query)
            if response.status_code >= 400:
                raise ConnectorError(self._error('GET', path, response))
            try:
                payload = response.json()
            except ValueError:
                raise ConnectorError('GET {0} returned a non-JSON response'.format(path))
            items.extend(payload.get('value') or [])
            pages += 1
            next_link = payload.get('@odata.nextLink')
            if not next_link or (limit is not None and len(items) >= limit):
                break
            path_or_url = check_location_url(next_link, self.graph_host)
            if limit is not None:
                # carry the remaining page size into the next request
                query = {'$top': limit - len(items)}
            else:
                query = None
        if limit is not None:
            items = items[:limit]
            next_link = next_link if len(items) >= limit else None
        return {'items': items, 'count': len(items), 'pages': pages,
                'next_link': next_link}

    def call_action(self, method: str, path: str, json_body=None) -> dict:
        """A long-running action: follow the 202 Location to the operation."""
        response = self.request(method, path, json_body=json_body)
        if response.status_code >= 400:
            raise ConnectorError(self._error(method.upper(), path, response))
        location = response.headers.get('Location')
        if not location:
            return self._accepted(response)
        operation_path = check_location_url(location, self.graph_host)
        result = self.execute('GET', operation_path)
        if isinstance(result, dict):
            result.setdefault('status_code', response.status_code)
        return result

    @staticmethod
    def _accepted(response) -> dict:
        status = 'success' if response.status_code == 204 else 'accepted'
        return {'status_code': response.status_code, 'status': status}
