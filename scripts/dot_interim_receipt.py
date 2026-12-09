"""Bind a validated interim artifact to a particular Pages deployment.

Interim receipts are deliberately separate from publication-receipt.json.
These helpers do not grant a deployment, publish a site, or mutate Git state.
"""
import json
from datetime import timedelta
from pathlib import Path
import re

from publication_receipt import sha, week
from safety_digest import dot_handoff as dot


def _object(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise dot.Invalid('duplicate interim JSON key')
        out[key] = value
    return out


def _reject_constant(value):
    raise dot.Invalid(f'invalid JSON constant: {value}')


def _parse(raw):
    try:
        result = json.loads(raw.decode('utf-8'), object_pairs_hook=_object,
                            parse_constant=_reject_constant)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise dot.Invalid('invalid interim JSON') from exc
    if not isinstance(result, dict):
        raise dot.Invalid('interim JSON must be an object')
    return result


def _hex(value, size):
    return isinstance(value, str) and bool(re.fullmatch(f'[0-9a-f]{{{size}}}', value))


def _paths(edition):
    if not isinstance(edition, str) or not re.fullmatch(r'[0-9]{4}-W[0-9]{2}', edition):
        raise dot.Invalid('invalid interim edition')
    return {
        'homepage': 'index.html',
        'page': f'digest-{edition}/index.html',
        'coverage': f'interim-coverage-{edition}.json',
    }


def _report(raw, edition, bundle_sha256, results_sha256):
    report = _parse(raw)
    if (type(report.get('schema_version')) is not int or report['schema_version'] != 1
            or report.get('status') != 'interim'
            or report.get('full_edition_complete') is not False
            or report.get('edition') != edition
            or report.get('bundle_sha256') != bundle_sha256
            or report.get('results_sha256') != results_sha256):
        raise dot.Invalid('interim coverage does not match the validated evidence')
    end = dot.utc(report.get('window_end'))
    if (week(end) != edition or end.weekday() != 6
            or (end.hour, end.minute, end.second, end.microsecond) != (10, 17, 0, 0)
            or dot.utc(report.get('window_start')) != end - timedelta(days=7)):
        raise dot.Invalid('interim coverage is outside the anchored edition window')


def _identity(content_commit, request_id, bundle_sha256, results_sha256):
    if not (_hex(content_commit, 40) and _hex(bundle_sha256, 64)
            and _hex(results_sha256, 64)
            and isinstance(request_id, str)
            and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,127}', request_id)):
        raise dot.Invalid('exact interim content commit, request and evidence required')


def prepare(site, *, edition, content_commit, request_id, bundle_sha256, results_sha256):
    """Create a separate receipt after the host has verified build and content commit."""
    paths = _paths(edition)
    _identity(content_commit, request_id, bundle_sha256, results_sha256)
    site = Path(site)
    rendered = {name: (site / path).read_bytes() for name, path in paths.items()}
    _report(rendered['coverage'], edition, bundle_sha256, results_sha256)
    receipt = {
        'schema_version': 1, 'edition': edition, 'status': 'interim',
        'content_commit': content_commit, 'request_id': request_id,
        'bundle_sha256': bundle_sha256, 'results_sha256': results_sha256,
        'output': {path: sha(rendered[name]) for name, path in paths.items()},
    }
    (site / f'interim-publication-receipt-{edition}.json').write_text(
        json.dumps(receipt, sort_keys=True, allow_nan=False) + '\n', encoding='utf-8')
    return receipt


def verify(edition, *, expected, fetch):
    """Compare live bytes with the independently obtained expected artifact receipt."""
    paths = _paths(edition)
    dot.keys(expected, {'schema_version', 'edition', 'status', 'content_commit', 'request_id',
                        'bundle_sha256', 'results_sha256', 'output'}, 'expected interim receipt')
    _identity(expected['content_commit'], expected['request_id'],
              expected['bundle_sha256'], expected['results_sha256'])
    if (type(expected['schema_version']) is not int or expected['schema_version'] != 1
            or expected['status'] != 'interim' or expected['edition'] != edition
            or not isinstance(expected['output'], dict)
            or set(expected['output']) != set(paths.values())):
        raise dot.Invalid('expected receipt does not identify this interim edition')
    actual = _parse(fetch(f'interim-publication-receipt-{edition}.json'))
    if actual != expected:
        raise dot.Invalid('served interim receipt differs from expected artifact')
    for name, path in paths.items():
        raw = fetch(path)
        if not _hex(expected['output'][path], 64) or sha(raw) != expected['output'][path]:
            raise dot.Invalid(f'interim {name} bytes do not match expected artifact')
        if name == 'coverage':
            _report(raw, edition, expected['bundle_sha256'], expected['results_sha256'])
    return actual
