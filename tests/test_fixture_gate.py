"""Gate: every operation in info.json is typed, live-captured and tested.

For each operation declared in info.json this requires:
  1. an entry in typed/microsoft_purview_ediscovery.py OPERATION_MODELS;
  2. a live fixture fixtures/live/<operation>.json, or a documented exception
     in DOCUMENTED_EXCEPTIONS (destructive or unsafe-to-capture operations);
  3. the operation named in at least one test module (this file excluded).

Failures list every missing item so one run shows the whole gap.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from conftest import CONNECTOR_DIR

from typed.microsoft_purview_ediscovery import OPERATION_MODELS

FIXTURES = CONNECTOR_DIR / 'fixtures' / 'live'
TESTS = CONNECTOR_DIR / 'tests'

# Operation -> reason it has no live fixture. Keep empty unless an operation
# truly cannot be captured; every entry needs a sentence of justification.
DOCUMENTED_EXCEPTIONS: dict[str, str] = {
    'purge_data': (
        'Destructive. The live run seeded one probe message and built a search '
        'scoped to its mailbox; the estimate reported two items (indexed 1, '
        'unindexed 1) instead of exactly one, so the purge was refused and not '
        'run. See fixtures/live/README.md.'),
}


def _declared_operations() -> list[str]:
    info = json.loads((CONNECTOR_DIR / 'info.json').read_text())
    return [op['operation'] for op in info['operations']]


def _named_in_tests(name: str) -> bool:
    pattern = re.compile(r'\b' + re.escape(name) + r'\b')
    for path in sorted(TESTS.glob('test_*.py')):
        if path.name == 'test_fixture_gate.py':
            continue
        if pattern.search(path.read_text()):
            return True
    return False


def test_every_operation_has_an_operation_model_fixture_and_a_test():
    missing_models, missing_fixtures, missing_tests = [], [], []
    for name in _declared_operations():
        if name not in OPERATION_MODELS:
            missing_models.append(name)
        if name not in DOCUMENTED_EXCEPTIONS and not (FIXTURES / (name + '.json')).is_file():
            missing_fixtures.append(name)
        if not _named_in_tests(name):
            missing_tests.append(name)
    problems = []
    if missing_models:
        problems.append('no OPERATION_MODELS entry: ' + ', '.join(missing_models))
    if missing_fixtures:
        problems.append('no fixtures/live fixture or documented exception: '
                        + ', '.join(missing_fixtures))
    if missing_tests:
        problems.append('not named in any test: ' + ', '.join(missing_tests))
    assert not problems, '\n'.join(problems)


def test_documented_exceptions_are_real_operations_with_a_reason():
    declared = set(_declared_operations())
    for name, reason in DOCUMENTED_EXCEPTIONS.items():
        assert name in declared, 'exception for an unknown operation: ' + name
        assert reason.strip(), 'exception without a reason: ' + name


def test_error_mocks_exist_for_each_error_class_captured():
    errors = FIXTURES / 'errors'
    assert errors.is_dir(), 'fixtures/live/errors/ is missing'
    classes = set()
    for path in errors.glob('*.json'):
        classes.add(json.loads(path.read_text())['error_class'])
    assert {'not_found', 'bad_input'} <= classes, 'error classes present: %s' % sorted(classes)


def test_live_fixtures_are_sanitized():
    """No tenant GUIDs, real mail addresses, lab hosts or capture dates."""
    guid = re.compile(r'\b(?!00000000-0000-0000-0000-)[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b')
    email = re.compile(r'[A-Za-z0-9._%+-]+@(?!odata\.)(?!example\.test\b)[A-Za-z0-9.-]+\.[A-Za-z]{2,}')
    stamp = re.compile(r'\b(?!2000-01-01T00:00:00Z)\d{4}-\d{2}-\d{2}T\d{2}:\d{2}')
    offenders = []
    for path in sorted(FIXTURES.rglob('*.json')):
        text = path.read_text()
        for label, pattern in (('guid', guid), ('email', email), ('timestamp', stamp)):
            if pattern.search(text):
                offenders.append('%s (%s)' % (path.relative_to(CONNECTOR_DIR), label))
    assert not offenders, 'unsanitized fixtures: ' + ', '.join(offenders)


def test_fixtures_validate_against_their_operation_models():
    """Each success fixture's result parses with the operation's model."""
    failures = []
    for path in sorted(FIXTURES.glob('*.json')):
        record = json.loads(path.read_text())
        model = OPERATION_MODELS.get(record['operation'])
        if model is None:
            continue
        try:
            model.model_validate(record['result'])
        except Exception as error:  # pydantic ValidationError and friends
            failures.append('%s: %s' % (record['operation'], str(error).splitlines()[0]))
    assert not failures, '\n'.join(failures)
