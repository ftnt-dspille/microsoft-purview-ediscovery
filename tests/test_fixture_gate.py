"""Gate: every operation in info.json is typed, live-captured and tested.

For each operation declared in info.json this requires:
  1. an entry in typed/microsoft_purview_ediscovery.py OPERATION_MODELS;
  2. a live fixture fixtures/live/<operation>.json, or a documented exception
     in DOCUMENTED_EXCEPTIONS (destructive or unsafe-to-capture operations);
  3. the operation named in at least one test module (this file excluded).

Failures list every missing item so one run shows the whole gap.
"""

from __future__ import annotations

import base64
import ipaddress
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


# -- leak patterns: raw fixture text and base64-decoded text -------------------------

B64_TOKEN = re.compile(r"[A-Za-z0-9_+/=-]{20,}")
ANY_GUID = re.compile(r"\b[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\b")
PLACEHOLDER_GUID = re.compile(r"00000000-0000-0000-0000-0000000000[0-9a-fA-F]{2}")
UPN_DOMAIN = re.compile(r"(?<![\w.%+-])[A-Za-z0-9._%+-]+@((?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,})")
RESERVED_DOMAINS = ('example.com', 'example.org', 'example.net')
RESERVED_SUFFIXES = ('.test', '.example', '.invalid')
IPV4 = re.compile(r"(?<![\w.])\d{1,3}(?:\.\d{1,3}){3}(?![\w.])")
DOC_NETWORKS = tuple(ipaddress.ip_network(n) for n in ('192.0.2.0/24', '198.51.100.0/24', '203.0.113.0/24'))
CAPTURE_DATE = re.compile(
    r'(?<!\d)202[5-7]-\d{2}-\d{2}(?!\d)|(?<!\d)202[5-7](?:0[1-9]|1[0-2])(?:0[1-9]|[12]\d|3[01])(?!\d)')


def _outside_doc_networks(raw):
    try:
        ip = ipaddress.ip_address(raw)
    except ValueError:
        return False
    return not any(ip in net for net in DOC_NETWORKS)


def leak_labels(text):
    """Leak classes present in text: onmicrosoft.com, tenant or case GUIDs (all-zero
    placeholders allowed), UPN domains that are not reserved, IPv4 outside the RFC 5737
    documentation blocks, and 2025-2027 capture dates."""
    labels = set()
    if re.search(r'onmicrosoft\.com', text, re.IGNORECASE):
        labels.add('onmicrosoft.com')
    if any(not PLACEHOLDER_GUID.fullmatch(g) for g in ANY_GUID.findall(text)):
        labels.add('GUID')
    for match in UPN_DOMAIN.finditer(text):
        domain = match.group(1).lower()
        if not (domain.startswith('odata.') or domain in RESERVED_DOMAINS or domain.endswith(RESERVED_SUFFIXES)):
            labels.add('UPN domain')
    if any(_outside_doc_networks(raw) for raw in IPV4.findall(text)):
        labels.add('IP address')
    if CAPTURE_DATE.search(text):
        labels.add('capture date')
    return labels


def base64_views(text):
    """UTF-8 text of every base64 token, decoded with the standard and the url-safe alphabet."""
    for token in B64_TOKEN.findall(text):
        core = token.rstrip('=')
        if len(core) % 4 == 1:
            continue
        padded = core + '=' * (-len(core) % 4)
        for decode in (lambda s: base64.b64decode(s, validate=True), base64.urlsafe_b64decode):
            try:
                yield decode(padded).decode('utf-8')
            except ValueError:  # binascii.Error and UnicodeDecodeError are both ValueError
                continue


def test_live_fixtures_have_no_leak_in_raw_or_base64_decoded_text():
    problems = []
    for path in sorted(FIXTURES.rglob('*.json')):
        text = path.read_text()
        problems += ['%s: %s' % (path.name, label) for label in sorted(leak_labels(text))]
        for view in base64_views(text):
            problems += ['%s: %s inside a base64 blob' % (path.name, label) for label in sorted(leak_labels(view))]
    assert not problems, '\n'.join(problems)


def test_leak_check_sees_through_base64():
    plain = b'From: alice@contoso.onmicrosoft.com\nTenant: 5b1f0c2e-8d4a-4f6b-9c1e-2a7d3e4f5a6b\nClient: 203.0.114.7'
    for blob in (base64.b64encode(plain).decode(), base64.urlsafe_b64encode(plain).decode()):
        found = set()
        for view in base64_views(json.dumps({'fileContent': blob})):
            found |= leak_labels(view)
        assert {'onmicrosoft.com', 'GUID', 'IP address'} <= found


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
