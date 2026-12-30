"""Strict post-cutoff promotion of the latest authenticated interim.

This is a separate, single-request fence. It never reopens the ordinary owner,
changes its deadline, modifies an interim, or re-collects/reclassifies anything.
Only an already complete, independently verified interim can enter this path.
"""
from datetime import datetime, timezone
import argparse
import os
from pathlib import Path
import re
import subprocess
import tempfile

import dot_late_evidence_transport as late
import dot_interim_release as release
import dot_publish as publisher
import dot_weekly_interims as weekly
from safety_digest import dot_edition, dot_handoff as dot

REQUEST = r'dot-late-final-requests/[A-Za-z0-9_-]{1,80}\.json'


def require(ok, message):
    if not ok:
        raise dot.Invalid(message)


def request_at(root, path, commit):
    require(isinstance(path, str) and re.fullmatch(REQUEST, path),
            'invalid late-final request path')
    q = late.parse(late.read_git(root, commit, path))
    dot.keys(q, {'schema_version', 'run_id', 'mode', 'edition', 'base_commit',
                 'pages_run_id', 'pages_artifact_id'}, 'late-final request')
    require(type(q['schema_version']) is int and q['schema_version'] == 1,
            'unsupported late-final request schema')
    require(q['mode'] in ('validate', 'publish') and
            isinstance(q['run_id'], str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,79}', q['run_id']),
            'invalid late-final mode or run ID')
    late.pages._paths(q['edition'])
    late.num(q['pages_run_id']); late.num(q['pages_artifact_id'])
    require(late.changes(root, q['base_commit'], commit) == [f'A\t{path}'] and
            late.transport.git(root, 'rev-parse', commit + '^') == q['base_commit'],
            'late-final request must be the sole new file in its exact parent commit')
    return q


def owner(root, q, now=None):
    """Strictly latest failed ordinary edition; older windows may not advance seen state."""
    state = dot_edition.validate(late.parse(late.read_git(root, q['base_commit'], dot_edition.PATH)))
    require(state == dot_edition.validate(dot.read_json(Path(root) / dot_edition.PATH)) and
            state['status'] == 'failed' and state['pending'] is None and
            state['edition_id'] == q['edition'],
            'late-final requires the same latest failed ordinary edition, with no pending work')
    require((now or datetime.now(timezone.utc)) >= dot.utc(state['deadline_at']),
            'late-final is not available before the ordinary deadline')
    require(state['bundle'] is not None, 'no authenticated ordinary source capture')
    return state


def latest_interim(root, q):
    entries = weekly.load(root)
    require(q['edition'] in entries and max(entries) == q['edition'],
            'late-final may only promote the latest interim')
    finals = [p.stem.removeprefix('digest-') for p in (Path(root) / 'docs').glob('digest-*.md')
              if re.fullmatch(weekly.WEEK, p.stem.removeprefix('digest-'))]
    require(all(w < q['edition'] for w in finals),
            'edition already finalized or a newer final exists')
    entry = late.entry_at(root, q['edition'], q['base_commit'])
    require(entries[q['edition']] == entry and entry['projection']['counts']['pending_review'] == 0
            and entry['projection']['counts']['reviewed'] == entry['projection']['counts']['collected']
            and entry['projection']['incomplete_source_parts'] == [],
            'late-final requires every candidate reviewed and all required sources complete')
    return entry


def audit_for(q, path, commit, state, entry, page):
    p = entry['projection']
    return {'schema_version': 1, 'kind': 'late_final_recovery', 'deadline_miss': True,
            'edition': q['edition'], 'anchor': state['anchor'], 'deadline_at': state['deadline_at'],
            'ordinary_state_sha256': dot.digest(state), 'request_path': path,
            'request_commit': commit, 'request_sha256': dot.digest(q),
            'interim_entry_sha256': dot.digest(entry), 'interim_pages_run_id': q['pages_run_id'],
            'interim_pages_artifact_id': q['pages_artifact_id'], 'interim_receipt_sha256': dot.digest(page),
            'bundle_sha256': p['bundle_sha256'], 'results_sha256': p['results_sha256']}


def authenticate(root, path, commit, scratch, *, api=late.gh, fetch=release.fetch, now=None, allow_committed=False):
    """Replay all immutable evidence and verify the exact live interim before strict validation."""
    root = Path(root).resolve()
    q = request_at(root, path, commit)
    require(late.transport.git(root, 'rev-parse', 'HEAD') == commit and
            not publisher.git(root, 'status', '--porcelain', '--untracked-files=no').strip(),
            'late-final requires the clean exact request checkout')
    state = owner(root, q, now)
    entry = latest_interim(root, q)
    current = publisher.remote_head(root)
    if current != commit:
        require(allow_committed, 'main moved; revalidate exact interim and create a new request')
        committed_receipt(root, q, commit, current)

    page = late.verified_page(root, q, entry, scratch, api, fetch)
    data = scratch / 'source-lineage'; data.mkdir()
    source, b, results, _ = late.resolve(root, q['edition'], q['base_commit'], data, api)
    require(source['bundle'] == state['bundle'], 'late evidence is not derived from the ordinary source capture')
    require(b['run_at'] == state['anchor'] and b['days'] == state['days'],
            'late-final research window differs from ordinary edition')
    require(dot.provenance(root) == b['files'] and dot.snapshot_rows(root / 'state.db') == b['state_rows']
            and dot_edition.basis(root) == state['basis_sha256'],
            'frozen provenance or seen state changed; late-final cannot overwrite history')
    # Do not rely on the interim counts alone. Enforce the identical production
    # decision, source, primary/date/identity, deep-read, theme and continuity gates.
    dot.validate_for_publication(b, results)
    audit = audit_for(q, path, commit, state, entry, page)
    require(audit['bundle_sha256'] == b['bundle_sha256'] and audit['results_sha256'] == dot.digest(results),
            'authenticated evidence differs from interim')
    guard(root, q, commit, audit, allow_committed=allow_committed)
    return q, b, results, audit


def committed_receipt(root, q, request_commit, content_commit):
    """Accept only the immediate publication child, never an arbitrary descendant."""
    require(late.transport.git(root, 'rev-parse', content_commit + '^') == request_commit,
            'late-final request is superseded by another main writer')
    receipt_path = f".dot-receipts/{q['run_id']}.json"
    receipt = publisher.read_remote_receipt(root, content_commit, receipt_path)
    require(receipt is not None, 'main changed without this exact late-final receipt')
    audit = receipt.get('late_final')
    require(isinstance(audit, dict) and audit.get('request_commit') == request_commit
            and audit.get('request_sha256') == dot.digest(q) and receipt.get('base_commit') == request_commit
            and receipt.get('synthetic_fixture') is False, 'late-final committed receipt does not bind request')
    changes = [line.split('\t', 1)[1] for line in late.changes(root, request_commit, content_commit)]
    require(receipt_path in changes and all(x.startswith('docs/') or x in {'state.db', receipt_path} for x in changes),
            'late-final content commit includes an unexpected mutation')
    paths = set(publisher.git(root, 'ls-tree', '-r', '--name-only', content_commit,
                              '--', 'docs', 'state.db', 'mkdocs.yml').decode().splitlines())
    require(paths == set(receipt['published_files']), 'late-final publication snapshot membership changed')
    for name, expected_hash in receipt['published_files'].items():
        publisher.checked_path(name)
        require(dot.bytehash(late.read_git(root, content_commit, name)) == expected_hash,
                'late-final publication snapshot bytes changed')
    require(f'docs/digest-{q["edition"]}.md' in paths, 'missing final edition')
    return receipt


def guard(root, q, commit, audit, *, allow_committed=False):
    owner(root, q)
    require(late.transport.git(root, 'rev-parse', 'HEAD') == commit and
            dot.digest(late.entry_at(root, q['edition'], commit)) == audit['interim_entry_sha256'],
            'late-final request lost its exact current main fence')
    current = publisher.remote_head(root)
    if current != commit:
        require(allow_committed, 'late-final request lost its exact current main fence')
        receipt = committed_receipt(root, q, commit, current)
        require(receipt['late_final'] == audit, 'late-final replay does not match authenticated audit')


def deploy_guard(root, path, request_commit, content_commit):
    """Allow same-job deploy retry only for exactly its still-current final content."""
    q = request_at(root, path, request_commit)
    require(q['mode'] == 'publish' and
            late.transport.git(root, 'rev-parse', 'HEAD') == content_commit and
            publisher.remote_head(root) == content_commit and
            late.transport.git(root, 'rev-parse', content_commit + '^') == request_commit,
            'late-final deployment is superseded or not the exact committed request')
    state = owner(root, q)
    receipt = committed_receipt(root, q, request_commit, content_commit)
    audit = receipt.get('late_final')
    require(isinstance(audit, dict), 'missing late-final audit')
    entry = late.entry_at(root, q['edition'], q['base_commit'])
    dot.keys(audit, set(audit_for(q, path, request_commit, state, entry, {})), 'late-final audit')
    expected = audit_for(q, path, request_commit, state, entry, {})
    # The independent validation/publish job authenticated the Pages ZIP, and its
    # exact hash is retained in the committed audit. No live interim need remain
    # after a successful final deployment. Recheck all other binding fields here.
    expected['interim_receipt_sha256'] = audit['interim_receipt_sha256']
    require(isinstance(expected['interim_receipt_sha256'], str) and
            re.fullmatch(r'[0-9a-f]{64}', expected['interim_receipt_sha256']) and audit == expected and
            receipt.get('base_commit') == request_commit and receipt.get('synthetic_fixture') is False and
            receipt.get('bundle_sha256') == audit['bundle_sha256'] and
            receipt.get('candidate_count') == entry['projection']['counts']['collected'],
            'late-final audit does not bind deployed content to exact request')



def publication_enabled(q, env=None):
    env = os.environ if env is None else env
    return (env.get('DOT_PUBLISH_ENABLED') == 'true'
            and env.get('DOT_REPLACE_GEMINI') == 'true'
            and env.get('GITHUB_EVENT_NAME') == 'push'
            and env.get('GITHUB_REF') == 'refs/heads/main'
            and env.get('GITHUB_REPOSITORY') == late.rehearsal.REPO
            and q['mode'] == 'publish')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--phase', choices=('metadata', 'validate', 'publish', 'deploy-guard'), required=True)
    parser.add_argument('--before'); parser.add_argument('--request')
    parser.add_argument('--request-commit'); parser.add_argument('--content-commit')
    parser.add_argument('--out', type=Path)
    a = parser.parse_args()
    root = Path.cwd().resolve()
    try:
        if a.phase == 'deploy-guard':
            deploy_guard(root, a.request, a.request_commit, a.content_commit)
            return
        commit = late.exact_sha(os.environ['GITHUB_SHA'])
        if a.phase == 'metadata':
            edits = late.changes(root, a.before, commit)
            require(len(edits) == 1 and edits[0].startswith('A\t'),
                    'exactly one late-final request required')
            path = edits[0][2:]
            q = request_at(root, path, commit)
            require(q['base_commit'] == a.before, 'request must bind exact pre-push main')
            publisher.outputs({'mode': q['mode'], 'request_path': path})
            return
        require(a.out is not None and not a.out.exists() and a.out.resolve() != root
                and root not in a.out.resolve().parents, 'new scratch output required outside checkout')
        with tempfile.TemporaryDirectory(prefix='dot-late-final-') as temp:
            q, b, results, audit = authenticate(root, a.request, commit, Path(temp),
                                                allow_committed=a.phase == 'publish')
            if a.phase == 'validate':
                a.out.mkdir()
                dot.stage_import(root, b, results, a.out / 'stage')
                publisher.site_build(a.out / 'stage', a.out / 'site', root)
                guard(root, q, commit, audit)
                dot.write_json(a.out / 'late-final-validation.json', audit)
                publisher.outputs({'strict_build_passed': True, 'deploy': False})
            else:
                enabled = publication_enabled(q)
                result = publisher.publish(root, b, results, q['run_id'], a.out, enabled=enabled,
                                           lease_guard=lambda: guard(root, q, commit, audit, allow_committed=True), late_final=audit)
                publisher.bind_publication_receipt(a.out, b, result, q['run_id'])
                dot.write_json(a.out / 'publication-result.json', result)
                publisher.outputs(result)
    except (dot.Invalid, OSError, KeyError, TypeError, subprocess.CalledProcessError) as e:
        parser.exit(2, f'Blocked: {e}\n')


if __name__ == '__main__':
    main()
