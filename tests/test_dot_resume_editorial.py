from copy import deepcopy
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from dot_interim_release import require_editorial_advance
from dot_resume_editorial import put, result_ref, stage
from safety_digest import dot_editorial_retry as editor, dot_handoff as dot, dot_interim
from safety_digest import dot_transport as transport
from test_dot_editorial_retry import editorial
from test_dot_handoff import completed, paper, root
from test_dot_interim import ANCHOR


def commit(root):
    def git(*args):
        return subprocess.check_output(['git', '-C', str(root), *args], text=True).strip()
    git('add', '-A')
    git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
    return git('rev-parse', 'HEAD')


def test_resume_writes_only_new_data_and_binds_to_prior_published_review(root):
    bundle, previous, cp = editorial(root)
    edition = '2026-W40'
    now = ANCHOR.isoformat()
    (root / 'dot-inputs/base').mkdir(parents=True)
    (root / 'weekly-interims').mkdir()
    shards = [put(root, f'dot-inputs/base/{i}.json', [d]) for i, d in enumerate(previous['decisions'])]
    ref = {'manifest': put(root, 'dot-inputs/base/m.json', {
        'schema_version': 2, 'bundle_sha256': bundle['bundle_sha256'],
        'decision_shards': shards, 'summaries': previous['summaries'],
    })}
    proof = {
        'artifact_id': 999, 'attempt': 1, 'archive_sha256': '1'*64,
        'request_commit': '2'*40, 'request_path': 'dot-requests/old.json',
        'bundle': {'artifact_run_id': 777, 'artifact_name': 'dot-handoff-test',
                   'bundle_sha256': bundle['bundle_sha256']},
        'at': now, 'results': ref,
    }
    old = {'schema_version': 1, 'projection': dot_interim.prepare(bundle, previous),
           'proof': put(root, 'dot-inputs/base/proof.json', proof)}
    put(root, f'weekly-interims/{edition}.json', old)
    base = commit(root)
    ident = paper(2).dedupe_key
    selected = [v for v in completed(bundle, 'off_topic')['decisions'] if v['id'] == ident]
    pending = editor.reserve(bundle, previous, cp, edition=edition, revision=7,
                             candidate_ids=[ident], now=now)
    folder = f'dot-inputs/{edition}-retry1'
    proof_ref = stage(root, folder, edition, old, proof, bundle, cp, ref,
                      previous, pending, selected, now)
    new = dot.read_json(transport.input_file(root, proof_ref))
    require_editorial_advance(root, edition, new, base)
    updated_ref = result_ref(root, new)
    updated = transport.load_results(root, updated_ref)
    assert transport.load_results(root, ref) == previous
    assert updated['decisions'][0] == previous['decisions'][0]
    assert updated['decisions'][1] == selected[0]
    assert dot_interim.prepare(bundle, updated)['counts']['pending_review'] == 0
    assert dot.read_json(transport.input_file(root, updated_ref['manifest']))['decision_shards'][0] == shards[0]
    with pytest.raises(dot.Invalid, match='advancement'):
        require_editorial_advance(root, edition, proof, base)
    with pytest.raises(dot.Invalid, match='frozen artifact'):
        require_editorial_advance(root, edition, dict(new, artifact_id=998), base)
    forged = deepcopy(dot.read_json(transport.input_file(root, new['rehearsal'])))
    forged['base_results'] = updated_ref
    forged = put(root, f'{folder}/forged.json', forged)
    with pytest.raises(dot.Invalid, match='previous live results'):
        require_editorial_advance(root, edition, dict(new, rehearsal=forged), base)
    with pytest.raises(FileExistsError):
        stage(root, folder, edition, old, proof, bundle, cp, ref,
              previous, pending, selected, now)
