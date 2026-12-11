from copy import deepcopy
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))

import dot_weekly_interims as weekly
from safety_digest import dot_handoff as dot


def entry(edition):
    return {'projection': {'edition': edition, 'window_start': 'start',
                           'window_end': 'end', 'incomplete_source_parts': [],
                           'counts': {'collected': 20,'reviewed': 1,'pending_review': 19},
                           'items': []}}


def build_overlay(stage, site, inputs, finals):
    docs = stage / 'docs'
    docs.mkdir(parents=True)
    site.mkdir(parents=True)
    for edition in finals:
        (docs / f'digest-{edition}.md').write_text(f'Final {edition}')
    home = site/'index.html'
    home.write_text('<article><h1>Current</h1></article>')
    visible, current = weekly.assemble(stage, deepcopy(inputs))
    weekly.finish(site, visible, current)
    return docs, home.read_bytes()


def test_w49_interim_then_w50_final_then_w49_promotion(tmp_path):
    a, html = build_overlay(tmp_path/'a', tmp_path/'site-a',
                            {'2026-W49':entry('2026-W49')}, {'2026-W44'})
    assert b'digest-2026-W49/' in html and (a/'interim-coverage-2026-W49.json').exists()
    b, newer = build_overlay(tmp_path/'b', tmp_path/'site-b',
                             {'2026-W49':entry('2026-W49')}, {'2026-W44','2026-W50'})
    assert b'digest-2026-W49/' not in newer
    assert (b/'digest-2026-W49.md').exists()
    assert 'digest-2026-W49.md' in (b/'interim/index.md').read_text()
    c, promote = build_overlay(tmp_path/'c', tmp_path/'site-c',
                               {'2026-W49':entry('2026-W49')}, {'2026-W44','2026-W49','2026-W50'})
    assert newer == promote and (c/'digest-2026-W49.md').read_text() == 'Final 2026-W49'
    assert not (c/'interim-coverage-2026-W49.json').exists()
