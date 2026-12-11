"""Rehearse duplicate scheduler wakes without sending requests to Actions."""
from copy import deepcopy
from datetime import timedelta
import json

import pytest

from safety_digest import dot_handoff as dot, dot_retry_ledger as ledger
import test_dot_handoff
from test_dot_interim import ANCHOR, fixture

root = test_dot_handoff.root

BASE = '1' * 40
REQUEST = '2' * 40
EVIDENCE = '3' * 64


def evidence(root):
    b, r = fixture(root)
    b['collection']['checkpoint_binding'] = {'anchor': ANCHOR.isoformat()}
    b = dot.seal({k: v for k, v in b.items() if k != 'bundle_sha256'})
    r['bundle_sha256'] = b['bundle_sha256']
    cp = {'schema_version': 1, 'binding': b['collection']['checkpoint_binding'],
          'parts': {'arxiv': {'complete': True}, 'hn': {'complete': False}}}
    cp['sha256'] = dot.digest(cp)
    return b, r, cp


def reserve(row, data, *, now=ANCHOR, source='hn'):
    return ledger.reserve(row, *data, now=now.isoformat(), source=source, base_commit=BASE)


def finish(row, reservation, **kwargs):
    return ledger.finish(row, **{'intent_sha256': reservation['intent_sha256'],
                                 'request_commit': REQUEST, 'run_id': 5, 'attempt': 1,
                                 'conclusion': 'success', 'evidence_sha256': EVIDENCE, **kwargs})


def test_crashes_before_request_and_before_run_visibility_leave_one_reservation(root):
    data = evidence(root)
    initial = ledger.initialize(ANCHOR.isoformat())
    first = reserve(initial, data)
    duplicate = reserve(deepcopy(initial), data)
    # Two siblings can prepare the same transition, but only one wins the
    # repository CAS. Reconstruct the winner from persisted bytes after restart.
    assert duplicate == first and initial['pending'] is None
    row = json.loads(json.dumps(first))
    p = row['pending']
    assert p['request_commit'] is None
    with pytest.raises(dot.Invalid, match='pending operation'):
        reserve(row, data, now=ANCHOR + timedelta(days=3), source='lab:official')
    with pytest.raises(dot.Invalid, match='another request'):
        finish(row, p)
    row = ledger.bind(row, intent_sha256=p['intent_sha256'], request_commit=REQUEST)
    restarted = json.loads(json.dumps(row))
    assert ledger.bind(restarted, intent_sha256=p['intent_sha256'], request_commit=REQUEST) == row
    with pytest.raises(dot.Invalid, match='replace'):
        ledger.bind(restarted, intent_sha256=p['intent_sha256'], request_commit='a' * 40)
    with pytest.raises(dot.Invalid, match='terminal evidence required'):
        finish(restarted, p, conclusion='waiting')
    with pytest.raises(dot.Invalid, match='another request'):
        finish(restarted, p, request_commit='a' * 40)
    ack = finish(restarted, p)
    assert ack['pending'] is None and ack['last_terminal']['conclusion'] == 'success'
    assert restarted['pending']['request_commit'] == REQUEST
    # A successful run may leave a source incomplete. The verified checkpoint,
    # not the outcome label, governs retry, subject to the stored backoff.
    with pytest.raises(dot.Invalid, match='not due'):
        reserve(ack, data, now=ANCHOR + timedelta(minutes=4))
    retry = reserve(ack, data, now=ANCHOR + timedelta(minutes=5))
    assert retry['pending']['intent_sha256'] != p['intent_sha256']
    assert retry['sources']['hn']['attempts'] == 2
    assert list(retry['sources']) == ['hn']


def test_old_pending_week_does_not_block_new_week_or_let_it_adopt_old_evidence(root):
    data = evidence(root)
    old_week = reserve(ledger.initialize(ANCHOR.isoformat()), data)
    next_sunday = ANCHOR + timedelta(days=7)
    new_week = ledger.initialize(next_sunday.isoformat())
    assert new_week['edition'] == '2026-W41' and new_week['pending'] is None
    with pytest.raises(dot.Invalid, match='edition window'):
        reserve(new_week, data, now=next_sunday)
    with pytest.raises(dot.Invalid, match='not due'):
        reserve(ledger.initialize(ANCHOR.isoformat()), data, source='arxiv')
    changed = deepcopy(old_week)
    changed['pending']['intent']['base_commit'] = 'f' * 40
    with pytest.raises(dot.Invalid, match='intent mismatch'):
        ledger.bind(changed, intent_sha256=old_week['pending']['intent_sha256'],
                    request_commit=REQUEST)
