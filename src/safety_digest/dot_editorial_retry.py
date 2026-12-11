"""Persistable reservations for bounded review of an unchanged frozen bundle.

The coordinator must CAS the reservation and the advanced checkpoint against the
same live revision. This module has no I/O, cannot clear hosted source work,
and does not acknowledge a publication or advance seen state.
"""
from copy import deepcopy
import re

from . import dot_continuation as continuation, dot_handoff as dot, dot_interim


def reserve(bundle, results, checkpoint, *, edition, revision, candidate_ids, now):
    """Bind an ordered, bounded set of unresolved IDs to verified checkpoint bytes."""
    planned = continuation.plan(bundle, results, checkpoint, now=now)
    if (edition != planned['edition'] or type(revision) is not int or revision < 0
            or dot.utc(now) < dot.utc(bundle['run_at'])):
        raise dot.Invalid('invalid editorial continuation edition or revision')
    eligible = set(planned['editorial_due'])
    if (not isinstance(candidate_ids, list) or not 1 <= len(candidate_ids) <= 50
            or any(not isinstance(i, str) or i not in eligible for i in candidate_ids)
            or len(set(candidate_ids)) != len(candidate_ids)):
        raise dot.Invalid('only a bounded, distinct set of unresolved candidate IDs may be reserved')
    intent = {'schema_version': 1, 'edition': edition, 'revision': revision,
              'bundle_sha256': planned['bundle_sha256'],
              'checkpoint_sha256': planned['checkpoint_sha256'],
              'results_sha256': dot.digest(results), 'candidate_ids': candidate_ids.copy()}
    return {'intent': intent, 'intent_sha256': dot.digest(intent)}


def finish(reservation, bundle, previous, checkpoint, reviewed, *,
           edition, revision, now, readback_sha256):
    """Accept only read-back review decisions for this exact still-current reservation.

    The caller must bind readback_sha256 to the actual immutable shard file
    written with dot.write_json, and then CAS the accepted checkpoint. A re-enrichment or different base
    is a new review context, not authority to reuse this reservation.
    """
    dot.keys(reservation, {'intent', 'intent_sha256'}, 'editorial reservation')
    intent = reservation['intent']
    if not isinstance(intent, dict):
        raise dot.Invalid('invalid editorial reservation intent')
    exact = reserve(bundle, previous, checkpoint, edition=edition, revision=revision,
                    candidate_ids=intent.get('candidate_ids'), now=now)
    if reservation != exact:
        raise dot.Invalid('editorial reservation does not match current checkpoint')
    if (not isinstance(reviewed, list) or not reviewed
            or not isinstance(readback_sha256, str)
            or not re.fullmatch(r'[0-9a-f]{64}', readback_sha256)
            or dot.bytehash(dot.canonical(reviewed) + b'\n') != readback_sha256):
        raise dot.Invalid('verified nonempty editorial shard required')
    expected = set(intent['candidate_ids'])
    updates = {}
    for decision in reviewed:
        if not isinstance(decision, dict):
            raise dot.Invalid('invalid editorial decision')
        ident = decision.get('id')
        if (not isinstance(ident, str) or ident not in expected or ident in updates
                or decision.get('status') != 'complete'):
            raise dot.Invalid('editorial shard includes an unreserved or incomplete decision')
        updates[ident] = deepcopy(decision)
    candidate = deepcopy(previous)
    candidate['decisions'] = [updates.get(d['id'], d) for d in candidate['decisions']]
    bulletin = dot_interim.prepare(bundle, candidate)
    return candidate, bulletin['counts']
