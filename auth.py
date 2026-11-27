"""Microsoft Entra ID authentication for the Microsoft Purview eDiscovery connector.

Application-only authentication (client credentials) through MSAL:

- ConfidentialClientApplication.acquire_token_for_client with the scope
  https://<graph host>/.default, for an app registration granted
  eDiscovery.Read.All / eDiscovery.ReadWrite.All with admin consent.

The MSAL token cache is serialized into the connector configuration between
playbook runs (the pattern the official Fortinet Microsoft connectors use via
connectors.core.utils.update_connnector_config). Note the triple n in that
function name: it is Fortinet's published API.
"""

from __future__ import annotations

import msal
from connectors.core.connector import ConnectorError, get_logger

try:
    from connectors.core.utils import update_connnector_config
except ImportError:  # offline test stubs provide their own
    def update_connnector_config(*args, **kwargs):
        raise ConnectorError('update_connnector_config is unavailable outside FortiSOAR')

logger = get_logger('microsoft-purview-ediscovery-v2')

DEFAULT_AUTHORITY_HOST = 'https://login.microsoftonline.com'
DEFAULT_GRAPH_HOST = 'graph.microsoft.com'
CACHE_KEY = 'msal_token_cache'

# National clouds serve Graph from their own host and take tokens from their
# own Entra ID endpoint. Everything else uses the global authority.
AUTHORITY_BY_GRAPH_HOST = {
    'graph.microsoft.us': 'login.microsoftonline.us',
    'graph.microsoft.de': 'login.microsoftonline.de',
    'microsoftgraph.chinacloudapi.cn': 'login.chinacloudapi.cn',
}


def persist(config: dict, connector_info: dict, updates: dict) -> None:
    """Store auth state in the connector configuration, in place and on the box."""
    config.update(updates)
    if not connector_info:
        return
    name = connector_info.get('connector_name')
    version = connector_info.get('connector_version')
    config_id = connector_info.get('config_id') or config.get('config_id')
    if not (name and version and config_id):
        logger.debug('connector_info incomplete; auth state kept in memory only')
        return
    try:
        update_connnector_config(name, version, config, config_id)
    except Exception as error:  # never fail an operation because of a save
        logger.error('Could not persist connector configuration: {0}'.format(error))


def _bool_param(value):
    if isinstance(value, bool):
        return value
    return str(value or '').strip().lower() in ('true', '1', 'yes')


def normalize_host(host: str, default: str, label: str) -> str:
    """A bare hostname (optionally host:port), or an error.

    A scheme with no path is tolerated and reduced to its netloc, so the
    default value https://graph.microsoft.com works as well as
    graph.microsoft.com.
    """
    from urllib.parse import urlparse
    host = (str(host or '') or default).strip().rstrip('/')
    if '://' in host:
        parsed = urlparse(host)
        if parsed.scheme != 'https' or not parsed.netloc or parsed.path:
            raise ConnectorError('{0} must be an https host, for example {1}'.format(
                label, 'https://{0}'.format(default)))
        host = parsed.netloc
    if not host or '@' in host or '/' in host or '\\' in host or ' ' in host:
        raise ConnectorError('{0} must be a bare https hostname, for example {1}'.format(
            label, 'https://{0}'.format(default)))
    return host


def authority_for_graph_host(graph_host: str) -> str:
    """The Entra ID authority host that issues tokens for a Graph endpoint."""
    mapped = AUTHORITY_BY_GRAPH_HOST.get(graph_host.lower())
    if mapped:
        return 'https://{0}'.format(mapped)
    return DEFAULT_AUTHORITY_HOST


def normalize_authority(authority_host: str) -> str:
    """An https authority URL (scheme included), or an error."""
    from urllib.parse import urlparse
    host = (str(authority_host or '') or DEFAULT_AUTHORITY_HOST).strip().rstrip('/')
    if not host.startswith('https://'):
        host = 'https://' + host
    parsed = urlparse(host)
    if parsed.scheme != 'https' or not parsed.netloc or parsed.path:
        raise ConnectorError('Authority Host must be an https host such as '
                             'https://login.microsoftonline.com')
    return host


class GraphAuth:
    """Client-credentials token acquisition for one connector configuration."""

    def __init__(self, config: dict):
        self.config = config
        self.tenant_id = (config.get('tenant_id') or '').strip()
        self.client_id = (config.get('client_id') or '').strip()
        self.client_secret = config.get('client_secret') or ''
        if isinstance(self.client_secret, dict):  # File-type field placeholder
            self.client_secret = ''
        self.graph_host = normalize_host(config.get('graph_host'), DEFAULT_GRAPH_HOST,
                                         'Graph Host')
        configured_authority = str(config.get('authority_host') or '').strip()
        if configured_authority:
            self.authority_host = normalize_authority(configured_authority)
        else:
            # an empty Authority Host derives from the Graph endpoint, so
            # national clouds reach their own Entra ID issuer
            self.authority_host = authority_for_graph_host(self.graph_host)
        if not self.tenant_id:
            raise ConnectorError('Tenant ID is required')
        if not self.client_id:
            raise ConnectorError('Client ID is required')
        if not self.client_secret:
            raise ConnectorError('Client Secret is required for application '
                                 'authentication')
        self.authority = '{0}/{1}'.format(self.authority_host, self.tenant_id)
        self.scope = 'https://{0}/.default'.format(self.graph_host)
        self.verify_ssl = _bool_param(config.get('verify_ssl'))
        try:
            self.timeout = int(config.get('timeout') or 60)
        except (TypeError, ValueError):
            raise ConnectorError('Timeout must be a whole number of seconds')

    def acquire_token(self, connector_info: dict = None) -> dict:
        """An access token, reusing the cache persisted in the configuration."""
        cache = self._load_cache()
        app = msal.ConfidentialClientApplication(
            self.client_id, client_credential=self.client_secret,
            authority=self.authority, token_cache=cache,
            verify=self.verify_ssl, timeout=self.timeout,
            instance_discovery=False)
        result = app.acquire_token_for_client(scopes=[self.scope])
        if not result.get('access_token'):
            description = result.get('error_description') or repr(result)[:300]
            raise ConnectorError('Authentication failed ({0}): {1}'.format(
                result.get('error'), description))
        self._save_cache(app, connector_info)
        return result

    # --- cache plumbing -------------------------------------------------------

    def _load_cache(self):
        cache = msal.SerializableTokenCache()
        saved = self.config.get(CACHE_KEY)
        if saved:
            try:
                cache.deserialize(saved)
            except Exception as error:
                logger.error('Stored token cache was unreadable and is discarded: '
                             '{0}'.format(error))
        return cache

    def _save_cache(self, app, connector_info: dict) -> None:
        cache = app.token_cache
        if not hasattr(cache, 'serialize'):
            return
        serialized = cache.serialize()
        if serialized and serialized != self.config.get(CACHE_KEY):
            persist(self.config, connector_info, {CACHE_KEY: serialized})
