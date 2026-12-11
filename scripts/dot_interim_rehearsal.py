"""Read-only hosted acceptance rehearsal; never commits, deploys, or acknowledges."""
import argparse
from pathlib import Path
import subprocess
import tempfile
import zipfile

import dot_interim_preview
from safety_digest import dot_continuation, dot_editorial_retry as editorial, dot_handoff as dot, dot_transport as transport

REPO = 'AI-Safety-Weekly/ai-safety-digest'


def require(condition, message):
    if not condition:
        raise dot.Invalid(message)


def verify_run(run, listing, source):
    commit = source['request_commit']
    ref = transport.artifact_reference(source['bundle'])
    require(
        (run.get('id'), run.get('path'), run.get('head_sha'), run.get('head_branch'),
         run.get('event'), run.get('status'), run.get('conclusion'), run.get('run_attempt'))
        == (ref['artifact_run_id'], '.github/workflows/dot-validation.yml', commit,
            'main', 'push', 'completed', 'success', source['attempt'])
        and all(run.get(k, {}).get('full_name') == REPO
                for k in ('repository', 'head_repository')),
        'source is not the exact successful repository run and attempt')
    matches = [a for a in listing.get('artifacts', []) if a.get('name') == ref['artifact_name']]
    require(len(matches) == 1, 'source artifact is missing or ambiguous')
    a = matches[0]
    require(a.get('id') == source['artifact_id'] and a.get('expired') is False
            and a.get('digest') == 'sha256:' + source['archive_sha256'],
            'source artifact ID, lifetime or digest mismatch')


def extract_checked(archive, expected_hash, out):
    require(dot.bytehash(archive.read_bytes()) == expected_hash, 'source ZIP byte digest mismatch')
    needed = {
        'bundle.json', 'transport-receipt.json', 'results-template.json',
        'checkpoints/collection-checkpoint.json',
    }
    with zipfile.ZipFile(archive) as z:
        files = {}
        for entry in z.infolist():
            if entry.is_dir() and entry.filename == 'checkpoints/':
                continue
            require(entry.filename in needed and entry.filename not in files
                    and (entry.external_attr >> 16) & 0o170000 in (0, 0o100000),
                    'unexpected or unsafe source archive member')
            files[entry.filename] = entry
        require(set(files) == needed and sum(v.file_size for v in files.values()) <= 256 * 1024**2,
                'incomplete or oversized source ZIP')
        for name, entry in files.items():
            dest = out / name
            dest.parent.mkdir(exist_ok=True, parents=True)
            dest.write_bytes(z.read(entry))


def rehearse(root, source, run, listing, archive, site, *, projection=None):
    verify_run(run, listing, source)
    checkpoint_path = 'checkpoints/collection-checkpoint.json'
    request_path = source['request_path']
    commit = source['request_commit']
    require(request_path.startswith('dot-requests/') and request_path.endswith('.json'),
            'not a source request path')
    request = dot.read_json(root / request_path)
    raw_request = subprocess.check_output(['git', '-C', str(root), 'show', f'{commit}:{request_path}'])
    require(raw_request == (root / request_path).read_bytes(), 'immutable request bytes changed')
    with tempfile.TemporaryDirectory(prefix='interim-rehearsal-') as scratch:
        data = Path(scratch)
        extract_checked(archive, source['archive_sha256'], data)
        bundle = transport.active_artifact(data, source['bundle'])
        receipt = dot.read_json(data / 'transport-receipt.json')
        require(
            receipt.get('request_sha256') == dot.digest(request)
            and all(receipt.get(k) == request.get(k) for k in ('base_commit', 'mode', 'run_id'))
            and receipt.get('repository') == REPO
            and receipt.get('candidate_count') == len(bundle['candidates'])
            and receipt.get('artifact_run_id') == source['bundle']['artifact_run_id'],
            'artifact does not prove the exact source request or candidate set')
        checkpoint = dot.read_json(data / checkpoint_path)
        if 'results' in source:
            results_ref = source['results']
            verified = transport.load_results(root, results_ref)
            dot_continuation.plan(bundle, verified, checkpoint, now=source['at'])
            counts = None
        else:
            result_check = dot.read_json(transport.input_file(root, source['rehearsal']))
            prior = transport.load_results(root, result_check['base_results'])
            results_ref = result_check['next_results']
            advanced = transport.load_results(root, results_ref)
            shard = transport.input_file(root, source['reviewed_shard'])
            intent = result_check['reservation']['intent']
            rebuilt, counts = editorial.finish(
                result_check['reservation'], bundle, prior, checkpoint, dot.read_json(shard),
                edition=intent['edition'], revision=intent['revision'], now=source['at'],
                readback_sha256=dot.bytehash(shard.read_bytes()))
            require(rebuilt == advanced and counts == result_check['counts'],
                    'reconciled editorial result does not match the durable manifest')
        bulletin = dot_interim_preview.build(root, data, source['bundle'], results_ref, site)
        require(counts is None or bulletin['counts'] == counts, 'rendered candidate counts changed')
        counts = bulletin['counts']
        if projection is not None:
            dot.write_json(projection, bulletin)
        return {'kind': 'hosted_interim_rehearsal', 'published': False,
                'source_artifact_id': source['artifact_id'], 'edition': bulletin['edition'],
                'counts': counts,
                'homepage_sha256': dot.bytehash((site / 'index.html').read_bytes()),
                'edition_sha256': dot.bytehash(
                    (site / f"digest-{bulletin['edition']}" / 'index.html').read_bytes())}


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    for key in ('manifest', 'run', 'artifacts', 'archive', 'site', 'receipt'):
        p.add_argument('--' + key, type=Path, required=True)
    p.add_argument('--projection', type=Path)
    args = p.parse_args()
    output = rehearse(Path.cwd(), dot.read_json(args.manifest), dot.read_json(args.run),
                      dot.read_json(args.artifacts), args.archive, args.site, projection=args.projection)
    dot.write_json(args.receipt, output)
