"""Compute precise retry work from a verified checkpoint; never dispatch jobs."""
from datetime import timedelta

from . import dot_handoff as dot, dot_interim


def plan(bundle, results, checkpoint, *, now, previous_retry=None):
    """Resume only missing work and bind backoff to this source snapshot.

    The coordinator must verify immutable artifact/request provenance, actually
    claim the week through CAS, and persist the returned retry book before
    dispatch. Calling this function does not grant that authority.
    """
    bulletin = dot_interim.prepare(bundle, results)
    dot.keys(checkpoint, {'schema_version', 'binding', 'parts', 'sha256'}, 'collection checkpoint')
    actual = dot.digest({k: v for k, v in checkpoint.items() if k != 'sha256'})
    if (checkpoint['schema_version'] != 1 or checkpoint['sha256'] != actual
            or not bundle['collection'].get('checkpoint_binding')
            or checkpoint['binding'] != bundle['collection']['checkpoint_binding']):
        raise dot.Invalid('continuation checkpoint hash or frozen binding mismatch')
    now = dot.utc(now)
    previous_retry = previous_retry or {}
    required = bulletin['source_coverage']['primary_parts']
    due, deferred, blocked = [], {}, {}
    for source, reported in required.items():
        part = checkpoint['parts'].get(source, {})
        if part.get('complete') is True:
            if reported['status'] != 'complete':
                raise dot.Invalid('coverage and checkpoint disagree on a completed source')
            continue
        if reported['status'] == 'complete':
            raise dot.Invalid('coverage claims completion without checkpoint evidence')
        # Never guess that a denial or provenance/validation failure is transient.
        events = part.get('events', [])
        failures = {event.get('kind') for event in events
                    if event.get('kind') not in {'retry', 'deferred', 'pending', 'terminal_failure'}}
        exceptions = {event['exception_type'] for event in events if 'exception_type' in event}
        terminal = [event for event in events if event.get('kind') == 'terminal_failure']
        transient = {'Timeout', 'ReadTimeout', 'ConnectTimeout', 'ConnectionError',
                     'TimeoutError', 'ConnectionResetError'}
        if failures or (terminal and (not exceptions or not exceptions <= transient)):
            blocked[source] = 'unclassified terminal failure; inspect the hosted diagnostic'
            continue
        retry = previous_retry.get(source, {})
        service = part.get('retry_at')
        floor = retry.get('next_retry_at')
        not_before = max((dot.utc(t) for t in (service, floor) if t), default=now)
        if not_before > now:
            deferred[source] = not_before.isoformat()
        else:
            due.append(source)
    return {'edition': bulletin['edition'], 'bundle_sha256': bundle['bundle_sha256'],
            'checkpoint_sha256': actual, 'collection_due': due, 'collection_deferred': deferred,
            'collection_blocked': blocked,
            'editorial_due': [row['id'] for row in results['decisions'] if row['status'] == 'unresolved']}


def reserve_retry(previous_attempts, *, now, service_retry_at=None):
    """Book a retry durably before dispatch, capped at six hours between attempts."""
    if type(previous_attempts) is not int or previous_attempts < 0:
        raise dot.Invalid('invalid retry attempt count')
    now = dot.utc(now)
    delay = timedelta(minutes=min(5 * (2 ** min(previous_attempts, 7)), 360))
    next_at = max(now + delay, dot.utc(service_retry_at)) if service_retry_at else now + delay
    return {'attempts': previous_attempts + 1, 'next_retry_at': next_at.isoformat()}
