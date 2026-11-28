# Live fixtures

These fixtures are sanitized captures of the connector's own output, taken
through the installed connector on a FortiSOAR appliance against a Microsoft 365
developer tenant (Microsoft Graph v1.0 eDiscovery). Every operation has one
success fixture here (`<operation>.json`), and the error mocks live under
`errors/`. The gate test `tests/test_fixture_gate.py` checks that every
operation in `info.json` has a typed model, a fixture (or a documented
exception) and a test.

## What the files hold

- `<operation>.json`: `result` is the connector output (the `data` field of
  the execute response), `params` the sanitized input.
- `errors/<name>.json`: `error_class` (`permission`, `not_found`, `conflict`,
  `bad_input`), the real `http_status` Graph returned, and the connector's
  message.

Sanitization: tenant, client and object GUIDs are replaced by
`00000000-0000-0000-0000-<n>` placeholders (the same id maps to the same
placeholder everywhere); mail addresses become `user<n>@example.test`;
SharePoint hosts become `contoso.sharepoint.example`; people and existing
case names are replaced by generic labels; every timestamp is
`2000-01-01T00:00:00Z`. Scratch case names keep their random run tag only.

## Capture run (sequence)

1. Stage 1: every non-destructive operation and the non-purge destructive
   ones (`apply_hold`, `remove_hold`, `release_custodian`, `activate_custodian`,
   `delete_search`, `close_case`, `reopen_case`, `delete_case`) ran once each,
   on scratch cases the run created. `add_to_review_set` and `export_result`
   ran on a scratch search and were waited to completion. Error mocks came from
   deliberate bad input and from the zero GUID.
2. Stage 2 (purge), on 1.0.2: one probe message with a unique token was sent to
   the test mailbox and confirmed in the Inbox listing. A scratch case held that
   mailbox as its only custodian, and the search was tightened to the probe
   subject, the sender and the received date. The estimate reported
   `indexedItemCount` 1, `unindexedItemCount` 1 and `mailboxCount` 1 for the
   same single message (the Inbox listing before the purge held one copy). The
   `purge_data` call (`permanentlyDelete`, `mailboxes`) answered 202 and the
   operation succeeded. After the purge the message was gone from the Inbox,
   Deleted Items and Recoverable Items Deletions, but one copy remained in the
   Recoverable Items Purges folder (last modified at the purge). Retention or
   hold behaviour keeps a permanently deleted item there, so a permanent purge
   is not a full erase in this tenant. The scratch case was deleted afterwards.
   The `purge_data` fixture is the 202 response of that run.
3. Cleanup: the scratch cases created by the run were deleted with a direct
   Graph DELETE after their holds and custodians were released by the
   connector; no existing case was touched.
4. The 401 mock came from a temporary configuration holding a wrong client
   secret, created for the run and removed afterwards.

## Findings from the live run

- A case id that does not exist (or is being deleted) answers
  `401 UnknownError`, not `404`. The connector now reports it as not found
  (see `errors/get_case_404.json`) instead of an authentication failure.
- Creating a search with neither a custodian nor a data source scope answers
  `400 BadRequest: At least one data source is required`.
- Adding a SharePoint site that is already a source of the custodian (its own
  OneDrive) answers `409 Conflict: dataSource already found`.
- A single gateway `502 Bad Gateway` (HTML page) interrupted one long
  `wait_for_operation` poll during the export; it came from the platform
  gateway, not from Graph, and the other waits completed normally.
- Estimate statistics report indexed and unindexed items separately; the
  total for a search is the sum of the two counts.

## Not captured

- `403` (permission denied): the lab app holds the eDiscovery application
  permissions, so no real 403 was produced. The connector's 403 message is
  covered by the offline tests only.
- `purge_data` success: see the purge sequence above.

## Verified on connector 1.0.2

Run against the installed 1.0.2 (the version that carries
`execute_api_request`), on a scratch case the run created and deleted:

- POST, GET, PATCH and DELETE through Execute API Request answered 201, 200,
  204 and 204 (fixture `execute_api_request.json`, examples included).
- A GET of the deleted case answered `401 UnknownError`; the operation returned
  it as `ok: false` without raising.
- A PUT method, an absolute URL on another host and a path with `..` were
  refused before any request was sent (`errors/refused_*.json`).
- get_case on the zero GUID now reports `Not found or not accessible (HTTP 401
  UnknownError)` instead of an authentication failure.
