from copy import deepcopy
from datetime import timedelta
import json

import pytest

from safety_digest import dot_editorial_retry as editor, dot_handoff as dot, source_contract
from test_dot_handoff import completed, paper, root
from test_dot_interim import ANCHOR, fixture


def shard_hash(items):
    return dot.bytehash(dot.canonical(items) + b'\n')


def editorial(root):
    bundle, result = fixture(root)
    bundle['collection']['checkpoint_binding'] = {'anchor': ANCHOR.isoformat()}
    # Like W49, all sources finished; the remaining work is editorial only.
    parts = dict.fromkeys(('arxiv', 'hn', 'lab:official'), {'complete': True, 'papers': []})
    bundle['collection']['source_contract'] = source_contract.coverage(bundle['files'], parts)
    bundle = dot.seal({k: v for k, v in bundle.items() if k != 'bundle_sha256'})
    result['bundle_sha256'] = bundle['bundle_sha256']
    cp = {'schema_version': 1, 'binding': bundle['collection']['checkpoint_binding'],
          'parts': parts}
    cp['sha256'] = dot.digest(cp)
    return bundle, result, cp


def test_editorial_retry_reduces_backlog_without_source_job(root):
    bundle, previous, cp = editorial(root)
    args = {'edition': '2026-W40', 'revision': 5,
            'now': (ANCHOR + timedelta(days=1)).isoformat()}
    ident = paper(2).dedupe_key
    pending = editor.reserve(bundle, previous, cp, candidate_ids=[ident], **args)
    restarted = json.loads(json.dumps(pending))
    decision = next(d for d in completed(bundle, 'off_topic')['decisions'] if d['id'] == ident)
    initial = deepcopy(previous)
    results, counts = editor.finish(restarted, bundle, previous, cp, [decision],
                                    readback_sha256=shard_hash([decision]), **args)
    assert counts == {'collected': 2, 'reviewed': 2, 'pending_review': 0, 'listed': 1}
    assert previous == initial
    assert results['decisions'][0] == initial['decisions'][0]
    with pytest.raises(dot.Invalid, match='does not match current checkpoint'):
        editor.finish(restarted, bundle, previous, cp, [decision],
                      readback_sha256=shard_hash([decision]), **dict(args, revision=6))
    with pytest.raises(dot.Invalid, match='unresolved candidate IDs'):
        editor.reserve(bundle, results, cp, candidate_ids=[ident], **dict(args, revision=6))
    with pytest.raises(dot.Invalid, match='editorial shard required'):
        editor.finish(restarted, bundle, previous, cp, [decision],
                      readback_sha256='a' * 64, **args)


def test_editorial_retry_rejects_changes_to_already_reviewed_ids_and_forged_evidence(root):
    bundle, previous, cp = editorial(root)
    args = {'edition': '2026-W40', 'revision': 3, 'now': ANCHOR.isoformat()}
    pending = editor.reserve(bundle, previous, cp, candidate_ids=[paper(2).dedupe_key], **args)
    decisions = completed(bundle, 'off_topic')['decisions']
    with pytest.raises(dot.Invalid, match='unreserved'):
        editor.finish(pending, bundle, previous, cp, decisions,
                      readback_sha256=shard_hash(decisions), **args)
    change = deepcopy(next(d for d in decisions if d['id'] == paper(2).dedupe_key))
    change['evidence'][0]['quote'] = 'This passage is not in the frozen candidate.'
    with pytest.raises(dot.Invalid, match='must occur verbatim'):
        editor.finish(pending, bundle, previous, cp, [change],
                      readback_sha256=shard_hash([change]), **args)
