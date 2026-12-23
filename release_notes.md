# Release notes

## 2.0.3

- Optional base-URL override fields (leave empty for the real service; set to a mock server for demos and tests). With the fields empty nothing changes.

## 2.0.2

- Sample playbook collection "Sample - Microsoft Purview eDiscovery" (playbooks/playbooks.yaml, compiled to playbooks/playbooks.json): nine use-case jobs that chain the connector's 38 operations. Open a case with custodians and a hold; estimate a search and stage it to a review set; export behind an analyst approval; permanent purge behind an approval with a residual check; release a custodian and close the case; reopen, reactivate, update and delete a search; delete a closed case; attach mailbox, OneDrive, SharePoint and non-custodial sources; a read-only inventory. Each refuses missing input, duplicates, unknown cases and declined gates, and reads back what it changed.
- Docs: docs/use-cases.md (operation coverage matrix) and the per-operation permission table in README.md.

## 2.0.1

- New operation Residual Copies: after a purge, counts the mail copies a search's content query still matches in each custodian's mail folders (Graph messages search, ConsistencyLevel eventual; needs Mail.Read with admin consent). Copies a purge moved to Recoverable Items are not counted.

## 2.0.0

- Renamed the connector to `microsoft-purview-ediscovery-v2` (label "Microsoft Purview eDiscovery v2"). It was `microsoft-purview-ediscovery`. Install `microsoft-purview-ediscovery-v2` alongside `microsoft-purview-ediscovery`: this is a separate connector, not an upgrade in place, and `microsoft-purview-ediscovery` and its configurations are left as they are.
- Sample playbooks moved to the collection "Microsoft Purview eDiscovery v2 playbooks - 2.0.0", so they do not overwrite the `microsoft-purview-ediscovery` playbooks.

## 1.0.3

- The offline fixture gate also decodes base64 tokens (standard and url-safe) and checks the decoded text for tenant GUIDs, onmicrosoft.com, real UPN domains, routable IPv4 and 2025-2027 capture dates. The live fixtures pass it unchanged.

## 1.0.2

- New operation Execute API Request: a generic Graph pass-through under
  /v1.0/security/cases (GET, POST, PATCH, DELETE). The path must stay in that
  namespace, and an absolute URL must name the configured Graph host; refused
  requests are never sent. HTTP error answers return `ok: false`.
- Live fixtures for every operation (fixtures/live) and error mocks
  (fixtures/live/errors); a gate test fails when an operation lacks a typed
  model, a fixture or a test.
## 1.0.1

- list_case_operations no longer sends $expand=search: the Graph v1.0
  caseOperation resource does not expose the search navigation and the
  service answered 400. A Search ID filter is now refused with a clear error
  instead of returning unfiltered results.

## 1.0.0

Initial release.

- Cases: list (status filter and nextLink paging), create, get, close,
  reopen and delete eDiscovery cases on the Graph v1.0 security namespace
  (/v1.0/security/cases/ediscoveryCases); the beta /compliance/ediscovery
  namespace is not used.
- Custodians: add by email with an optional immediate applyHold, add a
  comma-separated batch with per-address results (existing custodians
  reported as already present, failures captured per address), list, get,
  release, activate, and apply or remove hold per custodian id from a
  comma-separated list, with per-id success and failure results.
- Custodian data sources: add and list userSources (mailbox and OneDrive)
  and siteSources (SharePoint sites).
- Non-custodial data sources: add a mailbox or SharePoint site (exactly one
  of the two) with an optional hold, and list them.
- Searches: create with a KQL content query, workload scopes, custodian
  sources bound through custodianSources@odata.bind and additional user or
  site sources; update, list (paged), get (expanding
  lastEstimateStatisticsOperation) and delete.
- Estimate statistics: run an estimate (configurable statisticsOptions) and
  read the last estimate of a search (indexed and unindexed counts and
  sizes, mailbox and site counts); wait for a search's statistics (kicks the
  estimate when the search has none, polls through the
  lastEstimateStatisticsOperation expansion) and wait for any long-running
  case operation to reach succeeded or failed; list a case's long-running
  operations filtered by search.
- Review sets: create, list, and add a search's results to a review set.
- Export result: start an export with pst or msg format, cloud attachment
  and document versions, and responsive or nonresponsive locations; the
  returned operation carries exportFileMetadata (downloadUrl, fileName,
  size) once the export completes.
- Purge data: purge mailboxes or Teams messages matched by a search with
  permanentlyDelete or recoverable, after validating both inputs.
- Application-only authentication through MSAL client credentials, with the
  MSAL token cache persisted in the connector configuration between runs.
- National cloud support through the Graph Host and Authority Host fields.
- Clear error messages for 401, 403, 404 and 429 (including Retry-After)
  responses, plus local validation of resource ids, site URLs and enum
  inputs.
