from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import dot_late_evidence_transport as t
from safety_digest import dot_handoff as dot
from test_dot_handoff import root


def test_hosted_packet_demands_exact_members(tmp_path):
    path=tmp_path/'packet.zip'
    with ZipFile(path,'w') as f:
        for name in t.FILES:
            f.writestr(name,'{}')
    assert t.safe_packet(path)=={name:{} for name in t.FILES}
    with ZipFile(path,'a') as f:
        f.writestr('../bundle.json','{}')
    with pytest.raises(dot.Invalid,match='unsafe'):
        t.safe_packet(path)


def test_archive_verifies_authenticated_byte_hash():
    raw=b'opaque ZIP bytes'
    meta={'id':1,'digest':'sha256:'+dot.bytehash(raw),'size_in_bytes':len(raw)}
    assert t.archive(meta,api=lambda n:raw)==raw
    with pytest.raises(dot.Invalid,match='digest'):
        t.archive(meta,api=lambda n:b'swapped bytes')
    with pytest.raises(dot.Invalid,match='size'):
        t.archive(dict(meta,size_in_bytes=100),cap=99,api=lambda _:pytest.fail('called API'))


def test_request_must_be_sole_change_in_one_exact_commit(tmp_path):
    def git(*args):
        return subprocess.check_output(['git','-C',str(tmp_path),'-c','user.name=Fixture',
                                        '-c','user.email=fixture@example.invalid',*args],text=True).strip()
    git('init','-q'); (tmp_path/'seed').write_text('seed')
    git('add','.');git('commit','-m','seed')
    base=git('rev-parse','HEAD')
    name='dot-late-requests/one.json'
    p=tmp_path/name;p.parent.mkdir()
    q=dict(schema_version=1,edition='2026-W50',base_commit=base,pages_run_id=1,pages_artifact_id=2,
           primary_reviews={},deep_read_ids=[])
    dot.write_json(p,q)
    git('add','.');git('commit','-m','one')
    assert t.request_at(tmp_path,name,git('rev-parse','HEAD'))==q
    q['base_commit']=git('rev-parse','HEAD')
    (tmp_path/'seed').write_text('unrelated change')
    dot.write_json(p.with_name('two.json'),q)
    git('add','.');git('commit','-m','two')
    with pytest.raises(dot.Invalid,match='one immutable request'):
        t.request_at(tmp_path,'dot-late-requests/two.json',git('rev-parse','HEAD'))


def test_successive_hosted_updates_replay_original_archive(root, tmp_path, monkeypatch):
    from datetime import timedelta
    from io import BytesIO
    from test_dot_handoff import BODY, completed
    from test_dot_interim import ANCHOR, fixture
    from test_dot_late_evidence_preview import setup

    # Real Git commits, real ZIPs, real receipt/transport/projection validation.
    # Stub only hosted HTTP and independent weekly-owner admission.
    monkeypatch.setattr(t, 'owner_ok', lambda *_: None)
    edition = '2026-W40'
    api_table = {}
    served = {}

    def git(*args):
        return subprocess.check_output(['git', '-C', str(root), '-c', 'user.name=Fixture',
                                        '-c', 'user.email=fixture@example.invalid', *args],
                                       text=True).strip()

    def commit(message):
        git('add', '.')
        git('commit', '-qm', message)
        return git('rev-parse', 'HEAD')

    def put(path, value):
        d = root / path
        d.parent.mkdir(parents=True, exist_ok=True)
        dot.write_json(d, value)
        return {'path': path, 'sha256': dot.bytehash(d.read_bytes())}

    def work(name):
        d = tmp_path / name
        d.mkdir()
        return d

    def api(path):
        v = api_table[path]
        return v if isinstance(v, bytes) else dot.canonical(v)

    def run(run_id, head, workflow):
        repo = {'full_name': t.rehearsal.REPO}
        meta = dict(id=run_id, head_sha=head, path=workflow, head_branch='main', event='push',
                    status='completed', conclusion='success', run_attempt=1,
                    repository=repo, head_repository=repo, created_at='2000-01-01T00:00:00Z',
                    updated_at='2100-01-01T00:00:00Z')
        api_table[f'runs/{run_id}'] = meta
        return meta

    def upload(run_id, artifact_id, name, files):
        output = BytesIO()
        with ZipFile(output, 'w') as z:
            for path, value in files.items():
                z.writestr(path, value if isinstance(value, bytes) else dot.canonical(value))
        raw = output.getvalue()
        sha = dot.bytehash(raw)
        meta = dict(id=artifact_id, name=name, expired=False, size_in_bytes=len(raw),
                    digest=f'sha256:{sha}', workflow_run=dict(id=run_id,
                        head_sha=api_table[f'runs/{run_id}']['head_sha']))
        api_table[f'runs/{run_id}/artifacts?per_page=100'] = {'artifacts': [meta]}
        api_table[f'artifacts/{artifact_id}/zip'] = raw
        return sha

    def overlay(label, b, r, spec):
        results = put(f'dot-inputs/{label}-results.json', r)
        proof = put(f'dot-inputs/{label}-proof.json', dict(spec, results=results))
        entry = dict(proof=proof, projection=t.dot_interim.prepare(b, r))
        put(f'weekly-interims/{edition}.json', entry)
        return entry, commit(label)

    def publish(b, r, head, run_id, artifact_id):
        run(run_id, head, '.github/workflows/design-pages.yml')
        api_table[f'runs/{run_id}/attempts/1/jobs'] = {'jobs': [
            dict(name='deploy', conclusion='success', run_id=run_id, head_sha=head,
                 run_attempt=1, steps=[dict(name=name, conclusion='success') for name in
                 ('Verify newly served interim edition and archive', 'Verify exact rebuilt publication')])]}
        site = work(f'pages-site-{run_id}')
        for rel in ('index.html', f'digest-{edition}/index.html',
                    f'interim-coverage-{edition}.json', 'interim/index.html'):
            dest = site / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            if rel.endswith('.json'):
                dest.write_bytes(dot.canonical(t.dot_interim.prepare(b, r)))
            elif rel == 'interim/index.html':
                dest.write_text(f'<a href="../digest-{edition}/">{edition}</a>')
            else:
                dest.write_bytes(f'{head} {rel}'.encode())
        t.pages.prepare(site, edition=edition, current_edition=edition, content_commit=head,
                        request_id=str(run_id), bundle_sha256=b['bundle_sha256'],
                        results_sha256=dot.digest(r))
        served.clear()
        served.update({p.relative_to(site).as_posix(): p.read_bytes()
                       for p in site.rglob('*') if p.is_file()})
        name = f'interim-publication-receipt-{edition}.json'
        upload(run_id, artifact_id, 'expected-publication-receipt', {name: served[name]})

    _, _, cp, _, template_proof, _ = setup(root)
    b, _ = fixture(root, verify=False, enrich=False)
    b['collection']['checkpoint_binding'] = cp['binding']
    b = dot.seal({k:v for k,v in b.items() if k != 'bundle_sha256'})
    r = dot.template(b)
    source_path = 'dot-requests/source.json'
    source_q = dict(base_commit=commit('source config'), mode='export', run_id='root-source')
    put(source_path, source_q)
    source_head = commit('source request')
    root_receipt = dict(source_q, request_commit=source_head, request_sha256=dot.digest(source_q),
                        repository=t.rehearsal.REPO, published=False, candidate_count=len(b['candidates']),
                        artifact_run_id=1, bundle_sha256=b['bundle_sha256'])
    name = 'dot-handoff-'+source_head
    run(1, source_head, '.github/workflows/dot-validation.yml')
    root_files = {'bundle.json': b, 'transport-receipt.json': root_receipt,
                  'results-template.json': r, 'checkpoints/collection-checkpoint.json': cp}
    source_hash = upload(1, 11, name, root_files)
    source = dict(bundle=dict(artifact_run_id=1, artifact_name=name, bundle_sha256=b['bundle_sha256']),
                  artifact_id=11, archive_sha256=source_hash, request_commit=source_head,
                  request_path=source_path, attempt=1)
    first_candidate, second_candidate = b['candidates']
    _, a = overlay('A', b, r, source)
    publish(b, r, a, 2, 12)

    def request(label, base, pages_run, pages_artifact, candidate):
        cid = candidate['id']
        proof = dict(template_proof, url=candidate['paper']['url'],
                     paper_sha256=dot.digest(candidate['paper']),
                     checked_at=(ANCHOR + timedelta(days=1)).isoformat())
        q = dict(schema_version=1, edition=edition, base_commit=base, pages_run_id=pages_run,
                 pages_artifact_id=pages_artifact, primary_reviews={cid: proof}, deep_read_ids=[cid])
        path = f'dot-late-requests/{label}.json'
        put(path, q)
        return path, commit(label)

    def capture(label, req):
        out = tmp_path / f'{label}-artifact'
        t.produce(root, *req, out, work(f'{label}-produce'), api=api,
                  fetch=served.__getitem__, fetch_body=lambda _: BODY)
        return {f.name:f.read_bytes() for f in out.iterdir()}

    def advance(label, req, run_id, artifact_id, base, candidate):
        packet = capture(label, req)
        bundle = t.parse(packet['bundle.json'])
        results = t.parse(packet['editorial-input.json'])
        cid = candidate['id']
        fresh = next(d for d in completed(bundle, 'high')['decisions'] if d['id']==cid)
        fresh['evidence'] = [{'source':'full_text','quote':BODY}]
        results['decisions'] = [fresh if d['id']==cid else d for d in results['decisions']]
        run(run_id, req[1], t.WORKFLOW)
        checksum = upload(run_id, artifact_id, 'dot-late-evidence-'+req[1], packet)
        spec = dict(late_evidence=dict(run_id=run_id, artifact_id=artifact_id, attempt=1,
                    request_commit=req[1], request_path=req[0], archive_sha256=checksum))
        entry, new_head = overlay(label, bundle, results, spec)
        spec = dot.read_json(root / entry['proof']['path'])
        got = t.consume(root, edition, entry, spec, work(f'{label}-consume'),
                        api=api, fetch=served.__getitem__, head=new_head, base=base)
        assert got == (dict(source, results=dot.read_json(root/'dot-inputs/A-proof.json')['results']),
                       bundle, results, dot.canonical(cp))
        return new_head, bundle, results, t.parse(packet['receipt.json'])

    req_b = request('request-B', a, 2, 12, first_candidate)
    b_head, b_bundle, b_results, receipt_b = advance('B', req_b, 3, 13, a, first_candidate)
    publish(b_bundle, b_results, b_head, 4, 14)
    stale = request('stale-A', b_head, 2, 12, second_candidate)
    with pytest.raises(dot.Invalid, match='exact base interim revision'):
        capture('stale-A', stale)

    req_c = request('request-C', stale[1], 4, 14, second_candidate)
    _, c_bundle, c_results, receipt_c = advance('C', req_c, 5, 15, stale[1], second_candidate)
    old, new = receipt_b['baseline'], receipt_c['baseline']
    assert c_bundle['parent_bundle_sha256'] == b_bundle['bundle_sha256']
    assert old['source_spec_sha256'] == new['source_spec_sha256']
    assert old['checkpoint_file_sha256'] == new['checkpoint_file_sha256']
    assert new['source_bundle'] == b_bundle['bundle_sha256']
    assert new['base_results'] == dot.digest(b_results)
    assert old['pages_receipt_sha256'] != new['pages_receipt_sha256']
    assert t.dot_interim.prepare(c_bundle, c_results)['counts']['listed'] == 2

    original_zip = api_table['artifacts/11/zip']
    api_table['artifacts/11/zip'] = b'foreign archive'
    with pytest.raises(dot.Invalid, match='ZIP digest'):
        capture('foreign-archive', req_c)
    api_table['artifacts/11/zip'] = original_zip
    wrong_root = dict(source, bundle=dict(source['bundle'], bundle_sha256='0'*64))
    with pytest.raises(dot.Invalid, match='artifact provenance mismatch'):
        t.source_inputs(root, wrong_root, work('foreign-root'), api)
