# Microsoft Purview eDiscovery v2: use cases

The sample collection "Sample - Microsoft Purview eDiscovery" (`playbooks/playbooks.yaml`) has nine
jobs. Each job chains connector operations to do one piece of eDiscovery work, reads back what it
changed, and writes a plain-language `summary`. Destructive steps (permanent purge, delete case,
delete search, close case) sit behind an analyst gate: a manual input with an explicit Decline branch.

## Proof status

Live-tested: the connector's own live harness (version 2.0.1) ran all 38 operations against a
Microsoft 365 test tenant, and the purge branches ran there, including the permanent immediate purge
(see the connector description). That harness does not run these playbooks.

Live-tested on 2.0.2: eight of the nine playbooks ran on a FortiSOAR box against a test tenant, as one lifecycle on a
scratch case (open with custodian and hold, sources, estimate and stage, export, close, reopen, delete case) plus the
read-only inventory; the case was deleted at the end. The run found and fixed five playbook faults (wait-step result read at
the wrong depth, a duplicate site source failing the job, the search delete never offered without a new name, a refused delete
failing the job, summaries claiming work for steps that did not run).

Not proven: the permanent purge job (it deletes mailbox items), every Decline or Keep gate answer, search name already taken,
estimate with zero hits, the non-custodial site source, the OneDrive source and the other-custodian input. The vendor-side
pictures from the Purview portal are still to be taken.

Soft (recoverable) purge is not proven. Every soft purge in the lab left a residual copy, so the
purge job uses only the permanent immediate purge.

## The jobs

| Job | Operations used | Refuses | Gate |
|---|---|---|---|
| Case: Open with Custodians and Hold | list_cases, create_case, create_custodian, create_custodians, apply_hold, list_custodians | missing case name or primary email; a case name already active | none |
| Search: Estimate and Stage to Review Set | get_case, list_searches, create_search, run_estimate_statistics, wait_for_search_statistics, get_search_statistics, create_review_set, add_to_review_set, wait_for_operation, list_review_sets | missing input; case not found or not active; search name taken; estimate did not finish; zero hits | none |
| Export: Approved Search Export | get_search, get_search_statistics, export_result, wait_for_operation, list_case_operations | missing input; search not found; no hits | Approve or Decline export |
| Purge: Permanent Purge with Residual Check | residual_copies (before and after), purge_data, wait_for_operation, list_case_operations | missing input; residual check failed; no copies left | Approve or Decline permanent purge |
| Release: Remove Hold, Release Custodian, Close Case | get_case, get_custodian, remove_hold, release_custodian, close_case | case or custodian not found | Close case or Leave open |
| Case: Reopen, Reactivate and Tidy Search | get_case, reopen_case, activate_custodian, update_search, get_search, delete_search, list_searches | missing case id; case not found | Delete search or Keep search |
| Case: Delete Closed Case | get_case, delete_case, list_cases | case not found; case not closed (this job deletes closed cases only) | Delete case or Keep case |
| Sources: Attach Mailbox, OneDrive, Site and Non-Custodial Sources | get_custodian, list_custodian_user_sources, create_custodian_user_source, create_custodian_site_source, list_custodian_site_sources, create_noncustodial_data_source, list_noncustodial_data_sources | missing case or custodian; nothing to add; custodian not found. A user source already attached is skipped | none |
| Inventory: Case Health and Status | health_check, list_cases, list_case_operations, list_review_sets, execute_api_request | the health check fails (stops); the Graph pass-through is refused by the connector for a path outside the eDiscovery namespace | none (read only) |

## Operation coverage

All 38 operations are used by at least one job.

| Operation | Job(s) |
|---|---|
| health_check | Inventory |
| list_cases | Open, Delete Closed Case, Inventory |
| create_case | Open |
| get_case | Search, Release, Reopen, Delete Closed Case |
| close_case | Release |
| reopen_case | Reopen |
| delete_case | Delete Closed Case |
| create_custodian | Open |
| create_custodians | Open |
| list_custodians | Open |
| get_custodian | Release, Sources |
| release_custodian | Release |
| activate_custodian | Reopen |
| apply_hold | Open |
| remove_hold | Release |
| create_custodian_user_source | Sources |
| create_custodian_site_source | Sources |
| list_custodian_user_sources | Sources |
| list_custodian_site_sources | Sources |
| create_noncustodial_data_source | Sources |
| list_noncustodial_data_sources | Sources |
| create_search | Search |
| update_search | Reopen |
| list_searches | Search, Reopen |
| get_search | Export, Reopen |
| delete_search | Reopen |
| run_estimate_statistics | Search |
| get_search_statistics | Search, Export |
| wait_for_search_statistics | Search |
| residual_copies | Purge |
| wait_for_operation | Search, Export, Purge |
| list_case_operations | Export, Purge, Inventory |
| create_review_set | Search |
| list_review_sets | Search, Inventory |
| add_to_review_set | Search |
| export_result | Export |
| purge_data | Purge |
| execute_api_request | Inventory |

## Known limits

- Purge is destructive: Graph allows 100 items per location, and Teams messages are permanently deleted for both purge types. The purge job runs mailboxes only.
- The residual count is a mailbox search, so it does not reach the Recoverable Items folders. Check those with a folder listing.
- A purge operation can report success while its per-item result is not visible in the Purview portal or the audit log (as seen in the lab).
- The export download link is in the step output and expires. The summary does not copy it.
- The analyst gates are FortiSOAR manual inputs. Their approver note goes to the case file in the playbook, not to Purview.
