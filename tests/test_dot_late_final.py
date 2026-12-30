"""Late final is a fenced promotion, not a weaker publication path."""
from datetime import timedelta
from io import BytesIO
import subprocess
from pathlib import Path
import sys
from zipfile import ZipFile

import pytest
import yaml

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import dot_late_final as f
from safety_digest import dot_edition, dot_handoff as dot, dot_interim, source_contract as contract
from test_dot_handoff import completed, root
from test_dot_interim import ANCHOR, fixture

EDITION = '2026-W40'
DEADLINE = ANCHOR.replace(hour=18, minute=0)


def git(root, *args):
    return subprocess.check_output(['git', '-C', str(root), '-c', 'user.name=Fixture',
                                    '-c', 'user.email=fixture@example.invalid', *args], text=True).strip()


def commit(root, message):
    git(root, 'add', '.')
    git(root, 'commit', '-qm', message)
    return git(root, 'rev-parse', 'HEAD')


def put(root, path, value):
    dst = root / path
    dst.parent.mkdir(parents=True, exist_ok=True)
    dot.write_json(dst, value)
    return {'path': path, 'sha256': dot.bytehash(dst.read_bytes())}


def workspace(root, tmp_path, *, problem=None):
    # Real Git, artifacts and production validation. Stub only hosted API and
    # served bytes, keeping them independently authenticated as in production.
    api_data, served = {}, {}
    def api(path):
        value = api_data[path]
        return value if isinstance(value, bytes) else dot.canonical(value)
    def run(run_id, head, workflow):
        repo = {'full_name': f.late.rehearsal.REPO}
        api_data[f'runs/{run_id}'] = dict(id=run_id, head_sha=head, path=workflow,
            head_branch='main', event='push', status='completed', conclusion='success', run_attempt=1,
            repository=repo, head_repository=repo, created_at='2000-01-01T00:00:00Z',
            updated_at='2100-01-01T00:00:00Z')
    def upload(run_id, artifact_id, name, files):
        stream = BytesIO()
        with ZipFile(stream, 'w') as z:
            for name_, value in files.items():
                z.writestr(name_, value if isinstance(value, bytes) else dot.canonical(value))
        raw = stream.getvalue(); digest = dot.bytehash(raw)
        api_data[f'runs/{run_id}/artifacts?per_page=100'] = {'artifacts': [dict(id=artifact_id,
            name=name, expired=False, size_in_bytes=len(raw), digest=f'sha256:{digest}',
            workflow_run=dict(id=run_id, head_sha=api_data[f'runs/{run_id}']['head_sha']))]}
        api_data[f'artifacts/{artifact_id}/zip'] = raw
        return digest

    (root/'mkdocs.yml').write_text('site_name: Test\ntheme:\n  name: material\n')
    b, r = fixture(root)
    parts = {k: {'complete': True, 'papers': []} for k in ('arxiv','hn','lab:official')}
    if problem == 'incomplete_source':
        parts['hn']['complete'] = False
    b['collection']['source_contract'] = contract.coverage(b['files'], parts)
    b = dot.seal({k:v for k,v in b.items() if k != 'bundle_sha256'})
    r['bundle_sha256'] = b['bundle_sha256']
    if problem != 'unresolved':
        excluded = {d['id']: d for d in completed(b, 'off_topic')['decisions']}
        r['decisions'] = [excluded[d['id']] if d['status'] == 'unresolved' else d for d in r['decisions']]
    if problem == 'bad_theme':
        r['summaries']['medium'] = {'themes': [{'label':'Not eligible','summary':'Invalid','member_ids':['bad']}]}
    source_base = commit(root, 'freeze config')
    source_path = 'dot-requests/source.json'
    source_q = dict(base_commit=source_base, mode='export', run_id='source')
    put(root, source_path, source_q)
    source_head = commit(root, 'source request')
    source_receipt = dict(source_q, request_commit=source_head, request_sha256=dot.digest(source_q),
                          repository=f.late.rehearsal.REPO, published=False, candidate_count=len(b['candidates']),
                          artifact_run_id=1, bundle_sha256=b['bundle_sha256'])
    name = 'dot-handoff-' + source_head
    run(1, source_head, '.github/workflows/dot-validation.yml')
    root_files = {'bundle.json': b, 'transport-receipt.json': source_receipt,
                  'results-template.json': dot.template(b), 'checkpoints/collection-checkpoint.json': {}}
    artifact_hash = upload(1, 11, name, root_files)
    ref = dict(artifact_run_id=1, artifact_name=name, bundle_sha256=b['bundle_sha256'])
    state = dot_edition.claim_idle(None, edition_id=EDITION, owner_id='fixture', anchor=ANCHOR.isoformat(),
                                deadline_at=DEADLINE.isoformat(), basis_sha256=dot_edition.basis(root), now=ANCHOR)
    state = dict(state, bundle=ref, status='failed')
    if problem == 'active_owner':
        state['status'] = 'active'
    if problem == 'newer_owner':
        state = dot_edition.claim_idle(state, edition_id='2026-W41', owner_id='newer',
            anchor=(ANCHOR + timedelta(days=7)).isoformat(), deadline_at=(DEADLINE + timedelta(days=7)).isoformat(),
            basis_sha256=dot_edition.basis(root), now=ANCHOR + timedelta(days=7))
    put(root, dot_edition.PATH, state)
    results_ref = put(root, 'dot-inputs/results.json', r)
    spec = dict(bundle=ref, artifact_id=11, archive_sha256=artifact_hash, request_commit=source_head,
                request_path=source_path, attempt=1, results=results_ref)
    proof_ref = put(root, 'dot-inputs/proof.json', spec)
    entry = dict(schema_version=1, proof=proof_ref, projection=dot_interim.prepare(b,r))
    put(root, f'weekly-interims/{EDITION}.json', entry)
    page_commit = commit(root, 'live overlay')
    run(2, page_commit, '.github/workflows/design-pages.yml')
    api_data['runs/2/attempts/1/jobs'] = {'jobs': [dict(name='deploy', conclusion='success',
        run_id=2, head_sha=page_commit, run_attempt=1, steps=[dict(name=name, conclusion='success')
        for name in ('Verify newly served interim edition and archive','Verify exact rebuilt publication')])]}
    site = tmp_path / 'live'; site.mkdir()
    for path in ('index.html', f'digest-{EDITION}/index.html', f'interim-coverage-{EDITION}.json', 'interim/index.html'):
        dst = site / path; dst.parent.mkdir(parents=True, exist_ok=True)
        if path.endswith('.json'):
            dst.write_bytes(dot.canonical(entry['projection']))
        elif path == 'interim/index.html':
            dst.write_text(f'<a href="../digest-{EDITION}/">{EDITION}</a>')
        else:
            dst.write_text(f'{page_commit} {path}')
    f.late.pages.prepare(site, edition=EDITION, current_edition=EDITION, content_commit=page_commit,
                        request_id='2', bundle_sha256=b['bundle_sha256'], results_sha256=dot.digest(r))
    served.update({p.relative_to(site).as_posix(): p.read_bytes() for p in site.rglob('*') if p.is_file()})
    receipt_name = f'interim-publication-receipt-{EDITION}.json'
    upload(2, 12, 'expected-publication-receipt', {receipt_name: served[receipt_name]})
    if problem == 'bad_receipt':
        served['index.html'] = b'modified live bytes'
    if problem == 'changed_provenance':
        (root/'docs'/'index.md').write_text('newer archive')
    base = commit(root, 'changed docs') if problem == 'changed_provenance' else page_commit
    q = dict(schema_version=1, run_id='late-final-test', mode='publish', edition=EDITION,
             base_commit=base, pages_run_id=2, pages_artifact_id=12)
    path = 'dot-late-final-requests/test.json'
    put(root, path, q)
    request_commit = commit(root, 'late final request')
    git(root, 'branch', '-M', 'main')
    remote = tmp_path / 'origin.git'
    subprocess.run(['git','clone','--bare',str(root),str(remote)], check=True, capture_output=True)
    git(root, 'remote', 'add', 'origin', str(remote))
    if problem == 'stale_main':
        git(root,'commit','--allow-empty','-qm','another writer')
        git(root,'push','origin','HEAD:main'); git(root,'reset','--hard',request_commit)
    scratch=tmp_path/'scratch'; scratch.mkdir()
    return q, path, request_commit, remote, scratch, api, served


def test_strict_final_recovery_is_exact_and_idempotent(root, tmp_path):
    q, path, commit_sha, remote, scratch, api, served = workspace(root, tmp_path)
    q, b, r, audit = f.authenticate(root,path,commit_sha,scratch,api=api,fetch=served.__getitem__)
    assert audit['deadline_miss'] and audit['deadline_at'] == DEADLINE.isoformat()
    assert audit['anchor'] == b['run_at'] == ANCHOR.isoformat()
    guard = lambda: f.guard(root, q, commit_sha, audit, allow_committed=True)
    result=f.publisher.publish(root,b,r,q['run_id'],tmp_path/'release',enabled=True,
                               late_final=audit,lease_guard=guard)
    final=result['commit']
    assert result['deploy'] and not result['published']
    assert git(remote,'rev-parse','main')==final
    final_page=tmp_path/'release'/'site'/f'digest-{EDITION}'/'index.html'
    assert final_page.is_file() and not (tmp_path/'release'/'site'/f'interim-coverage-{EDITION}.json').exists()
    assert (tmp_path/'release'/'site'/f'source-coverage-{EDITION}.json').is_file()
    import publication_receipt
    f.publisher.bind_publication_receipt(tmp_path/'release',b,result,q['run_id'])
    assert result['receipt'] is True and result['edition']==EDITION
    site=tmp_path/'release'/'site'
    expected=dot.read_json(site/'publication-receipt.json')
    observed=publication_receipt.verify('',EDITION,expected=expected,fetch=lambda p:(site/p).read_bytes())
    assert observed['source_commit']==final and observed['status']=='published_with_disclosed_coverage'
    with pytest.raises(ValueError,match='live page content'):
        publication_receipt.verify('',EDITION,expected=expected,fetch=lambda p:b'tampered' if p==f'digest-{EDITION}/index.html' else (site/p).read_bytes())
    assert dot.read_json(tmp_path/'release'/'stage'/'docs'/f'source-coverage-{EDITION}.json')['window']['end']==ANCHOR.isoformat()
    assert len(dot.snapshot_rows(tmp_path/'release'/'stage'/'state.db'))==2
    assert f.publisher.read_remote_receipt(root,final,f'.dot-receipts/{q["run_id"]}.json')['late_final']==audit
    scratch2=tmp_path/'scratch2'; scratch2.mkdir()
    _, b2, r2, audit2=f.authenticate(root,path,commit_sha,scratch2,api=api,fetch=served.__getitem__,allow_committed=True)
    assert (b2,r2,audit2)==(b,r,audit)
    replay=f.publisher.publish(root,b,r,q['run_id'],tmp_path/'repeat',enabled=True,
                               late_final=audit,lease_guard=guard)
    assert replay['status']=='already_committed' and replay['commit']==final
    assert git(remote,'rev-parse','main')==final
    git(root,'reset','--hard',final)
    f.deploy_guard(root,path,commit_sha,final)
    with pytest.raises(dot.Invalid, match='already finalized'):
        f.latest_interim(root,dict(q,base_commit=final))
    assert len(dot.snapshot_rows(root/'state.db'))==2
    state=dot.read_json(root/dot_edition.PATH)
    assert state['status']=='failed'
    assert dot_edition.basis(root) != state['basis_sha256']
    next_state=dot_edition.claim_idle(state, edition_id='2026-W41', owner_id='newer',
            anchor=(ANCHOR+timedelta(days=7)).isoformat(), deadline_at=(DEADLINE+timedelta(days=7)).isoformat(),
            basis_sha256=dot_edition.basis(root), now=ANCHOR+timedelta(days=7))
    assert next_state['basis_sha256']==dot_edition.basis(root)
    put(root,dot_edition.PATH,next_state); commit(root,'new week'); git(root,'push','origin','HEAD:main')
    with pytest.raises(dot.Invalid,match='superseded'):
        f.deploy_guard(root,path,commit_sha,final)


@pytest.mark.parametrize('problem,match',[
    ('unresolved','every candidate reviewed'), ('incomplete_source','every candidate reviewed'),
    ('active_owner','same latest failed'), ('newer_owner','same latest failed'),
    ('bad_receipt','do not match'), ('stale_main','main moved'), ('bad_theme','empty section'),
    ('changed_provenance','provenance or seen state')])
def test_reject_unsafe_promotion(root,tmp_path,problem,match):
    q,path,commit_sha,remote,scratch,api,served=workspace(root,tmp_path,problem=problem)
    before=git(remote,'rev-parse','main')
    with pytest.raises(dot.Invalid,match=match):
        f.authenticate(root,path,commit_sha,scratch,api=api,fetch=served.__getitem__)
    assert git(remote,'rev-parse','main')==before
    assert dot.snapshot_rows(root/'state.db')==[]


def test_racing_ordinary_owner_blocks_late_final_push(root,tmp_path):
    q,path,commit_sha,remote,scratch,api,served=workspace(root,tmp_path)
    _, b, r, audit=f.authenticate(root,path,commit_sha,scratch,api=api,fetch=served.__getitem__)
    racer=tmp_path/'racer'
    subprocess.run(['git','clone',str(remote),str(racer)],check=True,capture_output=True)
    def race():
        state=dot.read_json(racer/dot_edition.PATH)
        next_state=dot_edition.claim_idle(state, edition_id='2026-W41', owner_id='racer',
            anchor=(ANCHOR+timedelta(days=7)).isoformat(), deadline_at=(DEADLINE+timedelta(days=7)).isoformat(),
            basis_sha256=dot_edition.basis(racer), now=ANCHOR+timedelta(days=7))
        put(racer,dot_edition.PATH,next_state)
        commit(racer,'new owner')
        git(racer,'push','origin','HEAD:main')
    with pytest.raises(dot.Invalid,match='without this exact late-final receipt'):
        f.publisher.publish(root,b,r,q['run_id'],tmp_path/'race-release',enabled=True,
            late_final=audit,lease_guard=lambda:f.guard(root,q,commit_sha,audit,allow_committed=True),
            before_push=race)
    assert git(remote,'rev-parse','main')==git(racer,'rev-parse','HEAD')
    assert f.publisher.read_remote_receipt(root,git(remote,'rev-parse','main'),f'.dot-receipts/{q["run_id"]}.json') is None
    assert dot.snapshot_rows(racer/'state.db')==[]


def test_new_request_must_be_only_delta_and_cannot_precede_deadline(root,tmp_path):
    q,path,commit_sha,remote,scratch,api,served=workspace(root,tmp_path)
    with pytest.raises(dot.Invalid,match='before the ordinary deadline'):
        f.authenticate(root,path,commit_sha,scratch,api=api,fetch=served.__getitem__,now=ANCHOR)
    q['run_id']='other'; q['base_commit']=commit_sha
    put(root,'dot-late-final-requests/other.json',q)
    (root/'extra').write_text('unexpected')
    other=commit(root,'two changes')
    with pytest.raises(dot.Invalid,match='sole new file'):
        f.request_at(root,'dot-late-final-requests/other.json',other)


def test_workflow_is_serialized_main_only_and_deploy_requires_verification():
    p=Path(__file__).resolve().parents[1]/'.github/workflows/dot-late-final.yml'
    w=yaml.load(p.read_text(),Loader=yaml.BaseLoader)
    assert w['on']['push']['branches']==['main'] and 'schedule' not in w['on']
    group=w['concurrency']['group']
    for other in ('weekly.yml','dot-publish.yml','design-pages.yml','dot-late-evidence.yml'):
        existing=yaml.load(p.with_name(other).read_text(),Loader=yaml.BaseLoader)
        assert existing['concurrency']['group']=='weekly-digest'
    assert group=="${{ github.event_name == 'push' && 'weekly-digest' || format('dot-late-final-pr-{0}', github.event.pull_request.number) }}"
    assert w['jobs']['prepare']['if']=="github.event_name == 'push' && github.ref == 'refs/heads/main'"
    assert w['concurrency']['cancel-in-progress']=='false' and w['concurrency']['queue']=='max'
    assert w['jobs']['publish']['needs']==['prepare','validate']
    assert "vars.DOT_PUBLISH_ENABLED == 'true'" in w['jobs']['publish']['if']
    assert "vars.DOT_REPLACE_GEMINI == 'true'" in w['jobs']['publish']['if']
    assert "github.ref == 'refs/heads/main'" in w['jobs']['publish']['if']
    assert 'needs.publish.outputs.receipt' in w['jobs']['deploy']['if']
    assert "github.event_name == 'push'" in w['jobs']['deploy']['if']
    assert "github.ref == 'refs/heads/main'" in w['jobs']['deploy']['if']
    assert any('publication_receipt.py verify' in s.get('run','') for s in w['jobs']['deploy']['steps'])


@pytest.mark.parametrize('change',[{'DOT_PUBLISH_ENABLED':'false'}, {'DOT_REPLACE_GEMINI':'false'},
    {'GITHUB_REF':'refs/heads/review'}, {'GITHUB_REPOSITORY':'elsewhere/test'},
    {'GITHUB_EVENT_NAME':'pull_request'}])
def test_original_production_cutover_flags_required(change):
    env=dict(DOT_PUBLISH_ENABLED='true',DOT_REPLACE_GEMINI='true',GITHUB_REF='refs/heads/main',
             GITHUB_REPOSITORY=f.late.rehearsal.REPO,GITHUB_EVENT_NAME='push')
    assert f.publication_enabled({'mode':'publish'},env)
    assert not f.publication_enabled({'mode':'validate'},env)
    assert not f.publication_enabled({'mode':'publish'},{**env,**change})
