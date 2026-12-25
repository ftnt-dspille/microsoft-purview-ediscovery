---
title: "Microsoft Purview eDiscovery v2: evidence"
weight: 1
---

The multi-mailbox search and triage playbook creates a case, its custodians and
a search, then reads the search statistics. The playbook run on this page used a
mock Microsoft service, not a real tenant.

The connector's Configurations tab with the M365 Lab configuration selected.

<!-- step: ev01-01-configuration -->
![purview-01-configuration](purview-01-configuration.png?height=600px)

The EDiscovery Multi Mailbox Search and Triage run, FINISHED, against a mock
Microsoft service. The search found nothing, so the purge and export steps were
skipped.

<!-- step: ev01-04-usecase-run -->
![purview-04-usecase-run](purview-04-usecase-run.png?height=600px)

The OUTPUT pane of the Create Case step, the response from the mock service.

<!-- step: ev01-05-step-output -->
![purview-05-step-output](purview-05-step-output.png?height=600px)
