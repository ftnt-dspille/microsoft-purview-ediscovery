"""Scenario E gates for the microsoft-purview-ediscovery-v2 playbooks.

``playbooks/playbooks.yaml`` is the source of truth and ``playbooks/playbooks.json``
its compiled artefact. The gates, all offline:

1. compile -- the YAML compiles with no error-severity findings and only the
   unknown-connector class of warnings (the reference store does not carry this
   connector yet).
2. artefact -- a fresh compile, through the same transforms ``build.py`` applies,
   reproduces the committed ``playbooks.json`` modulo the build-stamped fields.
3. branches -- every approval, no-op, degraded and adopt branch steps through the
   offline simulator to its terminal outcome.
4. mock fidelity -- every connector step carries a mock in the production
   envelope, and every mock payload validates through the typed models with the
   connector contract loader (``fsr_playbooks.connectors.contract``).

The reference store is read from ``FSRPB_DB`` (see ``conftest.py``); without it
the compile and branch gates skip, and the mock gates still run.
"""
from __future__ import annotations

import copy
import importlib.util
import json
from pathlib import Path

import pytest
import yaml

pytest.importorskip(
    "mcp",
    reason="mcp package not installed (pip install -r requirements-dev.txt)",
)

import fsr_playbooks.mcp_server as mcp_server  # noqa: E402
import fsr_playbooks.mcp_server._shared  # noqa: E402,F401
from fsr_playbooks.compiler import compile_yaml  # noqa: E402
from fsr_playbooks.connectors.contract import (  # noqa: E402
    check_mock_results,
    load_operation_models,
)

CONNECTOR_DIR = Path(__file__).resolve().parent.parent
CONNECTOR = "microsoft-purview-ediscovery-v2"
PLAYBOOKS = CONNECTOR_DIR / "playbooks"
YAML_IN = PLAYBOOKS / "playbooks.yaml"
JSON_OUT = PLAYBOOKS / "playbooks.json"

#: The reference store does not carry this connector yet, so these are the only
#: warnings a clean compile may carry (build.py compiles with the same set).
LAX_CODES = {"unknown_connector", "unknown_operation", "unknown_param"}

#: The Resolve Inputs step calls ``get_current_datetime()`` on purpose; the
#: playbook comment explains why it sits in its own variable. The compiler warns
#: that it is an unknown bare name, which is the intended, documented state.
ACCEPTED_WARNINGS = LAX_CODES | {"jinja_undefined_variable"}


def _load_build_module():
    spec = importlib.util.spec_from_file_location("purview_build", PLAYBOOKS / "build.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture(autouse=True)
def _offline_stepper(monkeypatch, db_path):
    """Force the stepper offline and point it at the reference store."""
    monkeypatch.setattr(mcp_server._shared, "_live_client", lambda: None)
    monkeypatch.setenv("FSRPB_DB", str(db_path))


def _code_of(error) -> str:
    code = error.code
    value = getattr(code, "value", None)
    if isinstance(value, str):
        return value
    return str(getattr(code, "name", code)).lower()


def _trace_by_id(result: dict) -> dict[str, dict]:
    return {record["step_id"]: record for record in result["trace"]}


def _terminal_outputs(result: dict) -> list[dict]:
    """Every step output that carries an ``outcome`` (the terminal set_variable)."""
    return [r["output"] for r in result["trace"]
            if isinstance(r.get("output"), dict) and "outcome" in r["output"]]


# ---- 1. compile --------------------------------------------------------


def test_scenario_e_yaml_compiles_clean(db_path):
    """Zero error-severity findings; only unknown-connector-class warnings."""
    res = compile_yaml(YAML_IN.read_text(), db_path, lax_codes=LAX_CODES)
    errors = [e for e in res.errors if getattr(e, "severity", "") == "error"]
    assert res.ok and not errors, [e.to_dict() for e in res.errors]
    unexpected = [(_code_of(e), e.message) for e in res.errors
                  if _code_of(e) not in ACCEPTED_WARNINGS]
    assert not unexpected, unexpected


# ---- 2. artefact -------------------------------------------------------


def test_scenario_e_compiled_json_matches_committed(db_path):
    """The committed playbooks.json is not stale vs playbooks.yaml.

    The fresh compile goes through build.py's own collection-version sync
    before comparison, so the check is "what build.py would write", not "what
    the raw compiler emits". Compared modulo the fields the compiler derives
    from the environment rather than the document:

    - ``lastModifyDate`` -- pinned by build.py to SOURCE_DATE_EPOCH or the YAML mtime.
    - ``config`` -- re-derived per appliance; ``""`` is the default-configuration sentinel.
    - the connector-step display envelope (``name``/``operationTitle``/``version``/
      ``step_variables``/``pickFromTenant``) -- stamped only when the catalog knows
      the connector.
    """
    build = _load_build_module()
    res = compile_yaml(YAML_IN.read_text(), db_path, lax_codes=LAX_CODES)
    fresh_doc = build._sync_collection_version(copy.deepcopy(res.fsr_json),
                                               CONNECTOR_DIR / "info.json")

    _STAMPED = {"version", "name", "operationTitle", "step_variables",
                "pickFromTenant"}

    def _normalize(doc):
        doc = copy.deepcopy(doc)

        def _walk(n):
            if isinstance(n, dict):
                n.pop("lastModifyDate", None)
                if "connector" in n and "operation" in n:
                    for key in _STAMPED:
                        n.pop(key, None)
                    if isinstance(n.get("config"), str):
                        n["config"] = "<config>"
                for v in n.values():
                    _walk(v)
            elif isinstance(n, list):
                for v in n:
                    _walk(v)

        _walk(doc)
        return json.dumps(doc, indent=2) + "\n"

    committed = json.loads(JSON_OUT.read_text())
    assert _normalize(fresh_doc) == _normalize(committed), (
        f"{JSON_OUT} is stale: rebuild it with playbooks/build.py"
    )


# ---- 3. branches -------------------------------------------------------


_BRANCH_CASES = [
    # Scenario E - eDiscovery multi mailbox search and triage
    # (microsoft-purview-ediscovery-v2). The default run opens the case and the
    # search (the mocks list neither by the default names), so cleanup runs;
    # the adopt paths are pinned by binding the display names as inputs.
    {
        "id": "E-soft-purge",
        "yaml": "microsoft-purview-ediscovery-v2",
        "playbook": "EDiscovery Multi Mailbox Search and Triage",
        "manual": {"Analyst Gate": "soft purge"},
        "present": ["Create Case", "Add Custodians", "Create Mailbox Sources",
                    "Create Search", "Wait For Statistics", "Analyst Gate",
                    "Soft Purge", "Wait Soft Purge", "Mark Soft Purge",
                    "Residual Check", "Verify Residual", "Cleanup Search"],
        "absent": ["Hard Purge", "Export Results", "No Hits Cleanup"],
        "outcome": "purged_recoverable",
        "terminal_extra": {
            "case_id": "00000000-0000-0000-0000-00000000c009",
            "search_id": "00000000-0000-0000-0000-00000000f103",
            "action": "soft purge (recoverable items folder)",
            "total_items": 128,
        },
    },
    {
        "id": "E-hard-purge",
        "yaml": "microsoft-purview-ediscovery-v2",
        "playbook": "EDiscovery Multi Mailbox Search and Triage",
        "manual": {"Analyst Gate": "hard purge"},
        "present": ["Hard Purge", "Wait Hard Purge", "Mark Hard Purge",
                    "Residual Check", "Verify Residual", "Cleanup Search"],
        "absent": ["Soft Purge", "Wait Soft Purge", "Export Results"],
        "outcome": "purged_permanent",
        "terminal_extra": {
            "action": "hard purge (permanently deleted)",
            "operation_id": "00000000-0000-0000-0000-00000000f204",
        },
    },
    {
        "id": "E-export",
        "yaml": "microsoft-purview-ediscovery-v2",
        "playbook": "EDiscovery Multi Mailbox Search and Triage",
        "manual": {"Analyst Gate": "export"},
        "present": ["Export Results", "Wait For Export", "Record Export",
                    "Cleanup Search"],
        "absent": ["Soft Purge", "Hard Purge"],
        "outcome": "exported",
        "terminal_extra": {
            "export_files": "export-1.zip",
            "download_url": "https://contoso.example/ediscovery-exports/export-1.zip",
        },
    },
    {
        "id": "E-no-action",
        "yaml": "microsoft-purview-ediscovery-v2",
        "playbook": "EDiscovery Multi Mailbox Search and Triage",
        "manual": {"Analyst Gate": "no action"},
        "present": ["No Action", "Cleanup Search"],
        "absent": ["Soft Purge", "Export Results"],
        "outcome": "no_action",
    },
    {
        # Unattended run: the preselected choice routes around the card.
        "id": "E-preselected-export",
        "yaml": "microsoft-purview-ediscovery-v2",
        "playbook": "EDiscovery Multi Mailbox Search and Triage",
        "input": {"purge_choice": "export", "incident_id": "1042"},
        "present": ["Response Mode", "Export Results", "Wait For Export",
                    "Record Case File"],
        "ran": ["Record Case File"],
        "absent": ["Analyst Gate"],
        "outcome": "exported",
    },
    {
        "id": "E-no-hits",
        "yaml": "microsoft-purview-ediscovery-v2",
        "playbook": "EDiscovery Multi Mailbox Search and Triage",
        "branches": {"Hits Found": "No hits"},
        "present": ["Mark No Hits", "No Hits Cleanup"],
        "absent": ["Response Mode", "Analyst Gate", "Soft Purge",
                   "Cleanup Search"],
        "outcome": "no_hits",
        # Forced branch: the mock estimate still reports 128 indexed items, and
        # the no-hits close-out keeps the unindexed count as reported (4).
        "terminal_extra": {"unindexed_items": 4, "action": "none"},
    },
    {
        # A search by this exact name already exists: it is reused and the
        # cleanup step is bypassed by its when-gate (a pre-existing search
        # definition survives the run).
        "id": "E-adopt-existing-search",
        "yaml": "microsoft-purview-ediscovery-v2",
        "playbook": "EDiscovery Multi Mailbox Search and Triage",
        "input": {"search_display_name": "Search One"},
        "manual": {"Analyst Gate": "no action"},
        "present": ["Adopt Search", "Cleanup Search"],
        "ran": ["Adopt Search"],
        "skipped": ["Cleanup Search"],
        "absent": ["Create Search"],
        "outcome": "no_action",
        "terminal_extra": {
            "search_id": "00000000-0000-0000-0000-00000000f101",
        },
    },
    {
        "id": "E-adopt-existing-case",
        "yaml": "microsoft-purview-ediscovery-v2",
        "playbook": "EDiscovery Multi Mailbox Search and Triage",
        "input": {"case_name": "Quarterly audit hold"},
        "manual": {"Analyst Gate": "soft purge"},
        "present": ["Adopt Case", "Soft Purge"],
        "absent": ["Create Case"],
        "outcome": "purged_recoverable",
        "terminal_extra": {
            "case_id": "00000000-0000-0000-0000-00000000c002",
        },
    },
]


def _patch_block(text: str, step: str, pairs: list[tuple[str, str]]) -> str:
    """Replace values inside one step's mock_result block only."""
    start = text.index(f"      - name: {step}\n")
    end = text.index("\n      - name: ", start + 1)
    block = text[start:end]
    for old, new in pairs:
        block = block.replace(old, new)
    return text[:start] + block + text[end:]


def _recheck_yaml(found: bool) -> str:
    """Triage with zero indexed matches and four unindexed; the recheck finds hits or none."""
    text = _patch_block(YAML_IN.read_text(), "Wait For Statistics",
                        [("indexedItemCount: 128", "indexedItemCount: 0")])
    if found:
        text = _patch_block(text, "Wait Recheck Index",
                            [("indexedItemCount: 0", "indexedItemCount: 5")])
    return text


@pytest.mark.parametrize("found", [True, False], ids=["recheck-finds-hits", "recheck-no-hits"])
def test_scenario_e_index_recheck_gate(found: bool):
    """Zero indexed with unindexed items takes one bounded recheck before the no-hits answer."""
    result = mcp_server.step_through_playbook(
        yaml_text=_recheck_yaml(found),
        playbook="EDiscovery Multi Mailbox Search and Triage",
        input=None,
        manual_choices={"Analyst Gate": "soft purge"},
        branch_choices=None,
        execute_safe_ops=False,
        max_steps=60,
    )
    assert result["ok"], result.get("first_error")
    by_id = _trace_by_id(result)
    for name in ("Recheck Index", "Wait Recheck Index", "Recheck Summary",
                 "Summarize Recheck", "Hits After Recheck"):
        assert name in by_id, f"{name!r} must run after the first estimate found no indexed items"
    if found:
        assert "Response Mode" in by_id and "Mark No Hits" not in by_id
        assert _terminal_outputs(result)[-1]["outcome"] == "purged_recoverable"
    else:
        assert "Mark No Hits" in by_id and "Response Mode" not in by_id
        assert _terminal_outputs(result)[-1]["outcome"] == "no_hits"


def _residual_yaml() -> str:
    """The purge leaves one mail copy for one custodian."""
    return _patch_block(YAML_IN.read_text(), "Residual Check",
                        [("residual_copies: 0", "residual_copies: 1"),
                         ("residual_total: 0", "residual_total: 1")])


def test_scenario_e_purge_with_residual_copy_outcome():
    """A copy the purge left in a mail folder makes the outcome purged_with_residual."""
    result = mcp_server.step_through_playbook(
        yaml_text=_residual_yaml(),
        playbook="EDiscovery Multi Mailbox Search and Triage",
        input=None,
        manual_choices={"Analyst Gate": "soft purge"},
        branch_choices=None,
        execute_safe_ops=False,
        max_steps=60,
    )
    assert result["ok"], result.get("first_error")
    by_id = _trace_by_id(result)
    assert "Verify Residual" in by_id
    assert _terminal_outputs(result)[-1]["outcome"] == "purged_with_residual"


@pytest.mark.parametrize("case", _BRANCH_CASES, ids=lambda c: c["id"])
def test_scenario_e_branches_run_end_to_end(case: dict):
    """Each approval / no-op / degraded / adopt branch routes to its terminal outcome."""
    result = mcp_server.step_through_playbook(
        yaml_text=YAML_IN.read_text(),
        playbook=case["playbook"],
        input=case.get("input"),
        manual_choices=case.get("manual"),
        branch_choices=case.get("branches"),
        execute_safe_ops=False,
        max_steps=60,
    )
    assert result["ok"], result.get("first_error")
    by_id = _trace_by_id(result)

    ran = list(by_id)
    for name in case["present"]:
        assert name in by_id, f"expected {name!r} to run; trace ran {ran}"
    for name in case["absent"]:
        assert name not in by_id, f"{name!r} must not run on this branch"
    # A step behind a falsy step-level `when:` stays IN the trace as skipped
    # (FSR bypasses it at runtime); `ran` pins steps whose gate must have passed.
    for name in case.get("skipped", []):
        record = by_id.get(name)
        assert record is not None and record.get("status") == "skipped", (
            f"{name!r} must appear as a skipped (when-gated) step, got "
            f"{None if record is None else record.get('status')!r}"
        )
    for name in case.get("ran", []):
        record = by_id.get(name)
        assert record is not None, f"expected {name!r} to run; trace ran {ran}"
        assert record.get("status") != "skipped", (
            f"{name!r} is in the trace but its when-gate skipped it"
        )

    terminals = _terminal_outputs(result)
    matching = [t for t in terminals if t["outcome"] == case["outcome"]]
    assert matching, (
        f"no terminal reached outcome {case['outcome']!r}; "
        f"terminals: {[t['outcome'] for t in terminals]}"
    )
    for key, want in case.get("terminal_extra", {}).items():
        assert matching[0].get(key) == want, (
            f"terminal {key} = {matching[0].get(key)!r}, want {want!r}"
        )


# ---- 4. mock fidelity --------------------------------------------------


def test_scenario_e_every_connector_step_carries_mock_envelope():
    """Connector steps mock in the production envelope; snippet mocks carry
    ``code_output``; decision/manual/set_variable steps carry none."""
    doc = yaml.safe_load(YAML_IN.read_text())
    for pb in doc["playbooks"]:
        for step in pb["steps"]:
            mock = step.get("mock_result")
            if step["type"] in ("connector", "create_record"):
                assert mock is not None, (
                    f"{pb['name']} step {step['name']!r}: connector steps must "
                    f"carry a mock_result (the mock run has no connector)"
                )
                for key in ("data", "status", "message", "operation"):
                    assert key in mock, (
                        f"{pb['name']} step {step['name']!r}: mock_result lacks "
                        f"{key!r} (the envelope downstream .data refs rely on)"
                    )
            elif step["type"] == "code_snippet":
                assert mock is not None and "code_output" in mock.get("data", {}), (
                    f"{pb['name']} step {step['name']!r}: snippet mock must "
                    f"carry data.code_output"
                )
            else:
                assert mock is None, (
                    f"{pb['name']} step {step['name']!r}: {step['type']} steps "
                    f"take no mock_result"
                )


def test_scenario_e_mock_payloads_validate_through_contract():
    """Every connector mock parses through its op's typed output model.

    Loads the connector's own models via the framework contract, the same path
    the framework uses for every connector repo.
    """
    models = load_operation_models(CONNECTOR_DIR)
    doc = yaml.safe_load(YAML_IN.read_text())
    violations, checked = check_mock_results(doc, {CONNECTOR: models})
    assert not violations, [str(v) for v in violations]
    connector_steps = sum(
        1 for pb in doc["playbooks"] for st in pb["steps"]
        if st["type"] == "connector" and st.get("connector") == CONNECTOR
    )
    assert checked == connector_steps and checked >= 15, (checked, connector_steps)
