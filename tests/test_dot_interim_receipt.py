import json
from pathlib import Path
import sys

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from dot_interim_receipt import prepare, verify
from publication_receipt import sha
from safety_digest.dot_handoff import Invalid


WEEK = '2026-W49'
PAGE = f'digest-{WEEK}/index.html'
COVERAGE = f'interim-coverage-{WEEK}.json'
ARCHIVE = 'interim/index.html'
RECEIPT = f'interim-publication-receipt-{WEEK}.json'
INPUT = {
    'edition': WEEK, 'current_edition': '2026-W50',
    'protected_homepage_sha256': sha(b'<h1>Current W50</h1>'), 'content_commit': 'a' * 40, 'request_id': 'w49-interim-1',
    'bundle_sha256': 'b' * 64, 'results_sha256': 'c' * 64,
}


@pytest.fixture
def rendered(tmp_path):
    (tmp_path / PAGE).parent.mkdir()
    (tmp_path / PAGE).write_bytes(b'<h1>Interim W49</h1>')
    # An older interim update must be able to verify against a newer homepage.
    (tmp_path / 'index.html').write_bytes(b'<h1>Current W50</h1>')
    (tmp_path / COVERAGE).write_text(json.dumps({
        'edition': WEEK, 'status': 'interim', 'schema_version': 1,
        'full_edition_complete': False, 'bundle_sha256': INPUT['bundle_sha256'],
        'results_sha256': INPUT['results_sha256'], 'window_end': '2026-12-06T10:17:00Z',
        'window_start': '2026-11-29T10:17:00Z',
    }))
    (tmp_path / ARCHIVE).parent.mkdir()
    (tmp_path / ARCHIVE).write_text(f'<a href="../digest-{WEEK}/">W49</a>')
    (tmp_path / 'publication-receipt.json').write_bytes(b'unchanged final receipt')
    return tmp_path


def test_separate_receipt_exact_live_bytes(rendered):
    expected = prepare(rendered, **INPUT)
    assert verify(WEEK, expected=expected, fetch=lambda p: (rendered / p).read_bytes()) == expected
    assert (rendered / 'publication-receipt.json').read_bytes() == b'unchanged final receipt'
    assert (rendered / 'index.html').read_bytes() == b'<h1>Current W50</h1>'


@pytest.mark.parametrize('path', ['index.html', PAGE, COVERAGE, ARCHIVE, RECEIPT])
def test_rejects_mixed_deployment(rendered, path):
    expected = prepare(rendered, **INPUT)
    if path == RECEIPT:
        (rendered / path).write_text(json.dumps(dict(expected, content_commit='d' * 40)))
    else:
        with (rendered / path).open('ab') as f:
            f.write(b' ')
    with pytest.raises(Invalid, match='receipt differs|bytes do not match'):
        verify(WEEK, expected=expected, fetch=lambda p: (rendered / p).read_bytes())


@pytest.mark.parametrize('change', [
    {'status': 'final'}, {'full_edition_complete': True}, {'window_end': '2026-12-06T10:18:00Z'},
    {'bundle_sha256': '3' * 64},
])
def test_rejects_wrong_coverage(rendered, change):
    report = json.loads((rendered / COVERAGE).read_text())
    (rendered / COVERAGE).write_text(json.dumps(dict(report, **change)))
    with pytest.raises(Invalid, match='coverage'):
        prepare(rendered, **INPUT)
    assert not (rendered / RECEIPT).exists()


def test_rejects_duplicate_receipt_key(rendered):
    expected = prepare(rendered, **INPUT)
    receipt = rendered / RECEIPT
    receipt.write_text(receipt.read_text().replace('{', '{"status":"final",', 1))
    with pytest.raises(Invalid, match='duplicate'):
        verify(WEEK, expected=expected, fetch=lambda p: (rendered / p).read_bytes())

@pytest.mark.parametrize('link', [
    '../digest-2026-W50/',
    'https://elsewhere.invalid/site/digest-2026-W49/',
    '#digest-2026-W49',
])
def test_archive_must_point_at_stable_edition(rendered, link):
    (rendered / ARCHIVE).write_text(f'<a href="{link}">edition</a>')
    with pytest.raises(Invalid, match='stable edition URL'):
        prepare(rendered, **INPUT)


def test_old_update_cannot_repoint_homepage(rendered):
    (rendered / 'index.html').write_bytes(b'<h1>Old W49</h1>')
    with pytest.raises(Invalid, match='preserve the verified newer homepage'):
        prepare(rendered, **INPUT)
    assert not (rendered / RECEIPT).exists()


def test_old_update_cannot_omit_baseline_proof(rendered):
    with pytest.raises(Invalid, match='preserve the verified newer homepage'):
        prepare(rendered, **dict(INPUT, protected_homepage_sha256=None))
