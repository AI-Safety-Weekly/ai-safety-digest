"""Shadow continuation ledger, independent of the live Sunday fence.

Transitions are pure. A future adapter must read exact repository bytes, make
each transition with a non-forced CAS, and independently verify hosted evidence
before advancing it. This module cannot dispatch, write a ref or publish.
"""
from copy import deepcopy
import re

from . import dot_handoff as dot, dot_continuation as continuation


def _require(condition, message):
    if not condition:
        raise dot.Invalid(message)


def _hex(value, size):
    return isinstance(value, str) and re.fullmatch(rf'[0-9a-f]{{{size}}}', value) is not None


def _week(anchor):
    at = dot.utc(anchor)
    _require((at.weekday(), at.hour, at.minute, at.second, at.microsecond) == (6, 10, 17, 0, 0),
             'continuation must use the original Sunday anchor')
    y, w, _ = at.isocalendar()
    return f'{y}-W{w:02d}'


def initialize(anchor):
    """Use a separate persisted row for each edition, never the live fence."""
    return {'schema_version': 1, 'edition': _week(anchor), 'anchor': dot.utc(anchor).isoformat(),
            'revision': 0, 'sources': {}, 'pending': None, 'last_terminal': None}


def _check(row):
    dot.keys(row, {'schema_version', 'edition', 'anchor', 'revision', 'sources', 'pending',
                   'last_terminal'}, 'retry ledger')
    _require(type(row['schema_version']) is int and row['schema_version'] == 1
             and row['edition'] == _week(row['anchor'])
             and type(row['revision']) is int and row['revision'] >= 0
             and isinstance(row['sources'], dict), 'invalid retry ledger')
    for retry in row['sources'].values():
        dot.keys(retry, {'attempts', 'next_retry_at'}, 'source retry')
        _require(type(retry['attempts']) is int and retry['attempts'] > 0,
                 'invalid source retry')
        dot.utc(retry['next_retry_at'])
    if row['pending'] is not None:
        p = row['pending']
        dot.keys(p, {'intent', 'intent_sha256', 'request_commit'}, 'pending continuation')
        i = p['intent']
        dot.keys(i, {'edition', 'anchor', 'revision', 'source', 'bundle_sha256',
                     'checkpoint_sha256', 'base_commit'}, 'continuation intent')
        _require(i['edition'] == row['edition'] and i['anchor'] == row['anchor']
                 and i['source'] in row['sources']
                 and i['revision'] == row['revision'] - (p['request_commit'] is not None)
                 and _hex(i['bundle_sha256'], 64) and _hex(i['checkpoint_sha256'], 64)
                 and _hex(i['base_commit'], 40) and dot.digest(i) == p['intent_sha256']
                 and (p['request_commit'] is None or _hex(p['request_commit'], 40)),
                 'continuation intent mismatch')
    return row


def reserve(row, bundle, results, checkpoint, *, source, base_commit, now):
    """Recompute work and reserve exactly one due source in verified input.

    Persist using CAS before constructing a dispatch request. Recover a retry
    from stored intent and original base, not from a new invocation identity.
    """
    _check(row)
    _require(row['pending'] is None, 'a pending operation must be reconciled first')
    _require(_hex(base_commit, 40), 'exact repository base required')
    _require(dot.utc(now) >= dot.utc(row['anchor']), 'continuation cannot start before anchor')
    work = continuation.plan(bundle, results, checkpoint, now=now, previous_retry=row['sources'])
    _require(work['edition'] == row['edition']
             and dot.utc(bundle['collection']['window_end']) == dot.utc(row['anchor']),
             'continuation cannot change the edition window')
    _require(source in work['collection_due'], 'source is not due for retry')
    updated = deepcopy(row)
    updated['revision'] += 1
    retry_at = checkpoint['parts'].get(source, {}).get('retry_at')
    updated['sources'][source] = continuation.reserve_retry(
        row['sources'].get(source, {}).get('attempts', 0), now=now, service_retry_at=retry_at)
    intent = {'edition': row['edition'], 'anchor': row['anchor'], 'revision': updated['revision'],
              'source': source, 'bundle_sha256': work['bundle_sha256'],
              'checkpoint_sha256': work['checkpoint_sha256'], 'base_commit': base_commit}
    updated['pending'] = {'intent': intent, 'intent_sha256': dot.digest(intent),
                          'request_commit': None}
    return _check(updated)


def bind(row, *, intent_sha256, request_commit):
    """Bind to an *observed* immutable request commit, not a scheduled run or guess."""
    _check(row)
    p = row['pending']
    _require(p is not None and p['intent_sha256'] == intent_sha256
             and _hex(request_commit, 40), 'request does not bind to this reservation')
    if p['request_commit'] == request_commit:
        return deepcopy(row)
    _require(p['request_commit'] is None, 'cannot replace a bound request')
    updated = deepcopy(row)
    updated['revision'] += 1
    updated['pending']['request_commit'] = request_commit
    return _check(updated)


def finish(row, *, intent_sha256, request_commit, run_id, attempt, conclusion,
           evidence_sha256):
    """Acknowledge exact terminal evidence already verified by the future adapter.

    Success means the hosted job ended successfully, not that collection was
    complete. Inspect the next validated checkpoint to decide remaining work.
    An unknown or in-progress job never clears the pending fence.
    """
    _check(row)
    p = row['pending']
    _require(p is not None and p['intent_sha256'] == intent_sha256
             and p['request_commit'] is not None and p['request_commit'] == request_commit,
             'terminal evidence describes another request')
    _require(type(run_id) is int and run_id > 0 and type(attempt) is int and attempt > 0
             and conclusion in {'success', 'failure', 'cancelled', 'timed_out'}
             and _hex(evidence_sha256, 64), 'verified terminal evidence required')
    updated = deepcopy(row)
    updated['revision'] += 1
    updated['last_terminal'] = {'intent_sha256': intent_sha256,
                                'request_commit': request_commit, 'run_id': run_id,
                                'attempt': attempt, 'conclusion': conclusion,
                                'evidence_sha256': evidence_sha256}
    updated['pending'] = None
    return _check(updated)
