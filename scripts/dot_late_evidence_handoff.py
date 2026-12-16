"""Deterministic consumer contract for a late-evidence rehearsal, not deployment.

Source run and Pages receipt must already be authenticated by the caller. This
module does not grant write authority or accept a synthetic hosted receipt.
"""
import json
import re

import dot_late_evidence_preview as late
from safety_digest import dot_handoff as dot, dot_interim


def identity(edition, source, page, bundle, results, raw_checkpoint):
    """Bind the current Pages snapshot and authenticated original source separately.

    The caller resolves the original bundle from the frozen source archive,
    then deterministically replays each late delta to obtain bundle/results.
    The original source may therefore differ from the current Pages bundle.
    Preserve the wire format so already published deltas remain replayable.
    """
    if not re.fullmatch(r'\d{4}-W\d{2}', edition):
        raise dot.Invalid('invalid late handoff edition')
    if (page.get('edition') != edition or
            page.get('bundle_sha256') != bundle['bundle_sha256'] or
            page.get('results_sha256') != dot.digest(results) or
            not re.fullmatch('[0-9a-f]{40}', page.get('content_commit', '')) or
            not str(page.get('request_id', '')).isdigit()):
        raise dot.Invalid('late handoff needs the exact verified Pages baseline')
    ref = source.get('bundle', {})
    if (not re.fullmatch('[0-9a-f]{64}', ref.get('bundle_sha256', '')) or
            type(ref.get('artifact_run_id')) is not int or ref['artifact_run_id'] < 1 or
            type(source.get('artifact_id')) is not int or source['artifact_id'] < 1 or
            not re.fullmatch('[0-9a-f]{40}', source.get('request_commit', '')) or
            not re.fullmatch('[0-9a-f]{64}', source.get('archive_sha256', ''))):
        raise dot.Invalid('late handoff needs the exact source archive and request')
    return dict(edition=edition, source_spec_sha256=dot.digest(source),
                pages_receipt_sha256=dot.digest(page), pages_commit=page['content_commit'],
                source_bundle=bundle['bundle_sha256'], base_results=dot.digest(results),
                checkpoint_file_sha256=dot.bytehash(raw_checkpoint), window_end=bundle['run_at'])


def receipt(baseline, request, enriched, rebased):
    return dict(schema_version=1, kind='late_evidence_rehearsal_only', published=False,
                baseline=baseline, request_sha256=dot.digest(request),
                preview_bundle=enriched['bundle_sha256'], preview_results=dot.digest(rebased))


def verify_projection(baseline, request, packet, bundle, base, raw_checkpoint, enriched,
                      rebased, reviewed, *, expected_pages_receipt_sha256):
    """Replay the typed delta and allow only explicit decisions on named holds.

    Network and deletion/commit/Pages commands must remain outside this pure
    function. A caller must verify the actual artifact/run and the current
    served receipt, not use untrusted metadata from the artifact itself.
    """
    if baseline['pages_receipt_sha256'] != expected_pages_receipt_sha256:
        raise dot.Invalid('stale or foreign interim receipt')
    if (baseline['source_bundle'] != bundle['bundle_sha256']
            or baseline['base_results'] != dot.digest(base)
            or baseline['checkpoint_file_sha256'] != dot.bytehash(raw_checkpoint)
            or baseline['window_end'] != bundle['run_at']):
        raise dot.Invalid('late bundle, results, or checkpoint no longer match the baseline')
    checkpoint = json.loads(raw_checkpoint, object_pairs_hook=dot._pairs)
    if set(request) !=  {'now', 'primary_reviews', 'deep_read_ids'}:
        raise dot.Invalid('invalid late handoff request shape')
    if packet != receipt(baseline, request, enriched, rebased):
        raise dot.Invalid('late handoff receipt mismatch')
    dot.validate_bundle(enriched)
    targets = set(request['deep_read_ids'])
    touched = targets | set(request['primary_reviews'])
    bodies = {c['body']['url']: c['body']['text'] for c in enriched['candidates']
              if c['id'] in targets}
    derived, expected = late.prepare(bundle, base, checkpoint, request['primary_reviews'],
                                     request['deep_read_ids'], now=request['now'],
                                     fetch=lambda url: bodies.get(url, ''))
    if derived != enriched or expected != rebased:
        raise dot.Invalid('late bundle does not match bounded deterministic replay')
    old = dot.validate_results(enriched, rebased)
    new = dot.validate_results(enriched, reviewed, require_listed_proofs=True)
    changed = {i for i in old if old[i] != new[i]}
    if (not changed or not changed <= touched or
            any(old[i]['status'] != 'unresolved' or new[i]['status'] != 'complete'
                for i in changed)):
        raise dot.Invalid('late decision must finalize only explicitly staged holds')
    before = dot_interim.prepare(bundle, base)
    after = dot_interim.prepare(enriched, reviewed)
    previous_items = {i['id']:i for i in before['items']}
    new_items = {i['id']:i for i in after['items']}
    if (after['edition'] != baseline['edition']
            or any(new_items.get(ident) != item for ident, item in previous_items.items()) or
            after['counts']['reviewed'] <= before['counts']['reviewed']):
        raise dot.Invalid('late decision must advance without removing prior picks')
    return after
