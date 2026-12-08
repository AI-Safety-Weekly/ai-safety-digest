"""Pure interim-edition projection. No Git updates, deployment, or seen-state writes."""
import base64
from datetime import timedelta
from html import escape

import yaml

from . import dot_handoff as dot, source_contract as contract


def prepare(bundle, results):
    """Validate all supplied dispositions and project only individually verified picks.

    The caller must independently verify hosted artifact/transport provenance before
    using this projection. The full-edition publisher and its gates are unchanged.
    """
    decisions = dot.validate_results(bundle, results, require_listed_proofs=True)
    health = bundle['collection']
    coverage = health.get('source_contract', {})
    if (not contract.configured(bundle['files']) or coverage.get('id') != contract.CONFIG['id']
            or coverage.get('original_full_edition_complete') is not False):
        raise dot.Invalid('interim requires frozen primary source contract')
    if (health.get('synthetic_fixture', False) is not False
            or health.get('requires_recollection')
            or health.get('reconciliation', {}).get('missing_ids')):
        raise dot.Invalid('interim requires real, reconciled candidate identities')
    end = dot.utc(bundle['run_at'])
    start = end - timedelta(days=7)
    if (bundle['days'] != 7 or end.weekday() != 6 or
            (end.hour, end.minute, end.second, end.microsecond) != (10, 17, 0, 0)
            or dot.utc(health['window_start']) != start or dot.utc(health['window_end']) != end):
        raise dot.Invalid('interim must match the original Sunday window')
    week = end.isocalendar()
    completed = sum(d['status'] == 'complete' for d in decisions.values())
    files = bundle['files']
    labs = yaml.safe_load(base64.b64decode(files.get('config/lab_sources.yml', 'c291cmNlczogW10='))) or {}
    required = {'arxiv', 'hn'} | {'lab:' + lab['name'] for lab in labs['sources'] if not lab.get('disabled')}
    parts = coverage.get('primary_parts', {})
    supplied = {}
    for key in sorted(required):
        part = parts.get(key)
        if part is None:
            supplied[key] = {'status': 'missing', 'record_count': None}
        elif type(part.get('complete')) is not bool or type(part.get('record_count')) is not int or part['record_count'] < 0:
            raise dot.Invalid('invalid primary source accounting')
        else:
            supplied[key] = {'status': 'complete' if part['complete'] else 'incomplete',
                             'record_count': part['record_count']}
    roster = yaml.safe_load(base64.b64decode(files['config/authors.yml']))
    people = list(dict.fromkeys(p['name'] for tier in ('auto_admit', 'review_carefully') for p in roster[tier]))
    picks = []
    for candidate in bundle['candidates']:
        ident = candidate['id']
        decision = decisions[ident]
        if decision['status'] != 'complete' or not dot.listed(decision['classification']):
            continue
        c = decision['classification']
        picks.append({
            'id': ident, 'title': candidate['paper']['title'],
            'url': dot.safe_url(candidate['paper']['url']),
            'published_at': health['primary_review'][ident]['published_at'],
            'summary': c['summary'], 'key_points': c['key_points'],
            'body_status': candidate['body']['status'],
            'tier': 'capabilities' if c['capability'] else c['relevance'],
        })
    tier_order = {'high': 0, 'capabilities': 1, 'medium': 2, 'low': 3}
    picks.sort(key=lambda item: tier_order[item['tier']])
    return {
        'schema_version': 1, 'edition': f'{week.year}-W{week.week:02}',
        'status': 'interim', 'full_edition_complete': False,
        'window_start': start.isoformat(), 'window_end': end.isoformat(),
        'bundle_sha256': bundle['bundle_sha256'], 'results_sha256': dot.digest(results),
        'counts': {'collected': len(decisions), 'reviewed': completed,
                   'pending_review': len(decisions) - completed, 'listed': len(picks)},
        'source_coverage': {'contract': contract.CONFIG['id'], 'primary_parts': supplied,
                            'semantic_scholar': 'incomplete', 'openalex': 'not_queried',
                            'people': [{'name': name, 'arxiv_identity': 'unchecked',
                                        'official_identity': 'unchecked', 'openalex': 'unchecked'}
                                       for name in people]},
        'incomplete_source_parts': [k for k, v in supplied.items() if v['status'] != 'complete'],
        'items': picks,
    }


def render(bulletin):
    """Render a validated projection as a standalone page without raw source markup."""
    counts = bulletin['counts']
    lines = [f"# {bulletin['edition']} · Interim AI Safety Weekly", '',
             'This edition is incomplete. Only individually verified picks are shown.',
             f"{counts['reviewed']} of {counts['collected']} collected items reviewed; "
             f"{counts['pending_review']} still awaiting review.",
             'The collection window does not change when this edition is updated.',
             f"Window (UTC): {bulletin['window_start']} to {bulletin['window_end']}.",
             'Semantic Scholar coverage is incomplete. OpenAlex was not queried. '
             'Configured author identities remain unchecked.', '']
    if bulletin['incomplete_source_parts']:
        names = ', '.join(escape(part) for part in bulletin['incomplete_source_parts'])
        lines.extend([f'<p>Incomplete primary sources: {names}.</p>', ''])
    if not bulletin['items']:
        lines.extend(['No picks have completed verification yet.', ''])
    for item in bulletin['items']:
        lines.extend([f'<h2><a href="{escape(item["url"], quote=True)}">'
                      f'{escape(item["title"])}</a></h2>',
                      f'<p>{escape(item["summary"])}</p>'])
        if item['body_status'] != 'available':
            lines.append('<p>Full text unavailable; this assessment is limited to the available evidence.</p>')
        if item['key_points']:
            lines.extend(['<ul>', *(f'<li>{escape(p)}</li>' for p in item['key_points']), '</ul>'])
        lines.append('')
    return '\n'.join(lines) + '\n'
