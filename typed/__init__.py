"""Typed output models for the microsoft-purview-ediscovery-v2 connector.

``OPERATION_MODELS`` is the contract the fsr-playbooks framework loads
(``fsr_playbooks.connectors.contract.load_operation_models``): it maps each
operation name to its output pydantic model. No operation here has an input
model, so every value is a plain model class; a ``(input, output)`` tuple is
the form to use if one is added later.

The models are build- and test-time only. They import pydantic and nothing
from the framework, so the connector bundle never needs the framework at
runtime.
"""
from .microsoft_purview_ediscovery import (
    OPERATION_MODELS,
    PROVENANCE,
    ApiRequestResult,
    CaseOperation,
    CasesPage,
    CaseStatus,
    CreatedCase,
    CustodianCreateResult,
    CustodianRow,
    CustodiansBulkResult,
    CustodiansPage,
    DataSourceScope,
    DeletedSearchResult,
    EdiscoveryCase,
    EdiscoveryCustodian,
    EdiscoverySearch,
    EstimateOperation,
    ExportFileMetadata,
    ExportResultOperation,
    HoldStatus,
    OperationsPage,
    OperationStatus,
    PurgeResult,
    SearchCreateResult,
    SearchesPage,
    SearchStatisticsResult,
    SiteSource,
    UserSource,
    WaitForOperationResult,
    WaitSearchStatisticsResult,
    ResidualCopiesResult,
    ResidualCustodian,
)

__all__ = [
    "OPERATION_MODELS",
    "PROVENANCE",
    "ApiRequestResult",
    "CaseOperation",
    "CasesPage",
    "CaseStatus",
    "CreatedCase",
    "CustodianCreateResult",
    "CustodianRow",
    "CustodiansBulkResult",
    "CustodiansPage",
    "DataSourceScope",
    "DeletedSearchResult",
    "EdiscoveryCase",
    "EdiscoveryCustodian",
    "EdiscoverySearch",
    "EstimateOperation",
    "ExportFileMetadata",
    "ExportResultOperation",
    "HoldStatus",
    "OperationsPage",
    "OperationStatus",
    "PurgeResult",
    "SearchCreateResult",
    "SearchesPage",
    "SearchStatisticsResult",
    "SiteSource",
    "UserSource",
    "WaitForOperationResult",
    "WaitSearchStatisticsResult",
    "ResidualCopiesResult",
    "ResidualCustodian",
]
