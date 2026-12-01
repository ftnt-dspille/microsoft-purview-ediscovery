# Microsoft Purview eDiscovery - FortiSOAR connector

A FortiSOAR connector for Microsoft Purview eDiscovery (Premium) through the
Microsoft Graph v1.0 security namespace
(`/v1.0/security/cases/ediscoveryCases`): the full case workflow - cases,
custodians and their data sources, holds, KQL searches, estimate statistics,
review sets, exports and purge - driven from playbooks, with application-only
(client credentials) authentication through MSAL.

## What the connector does

- **Cases**: list (status filter, `@odata.nextLink` paging), create, get,
  close, reopen and delete eDiscovery cases.
- **Custodians**: add a custodian by email (optionally starting the hold right
  away), add a whole comma-separated batch in one call (existing custodians
  are matched by address and reported as already present, one failing address
  never aborts the batch), list and get custodians, release and re-activate
  them, and apply or remove hold for a comma-separated list of custodian ids
  (one applyHold / removeHold call per id, with per-id results).
- **Custodian data sources**: add the custodian's mailbox and OneDrive
  (userSource) or a SharePoint site (siteSource), and list what is already
  attached.
- **Non-custodial data sources**: add a mailbox or SharePoint site without a
  custodian (exactly one of Email or Site Web URL), optionally held on add,
  and list what the case already has.
- **Searches**: create a search with a KQL content query, workload scopes
  (`allTenantMailboxes`, `allTenantSites`, `allCaseCustodians`,
  `allCaseNoncustodialDataSources`), custodian sources bound through
  `custodianSources@odata.bind` and additional user or site sources; update,
  list, get (expanding `lastEstimateStatisticsOperation`) and delete searches.
- **Estimates and operations**: run estimate statistics (returns the created
  estimate operation), read the last estimate statistics of a search (indexed
  and unindexed item counts and sizes, mailbox and site counts), wait for a
  search's statistics (kicking the estimate when the search has none and
  polling until it finishes), wait for any long-running case operation to
  reach succeeded or failed, and list a case's long-running operations
  filtered by search.
- **Review sets**: create and list review sets, and start adding a search's
  results to one.
- **Export**: start an export of an estimated search (pst or msg, cloud
  attachment and document versions, responsive or nonresponsive locations);
  once the export completes, the operation carries `exportFileMetadata` with
  a `downloadUrl`, `fileName` and `size` for every export file.
- **Purge**: purge the mailbox items or Teams messages matched by a search
  (`permanentlyDelete` or `recoverable`, `mailboxes` or `teamsMessages`).
  Destructive: per Microsoft documentation Teams messages are permanently
  deleted for both purge types and at most 100 items per location are purged.
- **Generic Graph call**: Execute API Request calls any endpoint under
  `/v1.0/security/cases` (GET, POST, PATCH or DELETE) for the eDiscovery
  resources without a dedicated operation. The path is relative to that
  namespace, or an absolute URL on the configured Graph Host only; the query
  and body are JSON. It returns the status code, `ok`, the Location header and
  the body, and HTTP error answers come back with `ok: false` instead of
  failing the step.

Long-running actions (estimate, add to review set, export, purge) answer
`202 Accepted` with a `Location` header; the connector follows it - only when
it points at the configured Graph host - and returns the created operation
resource (id, action, status, percentProgress). Poll progress through List
Case Operations or Get Search Statistics, or let Wait For Operation /
Wait For Search Statistics poll until a terminal status.

## Authentication (application only, MSAL)

The connector uses the client credentials flow:
`ConfidentialClientApplication.acquire_token_for_client` with the scope
`https://<graph host>/.default`. The MSAL token cache is serialized into the
connector configuration between playbook runs - the same pattern the official
Fortinet Microsoft connectors use - so repeated operations reuse a valid
token instead of requesting a new one.

Setup:

1. Entra ID > App registrations > New registration (single tenant).
2. API permissions > Microsoft Graph > Application permissions > add
   **eDiscovery.Read.All** (read operations) and/or
   **eDiscovery.ReadWrite.All** (write operations, including purge) >
   Grant admin consent.
3. Certificates & secrets > New client secret.
4. Configure this connector with tenant ID, client ID and client secret,
   then run Health Check.

Per Microsoft documentation, the eDiscovery APIs with application permissions
require an organization licensed for the relevant Microsoft Purview
subscription (E5-class plans; tenants on standard licenses such as E3 need
Purview pay-as-you-go billing). Write operations additionally depend on the
app being used in a tenant where eDiscovery (Premium) is provisioned.

National clouds: set Graph Host (for example `https://graph.microsoft.us`) and,
when the default mapping does not fit, Authority Host (for example
`https://login.microsoftonline.us`). With an empty Authority Host the
connector derives it from the Graph host (global, US government, Germany and
China clouds are mapped).

## Configuration

| Field | Type | Notes |
|---|---|---|
| Tenant ID | text | Entra ID tenant (directory) ID or domain |
| Client ID | text | Application (client) ID |
| Client Secret | password | Client secret of the app registration |
| Graph Host | text | Default `https://graph.microsoft.com`; national clouds use their own |
| Authority Host | text | Default `https://login.microsoftonline.com`; empty derives it from the Graph host |
| Verify SSL | checkbox | Default on |
| Request Timeout (seconds) | text | Default 60, applied to token and Graph calls |

Health Check acquires a token and reads one page of eDiscovery cases.

## Notes for playbooks

- Resource ids are validated before they are placed in a URL path; a case,
  search, custodian or review set id carrying path or query characters is
  refused locally.
- List operations follow `@odata.nextLink` and return `items`, `count`,
  `pages` and, when more data remains past a set `limit`, the `next_link`.
- HTTP errors are reported with clear messages: 401 points at the
  credentials and permissions, 403 at missing admin consent or licensing,
  404 at a wrong resource id, and 429 includes the server's Retry-After
  seconds.
- Create Search expands each Custodian ID to the custodian's existing
  userSources and siteSources; a custodian added without sources yet
  contributes nothing to the bind list.

## Make targets

- `make test`: offline suite with the coverage gate (`COV_MIN`, default 80). No tenant call.
- `make seed INSTANCE=<alias> LIVE_ENV=<envrun file>`: resolves or creates one scratch case, two test custodians
  (alicia and cara, on the domain of `M365_TEST_USER_UPN`), one search and one adopt search, into
  `scratch/seed.json` (gitignored). It is idempotent and refuses protected prefixes (bob is always protected).
- `make live INSTANCE=<alias> LIVE_ENV=<envrun file>`: sends one probe mail per destructive branch to the test
  custodian (`tools/live_probe.py`, waits `PURVIEW_PROBE_WAIT` seconds for the index), then runs `live.yaml`
  through `python -m pyfsr.connector_live`. The harness writes `docs/live-record.json`.
- Gate branches and the create-then-act chain stay in scripts that `live.yaml` lists as not live-testable:
  `tools/purview_branches.py --instance <alias>` (analyst gate answered by label) and
  `tools/purview_sweep.py --instance <alias>` (create, act, delete chains; local record only).

## Tests

```
pytest tests/test_offline.py     # loopback TLS fake Entra ID + fake Graph, no network
```

The suite runs the real MSAL library against a loopback TLS server playing
both the authority (openid configuration and the client-credentials token
endpoint, including an invalid-secret case) and the Graph v1.0 security
namespace (cases with two-page nextLink and a status filter, custodians with
hold actions and sources, non-custodial data sources, searches with expand,
estimate / export / purge / add-to-review-set 202s with Location headers,
case operations with a search expand, PATCH and DELETE). It covers token
caching through the connector configuration, every operation group, the
401 / 403 / 404 / 429 error messages, purge input validation, the foreign
Location guard and the id-segment validation.

## Packaging

`scripts/package.sh` builds `dist/microsoft-purview-ediscovery-v2-<version>.tgz`
(single top-level `microsoft-purview-ediscovery-v2/` directory). Prefers
git-tracked files, falls back to the working tree excluding tests / scripts /
dist / caches.

## Setting up a test environment

1. Tenant and licences. App-only use of eDiscovery (Premium) needs an E5-class licence, or Purview pay-as-you-go
   billing. The lab used a Microsoft 365 E5 trial and assigned the E5 licence to each test user. Licence
   propagation into the eDiscovery service took several hours; until then every call returned 401 with an
   empty `UnknownError`, even with the right permissions.
2. Test data. Create two or three test mailboxes with mail. `tools/seed_mailboxes.py` in microsoft-graph-mail
   sends a themed campaign with a run tag, so your searches have known hits.
3. Entra ID > App registrations > New registration (single tenant). Certificates & secrets > New client
   secret. API permissions > Microsoft Graph > Application permissions: `eDiscovery.ReadWrite.All` for writes
   (cases, custodians, searches, review sets, exports and purge) and `eDiscovery.Read.All` for reads. Grant
   admin consent.
4. Give the app eDiscovery rights in Exchange Online PowerShell (run it in Cloud Shell or any admin shell with
   the ExchangeOnlineManagement module). Create the service principal for the app, add it to the eDiscovery
   Manager role group, and add a human administrator as a case admin so that you can see cases the app creates:
   `New-ServicePrincipal -AppId <client-id> -ObjectId <service-principal-object-id>`,
   `Add-RoleGroupMember "eDiscovery Manager" -Member <service-principal-object-id>`, and
   `Add-eDiscoveryCaseAdmin -User <admin-upn>`. Without the role group, cases are created but invisible to people.
5. Configure the connector with Tenant ID, Client ID, Client Secret and Verify SSL on, then run Health Check.
   Use Graph Host and Authority Host only for a national cloud.
6. Seed a case. Create a case, add the mailboxes as custodians (with hold, if you want the hold path), run a KQL
   search such as `"Project Falcon" OR "FY27 headcount"`, and run the estimate. Expect hits in each custodian's
   mailbox, matching the seeded campaign.
7. Offline tests: `python3 -m venv .venv`, `uv pip install --python .venv/bin/python -r requirements-dev.txt`, then
   `.venv/bin/python -m pytest -q tests`. The suite runs the MSAL flow against a loopback fake; one test skips
   in an offline run.
8. Live runs: see "Make targets" above. The operations' captured fixtures are in `fixtures/`.
9. Known limits. Purge is destructive: Graph allows 100 items per location, and Teams messages are permanently
   deleted for both purge types. In the lab, purge operations reported success, but the per-item outcome was not
   visible in the Purview portal or the audit log, and a soft purge left a residual copy. The branch that handles
   residual copies has no live run. Graph `$search` does not reach recoverable-items folders, so check those
   with folder listings after a purge, not with search counts.

If the framework pin in `requirements-dev.txt` cannot be fetched from git (the pinned `fsrpb` line failed in our check), install the other requirements, then the framework package from a local checkout: `uv pip install --python .venv/bin/python <framework-checkout>/packaging/fsr_playbooks`.
