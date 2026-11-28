"""Typed outputs for the ``microsoft-purview-ediscovery-v2`` connector.

Source: the ``microsoft-purview-ediscovery-v2`` connector repo
(info.json version 1.0.1; the models were derived from 1.0.0, label
"Microsoft Purview eDiscovery"). The
connector talks to the Microsoft Graph **v1.0 security namespace**
(``/v1.0/security/cases/ediscoveryCases``), NOT the beta
``/compliance/ediscovery`` surface, with application-only client
credentials through MSAL.

One output model per operation the sample playbook uses, plus the v1.0
resource shapes those outputs carry (ediscoveryCase, ediscoveryCustodian,
userSource, ediscoverySearch, the caseOperation family and
exportFileMetadata). The models exist so playbook tooling (compiler,
linter, agent) knows what ``vars.steps.<step>.<field>`` can hold after one
of these ops runs -- connector outputs land under ``data`` in production
and directly on the step under ``--mock`` (see the linter's mock-envelope
rule).

Wire quirks the models normalize (all source-derived from the connector's
operations.py v1.0.0 and the v1.0 resource docs, none live-verified yet):

- collection ops return the connector's own page envelope
  ``{items, count, pages, next_link}`` -- NOT the raw Graph ``value`` page;
  ``next_link`` is present only when a ``limit`` stopped the merge early.
- long-running actions (purge, export, estimate, add-to-review-set) answer
  ``202`` and the connector follows the ``Location`` header to the created
  operation resource; an action answered without a Location collapses to
  ``{status_code, status}`` (``status`` ``success`` for 204, ``accepted``
  otherwise).
- ``wait_for_search_statistics`` kicks ``estimateStatistics`` itself when
  the search has no recent estimate; its ``lastEstimateStatistics`` is the
  six-field statistics block of the terminal estimate operation.
- ``create_custodians`` never raises on a bad address: its ``results`` row
  carries ``status`` ``created`` | ``exists`` | ``failed`` and, on failure,
  ``error`` (plus ``custodian_id: null``); ``custodian_ids`` is the CSV of
  every resolved id.

Provenance for every model here, until live captures land:
``Provenance: source-derived (operations.py v1.0.0, info.json output_schema),
live-capture pending.``
"""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

#: Exact provenance string for this connector's models (info.json version
#: 1.0.0).
PROVENANCE = ("Provenance: source-derived (operations.py v1.0.0, info.json "
              "output_schema), live-capture pending.")


class _WireModel(BaseModel):
    model_config = ConfigDict(extra="allow", populate_by_name=True)


# ---------------------------------------------------------------------------
# Case operations (the 202/Location family; the search section expands one)
# ---------------------------------------------------------------------------

OperationStatus = Literal["pending", "running", "succeeded", "failed",
                          "partiallySucceeded"]


class ExportFileMetadata(_WireModel):
    """One file of a finished export.

    ``downloadUrl`` is a pre-authenticated URL Graph hands out once the
    export completes; ``size`` is in bytes.

    Provenance: source-derived (operations.py v1.0.0 export_result, info.json
    output_schema), live-capture pending.
    """

    downloadUrl: str | None = None
    fileName: str | None = None
    size: int | None = None


class CaseOperation(_WireModel):
    """The caseOperation family: estimate, purge, export, addToReviewSet.

    ``statisticsOptions`` belongs to the estimate flavor, the export body
    fields plus ``exportFileMetadata`` to the export flavor. ``search`` is
    absent when the caller did not expand it. ``list_case_operations`` does
    not expand it since connector 1.0.1 (Graph v1.0 case operations expose no
    search relationship), so its items carry no ``search``.

    Provenance: source-derived (operations.py v1.0.0, info.json
    output_schema), live-capture pending.
    """

    id: str
    action: Literal["estimateStatistics", "purgeData", "exportResult",
                    "addToReviewSet", "holdReminder", "applyHold",
                    "removeHold", "unknownFutureValue"] | None = None
    status: OperationStatus | None = None
    percentProgress: int | None = None
    createdDateTime: str | None = None
    completedDateTime: str | None = None
    statisticsOptions: str | None = None
    indexedItemCount: int | None = None
    indexedItemsSize: int | None = None
    unindexedItemCount: int | None = None
    unindexedItemsSize: int | None = None
    mailboxCount: int | None = None
    siteCount: int | None = None
    displayName: str | None = None
    description: str | None = None
    exportFormat: Literal["pst", "msg"] | None = None
    exportLocation: Literal["responsiveLocations",
                            "nonresponsiveLocations"] | None = None
    cloudAttachmentVersion: Literal["latest", "recent10", "recent100",
                                    "all"] | None = None
    documentVersion: Literal["latest", "recent10", "recent100",
                             "all"] | None = None
    exportFileMetadata: list[ExportFileMetadata] | None = None
    search: dict[str, Any] | None = None


class EstimateOperation(CaseOperation):
    """``lastEstimateStatisticsOperation`` of a search: the estimate flavor
    of the caseOperation family, carrying the statistics fields once it
    succeeded."""


class PurgeResult(CaseOperation):
    """``purge_data`` output: the created purgeData operation (the connector
    followed the 202 Location)."""


class ExportResultOperation(CaseOperation):
    """``export_result`` output: the created exportResult operation."""


class OperationsPage(_WireModel):
    """``list_case_operations`` output (the connector's page envelope). The
    items carry no ``search``: the op does not expand it (connector 1.0.1)."""

    items: list[CaseOperation]
    count: int
    pages: int
    next_link: str | None = None


class WaitForOperationResult(_WireModel):
    """``wait_for_operation`` output."""

    case_id: str
    operation_id: str
    elapsed_seconds: float
    polls: int
    operation: CaseOperation


# ---------------------------------------------------------------------------
# Case
# ---------------------------------------------------------------------------

CaseStatus = Literal["active", "pendingDelete", "closing", "closed"]


class EdiscoveryCase(_WireModel):
    """A ``microsoft.graph.security.ediscoveryCase``.

    ``closedDateTime`` appears only on closed cases; ``externalId`` only
    when the case was created with one.

    Provenance: source-derived (operations.py v1.0.0, info.json
    output_schema), live-capture pending.
    """

    id: str
    displayName: str
    description: str | None = None
    status: CaseStatus | None = None
    externalId: str | None = None
    createdDateTime: str | None = None
    lastModifiedDateTime: str | None = None
    closedDateTime: str | None = None


class CasesPage(_WireModel):
    """``list_cases`` output: the connector's own page envelope, not the
    raw Graph ``value`` page (EdiscoveryClient.list_all)."""

    items: list[EdiscoveryCase]
    count: int
    pages: int
    next_link: str | None = None


class CreatedCase(_WireModel):
    """``create_case`` output: the created case body (Graph answers a POST
    with the full resource)."""

    id: str
    displayName: str
    description: str | None = None
    status: CaseStatus | None = None
    createdDateTime: str | None = None
    lastModifiedDateTime: str | None = None


# ---------------------------------------------------------------------------
# Custodians
# ---------------------------------------------------------------------------

CustodianStatus = Literal["active", "released"]
HoldStatus = Literal["applied", "applying", "removing", "notApplied",
                     "unknownFutureValue"]


class EdiscoveryCustodian(_WireModel):
    """A ``microsoft.graph.security.ediscoveryCustodian``.

    Provenance: source-derived (operations.py v1.0.0, info.json
    output_schema), live-capture pending.
    """

    id: str
    email: str
    displayName: str | None = None
    status: CustodianStatus | None = None
    holdStatus: HoldStatus | None = None
    createdDateTime: str | None = None
    lastModifiedDateTime: str | None = None
    releasedDateTime: str | None = None


class CustodiansPage(_WireModel):
    """``list_custodians`` output (the connector's page envelope)."""

    items: list[EdiscoveryCustodian]
    count: int
    pages: int
    next_link: str | None = None


class CustodianCreateResult(_WireModel):
    """``create_custodian`` output: the created custodian plus whether the
    connector managed to start the hold on its sources."""

    custodian: EdiscoveryCustodian
    hold_applied: bool


class CustodianRow(_WireModel):
    """One per-email row of ``create_custodians.results``.

    ``custodian_id`` is null exactly when ``status`` is ``failed``; the
    ``error`` text is present only on failed rows and ``warning`` only when
    the custodian was created but its applyHold call did not.

    Provenance: source-derived (operations.py v1.0.0 create_custodians),
    live-capture pending.
    """

    email: str
    custodian_id: str | None = None
    status: Literal["created", "exists", "failed"]
    error: str | None = None
    warning: str | None = None


class CustodiansBulkResult(_WireModel):
    """``create_custodians`` output."""

    case_id: str
    requested: int
    created_count: int
    exists_count: int
    failed_count: int
    results: list[CustodianRow]
    custodian_ids: str


class UserSource(_WireModel):
    """A ``microsoft.graph.security.userSource`` (a custodian's mailbox and
    OneDrive).

    Provenance: source-derived (operations.py v1.0.0, info.json
    output_schema), live-capture pending.
    """

    id: str
    email: str | None = None
    displayName: str | None = None
    holdStatus: HoldStatus | None = None
    includedSources: str | None = None
    siteWebUrl: str | None = None
    createdDateTime: str | None = None


class SiteSource(_WireModel):
    """A ``microsoft.graph.security.siteSource`` (a SharePoint site)."""

    id: str
    displayName: str | None = None
    holdStatus: HoldStatus | None = None
    site: dict[str, Any] | None = None
    createdDateTime: str | None = None


# ---------------------------------------------------------------------------
# Searches
# ---------------------------------------------------------------------------

DataSourceScope = Literal[
    "none", "allTenantMailboxes", "allTenantSites", "allCaseCustodians",
    "allCaseNoncustodialDataSources",
]


class EdiscoverySearch(_WireModel):
    """A ``microsoft.graph.security.ediscoverySearch``.

    ``lastEstimateStatisticsOperation`` is present only when the caller
    expanded it and the search has been estimated at least once.

    Provenance: source-derived (operations.py v1.0.0 get_search, info.json
    output_schema), live-capture pending.
    """

    id: str
    displayName: str
    description: str | None = None
    contentQuery: str | None = None
    dataSourceScopes: DataSourceScope | None = None
    lastEstimateStatisticsOperation: EstimateOperation | None = None
    createdDateTime: str | None = None
    lastModifiedDateTime: str | None = None


class SearchesPage(_WireModel):
    """``list_searches`` output (the connector's page envelope)."""

    items: list[EdiscoverySearch]
    count: int
    pages: int
    next_link: str | None = None


class SearchCreateResult(_WireModel):
    """``create_search`` output: the created search plus every
    additionalSource the connector attached after creation."""

    search: EdiscoverySearch
    additional_sources: list[dict[str, Any]]


class DeletedSearchResult(_WireModel):
    """``delete_search`` output: the connector's no-body envelope (a 204
    DELETE answers no body, so the op collapses to the status pair)."""

    status_code: int
    status: Literal["success"]


class SearchStatisticsResult(_WireModel):
    """``get_search_statistics`` output.

    ``operation`` is the last estimate operation and is null when the search
    has never been estimated; ``lastEstimateStatistics`` then is null too.

    Provenance: source-derived (operations.py v1.0.0), live-capture pending.
    """

    case_id: str
    search_id: str
    estimated: bool
    operation: CaseOperation | None = None
    lastEstimateStatistics: dict[str, Any] | None = None


class WaitSearchStatisticsResult(_WireModel):
    """``wait_for_search_statistics`` output.

    ``kicked`` is True when the op had to start the estimateStatistics
    action itself; ``lastEstimateStatistics`` carries the six statistics
    fields of the terminal estimate operation.

    Provenance: source-derived (operations.py v1.0.0), live-capture pending.
    """

    case_id: str
    search_id: str
    estimated: bool
    kicked: bool
    elapsed_seconds: float
    operation: CaseOperation
    lastEstimateStatistics: dict[str, Any] | None = None


class ResidualCustodian(_WireModel):
    """One custodian's residual mail copies after a purge."""

    custodian_id: str | None = None
    email: str
    residual_copies: int


class ResidualCopiesResult(_WireModel):
    """``residual_copies`` output: matches still found outside Recoverable Items.

    ``residual_total`` is the sum over the custodians; zero means no copy the
    search matches is visible in any custodian's mail folders.

    Provenance: source-derived (operations.py), live-capture pending.
    """

    case_id: str
    search_id: str
    content_query: str
    custodians: list[ResidualCustodian]
    residual_total: int


class ApiRequestResult(_WireModel):
    """Result of Execute API Request: the raw Graph answer, never raised.

    ``ok`` is true for 2xx answers; ``body`` is the parsed JSON, the text
    of a non-JSON answer, or null for an empty one.

    Provenance: source-derived (operations.py execute_api_request, 1.0.2),
    live-capture pending until the 1.0.2 install.
    """

    method: str
    path: str
    status_code: int
    ok: bool
    location: str | None = None
    body: Any = None


# ---------------------------------------------------------------------------
# Remaining operations (live-captured on connector 1.0.1)
# ---------------------------------------------------------------------------


class HealthCheckResult(_WireModel):
    """``health_check`` output: a token was acquired and one case was read.

    Provenance: live-captured (connector 1.0.1, lab box).
    """

    status: str


class CaseActionResult(_WireModel):
    """Close, reopen and delete case: a 204 action answered with ``status``
    success, plus the ``case_id`` the connector echoes back.

    Provenance: live-captured (connector 1.0.1, lab box).
    """

    status_code: int
    status: str
    case_id: str


class AcceptedActionResult(_WireModel):
    """A 202 action without a Location header (release and activate custodian).

    Provenance: live-captured (connector 1.0.1, lab box).
    """

    status_code: int
    status: str


class HoldBatchResult(_WireModel):
    """apply_hold and remove_hold: one result per id, with the failures kept.

    Provenance: live-captured (connector 1.0.1, lab box).
    """

    requested: int
    succeeded: list[str]
    failed: list[dict[str, Any]]


class CollectionPage(_WireModel):
    """The connector's page envelope for the sub-collection list operations.

    Provenance: live-captured (connector 1.0.1, lab box).
    """

    items: list[dict[str, Any]]
    count: int
    pages: int
    next_link: str | None = None


class StatusOnlyResult(_WireModel):
    """update_search answers 204 with no body; the connector returns status.

    Provenance: live-captured (connector 1.0.1, lab box).
    """

    status_code: int
    status: str


class NoncustodialCreateResult(_WireModel):
    """create_noncustodial_data_source: the created source and the hold flag.

    Provenance: live-captured (connector 1.0.1, lab box).
    """

    noncustodial_data_source: dict[str, Any]
    hold_applied: bool


class ReviewSet(_WireModel):
    """A review set as returned by create and list review sets.

    Provenance: live-captured (connector 1.0.1, lab box).
    """

    id: str
    displayName: str | None = None
    createdDateTime: str | None = None


class ReviewSetsPage(_WireModel):
    """list_review_sets output: the connector's page envelope.

    Provenance: live-captured (connector 1.0.1, lab box).
    """

    items: list[ReviewSet]
    count: int
    pages: int
    next_link: str | None = None


# ---------------------------------------------------------------------------
# Op -> model registry (consumed by tests and the mock loader)
# ---------------------------------------------------------------------------

OPERATION_MODELS: dict[str, Any] = {
    "list_cases": CasesPage,
    "create_case": CreatedCase,
    "get_case": EdiscoveryCase,
    "create_custodian": CustodianCreateResult,
    "create_custodians": CustodiansBulkResult,
    "list_custodians": CustodiansPage,
    "create_custodian_user_source": UserSource,
    "create_custodian_site_source": SiteSource,
    "create_search": SearchCreateResult,
    "list_searches": SearchesPage,
    "get_search": EdiscoverySearch,
    "delete_search": DeletedSearchResult,
    "run_estimate_statistics": EstimateOperation,
    "get_search_statistics": SearchStatisticsResult,
    "wait_for_search_statistics": WaitSearchStatisticsResult,
    "residual_copies": ResidualCopiesResult,
    "wait_for_operation": WaitForOperationResult,
    "list_case_operations": OperationsPage,
    "export_result": ExportResultOperation,
    "purge_data": PurgeResult,
    "execute_api_request": ApiRequestResult,
    "health_check": HealthCheckResult,
    "close_case": CaseActionResult,
    "reopen_case": CaseActionResult,
    "delete_case": CaseActionResult,
    "get_custodian": EdiscoveryCustodian,
    "release_custodian": AcceptedActionResult,
    "activate_custodian": AcceptedActionResult,
    "apply_hold": HoldBatchResult,
    "remove_hold": HoldBatchResult,
    "list_custodian_user_sources": CollectionPage,
    "list_custodian_site_sources": CollectionPage,
    "create_noncustodial_data_source": NoncustodialCreateResult,
    "list_noncustodial_data_sources": CollectionPage,
    "update_search": StatusOnlyResult,
    "create_review_set": ReviewSet,
    "list_review_sets": ReviewSetsPage,
    "add_to_review_set": CaseOperation,
}

__all__ = [
    "PROVENANCE",
    "EdiscoveryCase", "CasesPage", "CreatedCase",
    "EdiscoveryCustodian", "CustodiansPage", "CustodianCreateResult",
    "CustodianRow", "CustodiansBulkResult",
    "UserSource", "SiteSource",
    "EdiscoverySearch", "SearchesPage", "SearchCreateResult",
    "DeletedSearchResult",
    "ExportFileMetadata", "CaseOperation", "EstimateOperation",
    "OperationsPage", "PurgeResult", "ExportResultOperation",
    "WaitForOperationResult", "WaitSearchStatisticsResult",
    "ResidualCopiesResult", "ResidualCustodian",
    "SearchStatisticsResult",
    "ApiRequestResult",
    "OPERATION_MODELS",
]
