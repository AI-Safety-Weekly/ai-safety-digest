from copy import deepcopy
from datetime import timedelta
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import dot_late_evidence_preview as late
from safety_digest import dot_handoff as dot, dot_interim
from test_dot_interim import ANCHOR, fixture
from test_dot_handoff import BODY, root

def setup(root):
    b, r = fixture(root)
    b['collection']['checkpoint_binding'] = {'anchor': ANCHOR.isoformat()}
    b = dot.seal({k:v for k,v in b.items() if k != 'bundle_sha256'})
    r['bundle_sha256'] = b['bundle_sha256']
    cp = dict(schema_version=1, binding=b['collection']['checkpoint_binding'],
              parts={'arxiv': {'complete':True}})
    cp['sha256'] = dot.digest(cp)
    due = next(x['id'] for x in r['decisions'] if x['status'] == 'unresolved')
    candidate = next(c for c in b['candidates'] if c['id'] == due)
    evidence = 'Original publication date and stable publication identity.'
    now = (ANCHOR + timedelta(days=18)).isoformat()
    proof = dict(verified=True, url=candidate['paper']['url'],
                 paper_sha256=dot.digest(candidate['paper']),
                 evidence_text=evidence, evidence_sha256=dot.bytehash(evidence.encode()),
                 date_quote='Original publication date', identity_quote='stable publication identity',
                 identity_basis='identical source', date_basis='first posting',
                 kind='new', checked_at=now, published_at=(ANCHOR - timedelta(days=1)).isoformat())
    return b,r,cp,due,proof,now


def test_preview_accepts_late_evidence_without_changing_week_or_prior_result(root):
    b,r,cp,due,proof,now = setup(root)
    checkpoint = dot.canonical(cp)
    old_before = deepcopy(b)
    result_before = deepcopy(r)
    fetch = []
    def fake(url):
        fetch.append(url)
        return BODY
    advanced, results = late.prepare(b,r,cp,{due:proof},[due],now=now,fetch=fake)
    assert len(fetch) == 1
    assert advanced['parent_bundle_sha256'] == b['bundle_sha256']
    assert advanced['run_at'] == b['run_at']
    assert advanced['collection']['primary_review'][due] == proof
    assert dot.canonical(cp) == checkpoint
    assert b == old_before and r == result_before
    old_complete = next(x for x in r['decisions'] if x['status']=='complete')
    assert old_complete in results['decisions']
    assert dot_interim.prepare(b,r)['items'] == dot_interim.prepare(advanced,results)['items']
    assert next(x for x in results['decisions'] if x['id']==due)['status'] == 'unresolved'
    with pytest.raises(dot.Invalid):
        dot.validate_for_publication(advanced, results)


def test_reject_verified_item_and_outside_window_and_hash_mismatch(root):
    b,r,cp,due,proof,now = setup(root)
    reviewed = next(x['id'] for x in r['decisions'] if x['status']=='complete')
    badcp = dict(cp,sha256='0'*64)
    def never(url):
        pytest.fail('invalid request performed network I/O')
    with pytest.raises(dot.Invalid,match='unresolved'):
        late.prepare(b,r,cp,{},[reviewed],now=now,fetch=never)
    with pytest.raises(dot.Invalid,match='outside the frozen window'):
        late.prepare(b,r,cp,{due:dict(proof,published_at=now)},[due],now=now,fetch=never)
    with pytest.raises(dot.Invalid,match='frozen paper'):
        late.prepare(b,r,cp,{due:dict(proof,paper_sha256='0'*64)},[due],now=now,fetch=never)
    with pytest.raises(dot.Invalid,match='checkpoint'):
        late.prepare(b,r,badcp,{due:proof},[due],now=now,fetch=never)
    with pytest.raises(dot.Invalid,match='dated and verified'):
        late.prepare(b,r,cp,{},[due],now=now,fetch=never)


def test_older_edition_cannot_displace_newer_homepage_in_preview(tmp_path):
    # Reuses exact production receipt verification, not just a status flag.
    from dot_interim_receipt import verify
    name='interim-publication-receipt-2026-W40.json'
    expected=dict(schema_version=2,edition='2026-W40',status='interim',current_edition='2026-W41',
                  protected_homepage_sha256='1'*64, content_commit='2'*40,request_id='99',
                  bundle_sha256='3'*64,results_sha256='4'*64,output={
                  'index.html':dot.bytehash(b'candidate homepage'),
                  'digest-2026-W40/index.html':'0'*64,'interim-coverage-2026-W40.json':'0'*64,
                  'interim/index.html':'0'*64})
    with pytest.raises(dot.Invalid,match='verified newer homepage'):
        verify('2026-W40',expected=expected,
               fetch=lambda p: dot.canonical(expected) if p==name else b'candidate homepage')


def test_missing_body_keeps_exact_original_attempt_not_another_version(root):
    b,r,cp,due,proof,now = setup(root)
    called=[]
    def unavailable(url):
        called.append(url)
        return ''
    got, _ = late.prepare(b,r,cp,{due:proof},[due],now=now,fetch=unavailable)
    candidate=next(c for c in got['candidates'] if c['id']==due)
    assert len(called) == 1 and called[0].endswith('v1')
    assert candidate['body']['status'] == 'unavailable'
    assert candidate['body']['url'] == called[0]
    assert next(x for x in got['collection']['enrichment_records'] if x['id']==due)['url'] == called[0]
