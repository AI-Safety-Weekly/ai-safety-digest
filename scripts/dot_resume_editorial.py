"""Prepare a bounded editorial continuation. Never writes a ref or calls a model."""
import argparse
from pathlib import Path
import re
import tempfile

import dot_interim_rehearsal as rehearsal
import dot_weekly_interims as weekly
from safety_digest import dot_edition, dot_editorial_retry as editor
from safety_digest import dot_handoff as dot, dot_transport as transport


def result_ref(root, proof):
    if 'results' in proof:
        return proof['results']
    checked = dot.read_json(transport.input_file(root, proof['rehearsal']))
    return checked['next_results']


def put(root, path, value):
    raw = dot.canonical(value) + b'\n'
    with (root / path).open('xb') as file:
        file.write(raw)
    return {'path': path, 'sha256': dot.bytehash(raw)}


def inputs(root, edition, archive, run, listing, temp):
    active = dot_edition.validate(dot.read_json(root / dot_edition.PATH))
    if active['pending'] is not None or active['status'] == 'active':
        raise dot.Invalid('reconcile the ordinary publisher before resuming an interim')
    old = weekly.load(root)[edition]
    if (root / 'docs' / f'digest-{edition}.md').exists():
        raise dot.Invalid('edition already has a final')
    proof = dot.read_json(transport.input_file(root, old['proof']))
    rehearsal.verify_run(run, listing, proof)
    rehearsal.extract_checked(archive, proof['archive_sha256'], temp)
    bundle = transport.active_artifact(temp, proof['bundle'])
    checkpoint = dot.read_json(temp / 'checkpoints/collection-checkpoint.json')
    ref = result_ref(root, proof)
    previous = transport.load_results(root, ref)
    if old['projection']['results_sha256'] != dot.digest(previous):
        raise dot.Invalid('interim results no longer match the published projection')
    return old, proof, bundle, checkpoint, ref, previous


def stage(root, folder, edition, old, proof, bundle, checkpoint, ref,
          previous, reservation, decisions, now):
    if not re.fullmatch(r'dot-inputs/' + re.escape(edition) + r'-[A-Za-z0-9_-]+', folder):
        raise dot.Invalid('a new edition-qualified dot-inputs directory is required')
    if 'manifest' not in ref:
        raise dot.Invalid('continuation requires a sharded base results manifest')
    if dot.digest(previous) != old['projection']['results_sha256']:
        raise dot.Invalid('published interim results changed')
    reviewed_hash = dot.bytehash(dot.canonical(decisions) + b'\n')
    advanced, counts = editor.finish(
        reservation, bundle, previous, checkpoint, decisions, edition=edition,
        revision=reservation['intent']['revision'], now=now, readback_sha256=reviewed_hash)
    (root / folder).mkdir()
    try:
        manifest = dot.read_json(transport.input_file(root, ref['manifest']))
        next_shards = []
        offset = 0
        for n, prior in enumerate(manifest['decision_shards']):
            before = dot.read_json(transport.input_file(root, prior))
            after = advanced['decisions'][offset:offset + len(before)]
            next_shards.append(prior if before == after else put(root, f'{folder}/decisions-{n:03d}.json', after))
            offset += len(before)
        assert offset == len(advanced['decisions'])
        manifest['decision_shards'] = next_shards
        manifest['summaries'] = advanced['summaries']
        next_ref = {'manifest': put(root, f'{folder}/manifest.json', manifest)}
        shard_ref = put(root, f'{folder}/reviewed.json', decisions)
        rehearsal_ref = put(root, f'{folder}/advance.json', {
            'base_results': ref, 'next_results': next_ref,
            'reservation': reservation, 'counts': counts,
        })
        keys = ('archive_sha256','artifact_id','attempt','request_commit','request_path','bundle')
        spec = {key: proof[key] for key in keys}
        spec.update(at=now, rehearsal=rehearsal_ref, reviewed_shard=shard_ref)
        proof_ref = put(root, f'{folder}/proof.json', spec)
    except BaseException:
        # The directory is unique, and was created by this operation only.
        import shutil
        shutil.rmtree(root / folder)
        raise
    return proof_ref


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('mode', choices=('reserve', 'stage'))
    for k in ('archive', 'run', 'artifacts'):
        p.add_argument('--' + k, type=Path, required=True)
    for k in ('edition', 'now'):
        p.add_argument('--' + k, required=True)
    p.add_argument('--revision', type=int)
    p.add_argument('--ids', type=Path)
    p.add_argument('--reservation', type=Path, required=True)
    p.add_argument('--reviewed', type=Path)
    p.add_argument('--folder')
    p.add_argument('--proof-reference', type=Path)
    args = p.parse_args()
    root = Path.cwd()
    with tempfile.TemporaryDirectory(prefix='dot-resume-editorial-') as temp:
        old, proof, bundle, cp, ref, previous = inputs(
            root, args.edition, args.archive, dot.read_json(args.run),
            dot.read_json(args.artifacts), Path(temp))
        if args.mode == 'reserve':
            if args.ids is None or args.revision is None:
                p.error('reserve needs --ids and --revision')
            result = editor.reserve(bundle, previous, cp, edition=args.edition,
                                    revision=args.revision,
                                    candidate_ids=dot.read_json(args.ids), now=args.now)
            with args.reservation.open('xb') as file:
                file.write(dot.canonical(result) + b'\n')
        else:
            if None in (args.reviewed, args.folder, args.proof_reference):
                p.error('stage needs --reviewed, --folder and --proof-reference')
            with args.proof_reference.open('xb') as output:
                result = stage(root, args.folder, args.edition, old, proof, bundle, cp, ref,
                               previous, dot.read_json(args.reservation),
                               dot.read_json(args.reviewed), args.now)
                output.write(dot.canonical(result) + b'\n')


if __name__ == '__main__':
    main()
