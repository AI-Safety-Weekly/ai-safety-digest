"""Prepare a read-only late evidence preview against a verified Pages interim.

This is intentionally not a writer or a hosted deployment input. Authenticate
GitHub API metadata/artifacts outside the command using the supported connector.
"""
import argparse
import copy
from pathlib import Path
import re
import subprocess
import tempfile
from zipfile import ZipFile

import dot_interim_receipt as pages
import dot_interim_rehearsal as rehearsal
import dot_interim_release as release
import dot_resume_editorial as editorial
from safety_digest import dot_continuation, dot_edition, dot_handoff as dot
from safety_digest import dot_interim, dot_transport as transport, source_contract


def fetch_arxiv_v1(url):
    """Only an exact original arXiv HTML URL; don't follow an unverified redirect."""
    import requests
    from bs4 import BeautifulSoup
    from safety_digest import lab_collector
    # The caller also derives this URL from the immutable candidate identity.
    if not re.fullmatch(r'https://arxiv\.org/html/[0-9]{4}\.[0-9]{4,5}v1', url):
        raise dot.Invalid('body URL must be the exact original arXiv HTML route')
    try:
        with requests.get(url, timeout=12, allow_redirects=False, stream=True,
                          headers={'User-Agent': lab_collector.USER_AGENT}) as response:
            if response.status_code in {401, 403, 407, 429}:
                raise dot.Invalid(f"arXiv returned HTTP {response.status_code}; stop the batch "
                                  f"and honor Retry-After: {response.headers.get('Retry-After', 'not supplied')!r}")
            if response.status_code != 200:
                return ''
            fragments, total = [], 0
            for fragment in response.iter_content(chunk_size=16384):
                total += len(fragment)
                if total > 3 * 1024**2:
                    return ''
                fragments.append(fragment)
    except requests.RequestException:
        return ''
    soup = BeautifulSoup(b''.join(fragments), 'html.parser')
    for tag in soup(lab_collector._NON_CONTENT_TAGS):
        tag.decompose()
    article = soup.find('article') or soup.find('main')
    return re.sub(r'\s+', ' ', article.get_text(' ', strip=True))[:12000] if article else ''


def prepare(bundle, results, checkpoint, review_additions, deep_read_ids, *, now, fetch=None):
    """Enrich only unresolved items, never modify the source capture/window."""
    plan = dot_continuation.plan(bundle, results, checkpoint, now=now)
    due = set(plan['editorial_due'])
    old_proofs = bundle['collection'].get('primary_review', {})
    source_contract.validate_reviews(bundle, old_proofs)
    if not isinstance(review_additions, dict):
        raise dot.Invalid('primary additions must be an object')
    if not isinstance(deep_read_ids, list) or any(not isinstance(i, str) for i in deep_read_ids):
        raise dot.Invalid('invalid explicit deep-read IDs')
    target = set(deep_read_ids)
    touched = target | set(review_additions)
    if (not 1 <= len(touched) <= 20 or len(target) != len(deep_read_ids)
            or not touched <= due or set(review_additions) & old_proofs.keys()):
        raise dot.Invalid('late work must be bounded, unresolved and cannot replace prior primary proof')
    source_contract.validate_reviews(bundle, review_additions)
    proofs = {**old_proofs, **review_additions}
    items = {c['id']: c for c in bundle['candidates']}
    start = dot.utc(bundle['collection']['window_start'])
    end = dot.utc(bundle['collection']['window_end'])
    original_urls = set()
    for ident in touched:
        p = proofs.get(ident)
        if p is None or dot.utc(p['checked_at']) > dot.utc(now):
            raise dot.Invalid('late evidence needs a dated and verified primary proof')
        when = dot.utc(p['published_at'])
        if when > dot.utc(p['checked_at']):
            raise dot.Invalid('publication time follows its evidence check')
        if p['kind'] == 'new' and not start <= when <= end:
            raise dot.Invalid('new publication is outside the frozen window')
        if ident in target and (p['kind'] != 'new' or items[ident]['body']['status'] != 'not_attempted'):
            raise dot.Invalid('deep reads require an eligible original and no prior attempt')
        if ident in target:
            paper = items[ident]['paper']
            arxiv_id = paper.get('arxiv_id') or ''
            if (paper.get('source') != 'arxiv' or not re.fullmatch(r'[0-9]{4}\.[0-9]{4,5}', arxiv_id)
                    or paper['url'] != f'https://arxiv.org/abs/{arxiv_id}'):
                raise dot.Invalid('preview body retrieval is limited to original arXiv articles')
            original_urls.add(f'https://arxiv.org/html/{arxiv_id}v1')

    # dot.enrich enumerates latest/v1/v2 for compatibility. No network request
    # can leave this set; preserve a recorded original attempt even if it fails.
    get_body = fetch or fetch_arxiv_v1
    def pinned_fetch(url):
        return get_body(url) if url in original_urls else ''

    enriched, _ = dot.enrich(bundle, results, fetch=pinned_fetch, requested_ids=deep_read_ids)
    # dot.enrich records the last fallback URL if all responses are empty.
    # The only actual network attempt was v1, so correct the attempted URL in
    # both frozen fields before resealing. The model-visible input is unchanged.
    not_retrieved = {}
    for candidate in enriched['candidates']:
        if candidate['id'] in target and candidate['body']['status'] == 'unavailable':
            original = f"https://arxiv.org/html/{candidate['paper']['arxiv_id']}v1"
            candidate['body']['url'] = original
            not_retrieved[candidate['id']] = original
    for attempt in enriched['collection']['enrichment_records']:
        if attempt['id'] in not_retrieved:
            attempt['url'] = not_retrieved[attempt['id']]
    # Bind recorded attempts to this batch's supplied UTC observation. This
    # makes replay of the exact captured body independent of wall-clock time.
    observed = dot.utc(now).isoformat()
    for candidate in enriched['candidates']:
        if candidate['id'] in target:
            candidate['body']['fetched_at'] = observed
    for attempt in enriched['collection']['enrichment_records']:
        if attempt['id'] in target:
            attempt['fetched_at'] = observed
    enriched['collection']['primary_review'] = copy.deepcopy(proofs)
    enriched = dot.validate_bundle(dot.seal({k: v for k, v in enriched.items() if k != 'bundle_sha256'}))
    if [c['id'] for c in enriched['candidates']] != [c['id'] for c in bundle['candidates']]:
        raise dot.Invalid('late enrichment changed the candidate set')
    for field in ('run_at','days','git_commit','files','dependencies','state_rows','system_prompt','suppressed','forced_keys'):
        if enriched[field] != bundle[field]:
            raise dot.Invalid('late enrichment changed the frozen basis')
    for c in enriched['candidates']:
        previous = items[c['id']]
        if c['paper'] != previous['paper'] or (c['id'] not in target and c != previous):
            raise dot.Invalid('late enrichment changed an unrequested input')
    omitted = {'primary_review', 'enrichment_records'}
    collection_policy = lambda value: {k:v for k,v in value['collection'].items() if k not in omitted}
    if collection_policy(enriched) != collection_policy(bundle):
        raise dot.Invalid('late enrichment changed collection coverage')
    prior_results = {d['id']:d for d in results['decisions']}
    rebased = dot.template(enriched)
    for n, c in enumerate(enriched['candidates']):
        if c['id'] not in touched:
            rebased['decisions'][n] = copy.deepcopy(prior_results[c['id']])
        else:
            rebased['decisions'][n]['reason'] = 'Late evidence staged; requires an explicit editorial disposition.'
    rebased['summaries'] = copy.deepcopy(results['summaries'])
    before = dot_interim.prepare(bundle, results)
    after = dot_interim.prepare(enriched, rebased)
    if (before['items'] != after['items'] or before['counts'] != after['counts']
            or before['source_coverage'] != after['source_coverage']):
        raise dot.Invalid('an evidence preview cannot alter listed items, counts or coverage')
    return enriched, rebased


def expected_receipt(root, edition, archive, run, jobs, artifact, artifact_id, *, entry_commit=None):
    """Bind the persisted overlay to the exact successful Pages job and ZIP."""
    if not re.fullmatch(r'[0-9]{4}-W[0-9]{2}', edition):
        raise dot.Invalid('invalid edition')
    if (run.get('head_branch') != 'main' or run.get('event') != 'push'
            or run.get('path') != '.github/workflows/design-pages.yml'
            or run.get('status') != 'completed' or run.get('conclusion') != 'success'
            or any(run.get(k, {}).get('full_name') != rehearsal.REPO
                   for k in ('repository', 'head_repository'))):
        raise dot.Invalid('exact successful Pages run required')
    required = {'Verify newly served interim edition and archive','Verify exact rebuilt publication'}
    verified = []
    for job in jobs.get('jobs', []):
        if (job.get('name') == 'deploy' and job.get('conclusion') == 'success'
                and job.get('run_id') == run['id'] and job.get('head_sha') == run['head_sha']
                and job.get('run_attempt') == run['run_attempt']
                and required <= {s['name'] for s in job.get('steps', []) if s.get('conclusion') == 'success'}):
            verified.append(job)
    if len(verified) != 1:
        raise dot.Invalid('exact live verification steps did not pass')
    matches = [a for a in artifact.get('artifacts', []) if a.get('name') == 'expected-publication-receipt']
    if (len(matches) != 1 or matches[0].get('id') != artifact_id
            or matches[0].get('expired') is not False
            or matches[0].get('workflow_run', {}).get('id') != run['id']
            or matches[0].get('workflow_run', {}).get('head_sha') != run['head_sha']
            or archive.stat().st_size > 2 * 1024**2
            or matches[0].get('digest') != 'sha256:' + dot.bytehash(archive.read_bytes())):
        raise dot.Invalid('expected Pages receipt artifact ID, lifetime or digest mismatch')
    name = f'interim-publication-receipt-{edition}.json'
    with ZipFile(archive) as z:
        pick = [x for x in z.infolist() if x.filename == name]
        if len(pick) != 1 or pick[0].file_size > 64 * 1024:
            raise dot.Invalid('ambiguous or oversized Pages receipt')
        receipt = pages._parse(z.read(pick[0]))
    rel = f'weekly-interims/{edition}.json'
    commit = run['head_sha']
    if not re.fullmatch('[0-9a-f]{40}', commit):
        raise dot.Invalid('exact deployed commit required')
    if (receipt.get('request_id') != str(run['id']) or receipt.get('content_commit') != commit
            or subprocess.check_output(['git','-C',str(root),'show',f'{commit}:{rel}']) != (
                subprocess.check_output(['git','-C',str(root),'show',f'{entry_commit}:{rel}'])
                if entry_commit else (root / rel).read_bytes())):
        raise dot.Invalid('Pages receipt does not bind the currently recorded interim')
    return receipt


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--edition', required=True)
    p.add_argument('--receipt-artifact-id', type=int, required=True)
    for name in ('source-zip','source-run','source-artifacts','pages-run','pages-jobs',
                 'pages-artifacts','receipt-zip','primary-reviews','deep-read-ids','out'):
        p.add_argument('--' + name, type=Path, required=True)
    args = p.parse_args()
    root = Path.cwd().resolve()
    out = args.out.resolve()
    if out.exists() or out == root or root in out.parents:
        raise dot.Invalid('output must be a new directory outside the repository')
    receipt = expected_receipt(root, args.edition, args.receipt_zip, dot.read_json(args.pages_run),
                               dot.read_json(args.pages_jobs), dot.read_json(args.pages_artifacts),
                               args.receipt_artifact_id)
    pages.verify(args.edition, expected=receipt, fetch=release.fetch)
    owner_bytes = (root / dot_edition.PATH).read_bytes()
    owner = dot_edition.validate(dot.read_json(root / dot_edition.PATH))
    now = dot_edition.now_utc().isoformat()
    if owner['pending'] is not None or owner['status'] == 'active' or args.edition > owner['edition_id']:
        raise dot.Invalid('late preview cannot use a live or future ordinary edition')
    with tempfile.TemporaryDirectory(prefix='late-evidence-') as scratch:
        work = Path(scratch)
        src = work / 'source'
        src.mkdir()
        run, art = dot.read_json(args.source_run), dot.read_json(args.source_artifacts)
        prior, proof, bundle, checkpoint, _, results = editorial.inputs(root, args.edition, args.source_zip, run, art, src)
        if (receipt['bundle_sha256'] != bundle['bundle_sha256']
                or receipt['results_sha256'] != dot.digest(results)):
            raise dot.Invalid('live receipt does not bind the late-evidence checkpoint')
        rehearsal.rehearse(root, proof, run, art, args.source_zip, work/'rehearsal')
        enriched, rebased = prepare(bundle, results, checkpoint, dot.read_json(args.primary_reviews),
                                    dot.read_json(args.deep_read_ids), now=now)
        if (root / dot_edition.PATH).read_bytes() != owner_bytes:
            raise dot.Invalid('ordinary ownership changed during late preview')
        # Preserve source checkpoint bytes for review; the special receipt cannot be
        # consumed as a transport artifact or used to authorize Pages publication.
        raw_checkpoint = (src / 'checkpoints/collection-checkpoint.json').read_bytes()
        out.mkdir()
        (out / 'collection-checkpoint.json').write_bytes(raw_checkpoint)
        for name, value in [('bundle.json', enriched), ('editorial-input.json', rebased)]:
            dot.write_json(out/name, value)
        dot.write_json(out/'late-preview-receipt.json', {
            'schema_version':1, 'kind':'unpublished_late_evidence_preview', 'published':False,
            'edition':args.edition, 'source_pages_run':receipt['request_id'],
            'source_bundle':bundle['bundle_sha256'], 'preview_bundle':enriched['bundle_sha256'],
            'source_results':receipt['results_sha256'], 'preview_results':dot.digest(rebased),
            'checkpoint_file_sha256':dot.bytehash(raw_checkpoint),
            'source_window_end':bundle['run_at'], 'retrieved_at':now,
        })


if __name__ == '__main__':
    main()
