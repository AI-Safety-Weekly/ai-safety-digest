"""Interim projections must not weaken the final publication gates."""
from datetime import datetime, timedelta, timezone

import pytest
import yaml

from safety_digest import dot_handoff as dot, dot_interim, source_contract as contract
from test_dot_handoff import BODY, completed, paper, root


ANCHOR = datetime(2026, 10, 4, 10, 17, tzinfo=timezone.utc)


def fixture(root, *, verify=True, enrich=True):
    (root / 'config/source_contract.yml').write_text(yaml.safe_dump(contract.CONFIG))
    (root / 'config/lab_sources.yml').write_text('sources: [{name: official}]\n')
    b = dot.make_bundle(root, [paper(1), paper(2)], ANCHOR, 7, {
        'complete': False, 'warnings': [],
        'window_start': (ANCHOR - timedelta(days=7)).isoformat(),
        'window_end': ANCHOR.isoformat(),
    })
    b['collection']['source_contract'] = contract.coverage(b['files'], {
        'arxiv': {'complete': True, 'papers': [1, 2]},
        'hn': {'complete': False, 'papers': []},
    })
    selected = paper(1).dedupe_key
    c = next(x for x in b['candidates'] if x['id'] == selected)
    evidence = 'Original publication timestamp and stable paper identity.'
    b['collection']['primary_review'] = {selected: {
        'verified': True, 'url': c['paper']['url'], 'paper_sha256': dot.digest(c['paper']),
        'evidence_text': evidence, 'evidence_sha256': dot.bytehash(evidence.encode()),
        'date_quote': 'Original publication timestamp', 'identity_quote': 'stable paper identity',
        'checked_at': ANCHOR.isoformat(), 'published_at': c['paper']['published'], 'kind': 'new',
        'identity_basis': 'Primary identifier', 'date_basis': 'First posting date',
    }} if verify else {}
    b = dot.seal({k: v for k, v in b.items() if k != 'bundle_sha256'})
    if enrich:
        b, _ = dot.enrich(b, dot.template(b), fetch=lambda _: BODY, requested_ids=[selected])
    r = completed(b, 'high')
    for i, d in enumerate(r['decisions']):
        if d['id'] != selected:
            r['decisions'][i] = dot.template(b)['decisions'][i]
        elif enrich:
            d['evidence'] = [{'source': 'full_text', 'quote': BODY}]
    return b, r


def test_render_only_verified_items_and_keep_full_gates(root):
    b, r = fixture(root)
    before = (root / 'state.db').read_bytes()
    interim = dot_interim.prepare(b, r)
    assert interim['edition'] == '2026-W40'
    assert interim['counts'] == {'collected': 2, 'reviewed': 1, 'pending_review': 1, 'listed': 1}
    assert interim['incomplete_source_parts'] == ['hn', 'lab:official']
    assert 'AI oversight study 1' in dot_interim.render(interim)
    assert 'AI oversight study 2' not in dot_interim.render(interim)
    with pytest.raises(dot.Invalid):
        dot.validate_for_publication(b, r)
    assert (root / 'state.db').read_bytes() == before


@pytest.mark.parametrize('verify,enrich,match', [
    (False, True, 'primary date/identity'), (True, False, 'deep-read attempt'),
])
def test_cannot_skip_item_verification(root, verify, enrich, match):
    b, r = fixture(root, verify=verify, enrich=enrich)
    with pytest.raises(dot.Invalid, match=match):
        dot_interim.prepare(b, r)


def test_status_only_has_no_fake_picks(root):
    b, _ = fixture(root)
    interim = dot_interim.prepare(b, dot.template(b))
    assert interim['counts']['pending_review'] == 2
    assert 'No picks have completed verification yet.' in dot_interim.render(interim)


def test_interim_renders_through_mkdocs(root, tmp_path):
    import subprocess
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
    from dot_interim_receipt import prepare, verify

    b, r = fixture(root)
    interim = dot_interim.prepare(b, r)
    edition = interim['edition']
    home = root / 'docs' / 'index.md'
    home.write_text('# Current edition\n')
    (root / 'docs' / f'digest-{edition}.md').write_text(dot_interim.render(interim))
    dot.write_json(root / 'docs' / f'interim-coverage-{edition}.json', interim)
    archive = root / 'docs' / 'interim' / 'index.md'
    archive.parent.mkdir()
    archive.write_text(f'# Interim editions\n\n- [{edition}](../digest-{edition}.md)\n')
    site = tmp_path / 'site'
    subprocess.run([sys.executable, '-m', 'mkdocs', 'build', '--strict', '--site-dir', str(site)],
                   cwd=root, check=True, capture_output=True)
    html = (site / f'digest-{edition}' / 'index.html').read_text()
    assert 'edition is incomplete' in html and 'AI oversight study 1' in html
    assert 'AI oversight study 2' not in html
    receipt = prepare(site, edition=edition, current_edition=edition, content_commit='1' * 40, request_id='interim-test',
                      bundle_sha256=b['bundle_sha256'], results_sha256=dot.digest(r))
    assert verify(edition, expected=receipt, fetch=lambda p: (site / p).read_bytes()) == receipt


def test_continuation_only_retries_open_work_and_respects_backoff(root):
    from safety_digest import dot_continuation as continuation

    b, r = fixture(root)
    b['collection']['checkpoint_binding'] = {'anchor': ANCHOR.isoformat()}
    b = dot.seal({k: v for k, v in b.items() if k != 'bundle_sha256'})
    r['bundle_sha256'] = b['bundle_sha256']
    retry = ANCHOR + timedelta(hours=3)
    cp = {'schema_version': 1, 'binding': b['collection']['checkpoint_binding'], 'parts': {
        'arxiv': {'complete': True},
        'hn': {'complete': False, 'retry_at': retry.isoformat(), 'events': [{'kind': 'deferred'}]},
    }}
    cp['sha256'] = dot.digest(cp)
    work = continuation.plan(b, r, cp, now=ANCHOR.isoformat())
    assert work['collection_due'] == ['lab:official']
    assert work['collection_deferred'] == {'hn': retry.isoformat()}
    assert work['editorial_due'] == [paper(2).dedupe_key]
    assert work['collection_blocked'] == {}
    assert continuation.reserve_retry(3, now=ANCHOR.isoformat(), service_retry_at=retry.isoformat()) == {
        'attempts': 4, 'next_retry_at': retry.isoformat(),
    }
    cp['parts']['hn']['events'] = [{'kind': 'terminal_failure', 'exception_type': 'PermissionError'}]
    with pytest.raises(dot.Invalid, match='hash'):
        continuation.plan(b, r, cp, now=ANCHOR.isoformat())
    cp['sha256'] = dot.digest({k: v for k, v in cp.items() if k != 'sha256'})
    work = continuation.plan(b, r, cp, now=ANCHOR.isoformat())
    assert list(work['collection_blocked']) == ['hn']
    assert work['collection_due'] == ['lab:official']
