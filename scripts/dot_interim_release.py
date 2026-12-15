"""Validate a new interim overlay and bind/verify the existing Pages deployment."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
from urllib.request import urlopen

import dot_interim_receipt as receipts
import dot_interim_rehearsal as rehearsal
from dot_resume_editorial import result_ref
import dot_weekly_interims as weekly
import publication_receipt as final
from safety_digest import dot_handoff as dot, dot_transport as transport

BASE = 'https://ai-safety-weekly.github.io/ai-safety-digest/'


def changed(root, base):
    if not isinstance(base, str) or not re.fullmatch(r'[0-9a-f]{40}', base) or base == '0'*40:
        raise dot.Invalid('exact pre-change tree required')
    lines = subprocess.check_output(['git', '-C', str(root), 'diff', '--name-status',
                                     '--no-renames', base, 'HEAD', '--', weekly.FOLDER], text=True)
    edits = []
    for line in lines.splitlines():
        flag, path = line.split('\t', 1)
        if flag not in {'A', 'M'} or not re.fullmatch(weekly.FOLDER + '/' + weekly.WEEK + r'\.json', path):
            raise dot.Invalid('unexpected change to durable public interim data')
        edits.append(Path(path).stem)
    return edits


def require_editorial_advance(root, edition, spec, base):
    """Updates must build forward from the exact previously published overlay."""
    rel = f'{weekly.FOLDER}/{edition}.json'
    objects = subprocess.check_output(
        ['git', '-C', str(root), 'ls-tree', '--name-only', base, '--', rel], text=True)
    if not objects.strip():
        return  # Initial reviewed-only or status bulletin.

    def prior_bytes(path):
        return subprocess.check_output(['git', '-C', str(root), 'show', f'{base}:{path}'])

    prior = json.loads(prior_bytes(rel))
    proof_ref = prior['proof']
    raw = prior_bytes(proof_ref['path'])
    if dot.bytehash(raw) != proof_ref['sha256']:
        raise dot.Invalid('prior interim proof does not match its original commit')
    # Verify the retained immutable file before reading any nested manifest refs.
    prior_spec = dot.read_json(transport.input_file(root, proof_ref))
    keys = ('archive_sha256', 'artifact_id', 'attempt', 'request_commit', 'request_path', 'bundle')
    if any(prior_spec.get(k) != spec.get(k) for k in keys):
        raise dot.Invalid('editorial-only retry must preserve the original frozen artifact')
    if not {'rehearsal', 'reviewed_shard'} <= spec.keys() or 'results' in spec:
        raise dot.Invalid('existing interim updates require a verified editorial advancement')
    prior_ref = result_ref(root, prior_spec)
    prior_results = transport.load_results(root, prior_ref)
    if dot.digest(prior_results) != prior['projection']['results_sha256']:
        raise dot.Invalid('cannot replace historical decisions or the previous live results')
    advance = dot.read_json(transport.input_file(root, spec['rehearsal']))
    if advance.get('base_results') != prior_ref:
        raise dot.Invalid('editorial advancement does not start from the previous live results')


def verify_new(root, edition, entry, base):
    spec = dot.read_json(transport.input_file(root, entry['proof']))
    if 'late_evidence' in spec:
        import dot_late_evidence_transport as late
        with tempfile.TemporaryDirectory(prefix='dot-late-consume-') as temp:
            late.consume(root, edition, entry, spec, Path(temp), fetch=fetch, base=base)
        return
    require_editorial_advance(root, edition, spec, base)
    ref = transport.artifact_reference(spec['bundle'])
    artifact_id = spec['artifact_id']
    if type(artifact_id) is not int or artifact_id < 1:
        raise dot.Invalid('exact artifact ID required')
    prefix = f'repos/{rehearsal.REPO}/actions'
    def gh(path):
        return subprocess.check_output(['gh', 'api', prefix + path])
    metadata = json.loads(gh(f"/runs/{ref['artifact_run_id']}"))
    listing = json.loads(gh(f"/runs/{ref['artifact_run_id']}/artifacts?per_page=100"))
    rehearsal.verify_run(metadata, listing, spec)
    with tempfile.TemporaryDirectory(prefix='dot-verified-overlay-') as temp:
        scratch = Path(temp)
        archive = scratch/'input.zip'
        archive.write_bytes(gh(f'/artifacts/{artifact_id}/zip'))
        projection = scratch/'projection.json'
        result = rehearsal.rehearse(root, spec, metadata, listing, archive, scratch/'site',
                                     projection=projection)
        if result['edition'] != edition or dot.read_json(projection) != entry['projection']:
            raise dot.Invalid('stored interim differs from validated frozen review')


def fetch(path):
    with urlopen(BASE + path, timeout=20) as response:
        return response.read()


def expected(root, site, editions, commit, run):
    current = max(
        set(editions) | {p.parent.name.removeprefix('digest-')
                         for p in site.glob('digest-*/index.html')
                         if re.fullmatch('digest-' + weekly.WEEK, p.parent.name)})
    live_hash = None
    api = weekly.load(root)
    for edition in editions:
        p = api[edition]['projection']
        if not (site/f'interim-coverage-{edition}.json').is_file():
            # The existing final route cannot be replaced by any interim.
            raise dot.Invalid('cannot publish interim for a finalized edition')
        if edition < current and live_hash is None:
            live = json.loads(fetch('publication-receipt.json'))
            live_hash = final.verify(BASE, live['edition'], expected=live, fetch=fetch)['homepage_sha256']
        receipts.prepare(site, edition=edition, current_edition=current, content_commit=commit,
                         request_id=run, bundle_sha256=p['bundle_sha256'],
                         results_sha256=p['results_sha256'],
                         protected_homepage_sha256=(live_hash if edition < current else None))


def check_served(folder, required):
    paths = sorted(folder.glob('interim-publication-receipt-*.json'))
    if {p.stem.removeprefix('interim-publication-receipt-') for p in paths} != set(required):
        raise dot.Invalid('missing or unexpected expected interim receipt')
    for p in paths:
        receipt = dot.read_json(p)
        for attempt in range(6):
            try:
                receipts.verify(receipt['edition'], expected=receipt, fetch=fetch)
                break
            except (OSError, ValueError):
                if attempt == 5:
                    raise
                time.sleep(10)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=('validate','prepare','verify'))
    p.add_argument('--base', default=os.environ.get('INTERIM_BASE'))
    p.add_argument('--site', type=Path, default=Path('site'))
    p.add_argument('--receipts', type=Path)
    p.add_argument('--required', default='[]')
    args = p.parse_args()
    root = Path.cwd()
    if args.mode == 'verify':
        check_served(args.receipts, json.loads(args.required))
    else:
        edits = changed(root,args.base)
        if edits:
            # No interim can displace or interfere with an exact active request.
            from safety_digest import dot_edition
            owner = dot_edition.validate(dot.read_json(root / dot_edition.PATH))
            if owner['pending'] is not None:
                raise dot.Invalid('reconcile the active weekly request before deploying an interim')
        if args.mode == 'validate':
            entries = weekly.load(root)
            for e in edits:
                verify_new(root,e,entries[e],args.base)
        else:
            if edits:
                expected(root,args.site,edits,os.environ['GITHUB_SHA'],os.environ['GITHUB_RUN_ID'])
            if os.environ.get('GITHUB_OUTPUT'):
                with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as file:
                    file.write('editions=' + json.dumps(edits, separators=(',', ':')) + '\n')
