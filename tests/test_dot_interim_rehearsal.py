from copy import deepcopy
from pathlib import Path
import sys
import zipfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
import dot_interim_rehearsal as rehearsal
from safety_digest import dot_handoff as dot


def test_exact_success_and_live_artifact_identity():
    commit = 'a' * 40
    name = f'dot-handoff-{commit}'
    source = {'request_commit': commit, 'attempt': 1, 'artifact_id': 91,
              'archive_sha256': 'b' * 64, 'bundle': {
                  'artifact_run_id': 15, 'artifact_name': name, 'bundle_sha256': 'c' * 64}}
    repo = {'full_name': rehearsal.REPO}
    run = {'id': 15, 'path': '.github/workflows/dot-validation.yml', 'head_sha': commit,
           'head_branch': 'main', 'event': 'push', 'status': 'completed',
           'conclusion': 'success', 'run_attempt': 1, 'repository': repo,
           'head_repository': repo}
    listing = {'artifacts': [{'id': 91, 'name': name, 'expired': False, 'digest': 'sha256:' + 'b' * 64}]}
    rehearsal.verify_run(run, listing, source)
    for field, val in [('status', 'in_progress'), ('path', 'other.yml'),
                       ('run_attempt', 2), ('head_sha', 'd' * 40), ('conclusion', 'failure')]:
        with pytest.raises(dot.Invalid, match='exact successful'):
            rehearsal.verify_run(dict(run, **{field: val}), listing, source)
    for field, val in [('expired', True), ('id', 92), ('digest', 'sha256:' + 'e' * 64)]:
        changed = deepcopy(listing)
        changed['artifacts'][0][field] = val
        with pytest.raises(dot.Invalid, match='lifetime or digest'):
            rehearsal.verify_run(run, changed, source)


def test_checked_extraction_rejects_bad_hash_and_extra_file(tmp_path):
    names = ('bundle.json', 'transport-receipt.json', 'results-template.json',
             'checkpoints/collection-checkpoint.json')
    archive = tmp_path / 'test.zip'
    with zipfile.ZipFile(archive, 'w') as z:
        for n in names:
            z.writestr(n, '{}')
    out = tmp_path / 'out'
    with pytest.raises(dot.Invalid, match='byte digest'):
        rehearsal.extract_checked(archive, 'a' * 64, out)
    rehearsal.extract_checked(archive, dot.bytehash(archive.read_bytes()), out)
    assert (out / names[-1]).read_text() == '{}'
    with zipfile.ZipFile(archive, 'a') as z:
        z.writestr('../outside.json', '{}')
    with pytest.raises(dot.Invalid, match='unsafe source archive'):
        rehearsal.extract_checked(archive, dot.bytehash(archive.read_bytes()), out)
    assert not (tmp_path / 'outside.json').exists()
