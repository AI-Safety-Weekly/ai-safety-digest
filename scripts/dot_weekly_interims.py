"""Stage independently validated interim projections without mutating final docs or seen state."""
from html import escape
from pathlib import Path
import re

from safety_digest import dot_handoff as dot, dot_interim

FOLDER = 'weekly-interims'
WEEK = r'[0-9]{4}-W[0-9]{2}'


def load(root):
    folder = Path(root) / FOLDER
    if folder.is_symlink():
        raise dot.Invalid('unexpected link in weekly interim archive')
    values = {}
    for path in sorted(folder.glob('*.json')):
        if path.is_symlink() or not re.fullmatch(WEEK, path.stem):
            raise dot.Invalid('unexpected weekly interim file')
        data = dot.read_json(path)
        dot.keys(data, {'schema_version', 'proof', 'projection'}, 'weekly interim')
        p = data['projection']
        if (type(data['schema_version']) is not int or data['schema_version'] != 1
                or p.get('edition') != path.stem or p.get('status') != 'interim'
                or p.get('full_edition_complete') is not False):
            raise dot.Invalid('weekly interim claim mismatch')
        values[path.stem] = data
    return values


def assemble(stage, inputs):
    """Overlay all unfinished editions onto disposable docs; never replace a final."""
    docs = Path(stage) / 'docs'
    visible = set()
    for week, entry in inputs.items():
        page = docs / f'digest-{week}.md'
        if page.exists():
            continue
        bulletin = entry['projection']
        report = f'interim-coverage-{week}.json'
        page.write_text(dot_interim.render(bulletin) + f'\n[Coverage and review accounting]({report})\n',
                        encoding='utf-8')
        dot.write_json(docs / report, bulletin)
        visible.add(week)
    if visible:
        folder = docs / 'interim'
        folder.mkdir(exist_ok=True)
        index = folder / 'index.md'
        with index.open('a', encoding='utf-8') as f:
            f.write('\n## Deferred weekly editions\n\n')
            for week in sorted(visible, reverse=True):
                f.write(f'- [{week} · Interim weekly edition](../digest-{week}.md)\n')
    complete = set()
    for path in docs.glob('digest-*.md'):
        suffix = path.stem.removeprefix('digest-')
        if suffix not in visible and re.fullmatch(WEEK, suffix):
            complete.add(suffix)
    return visible, max(visible | complete, default=None)


def finish(site, visible, current):
    """Show only the newest interim on the homepage. Older updates only change the archive."""
    if current not in visible:
        return
    if not re.fullmatch(WEEK, current):
        raise dot.Invalid('bad current interim edition')
    path = Path(site) / 'index.html'
    original = path.read_text(encoding='utf-8')
    href = escape(f'digest-{current}/', quote=True)
    marker = 'aria-label="Current weekly interim"'
    if marker in original:
        raise dot.Invalid('duplicate weekly interim homepage notice')
    notice = (f'<aside class="admonition warning" {marker}><p>'
              f'<a href="{href}">{current} interim edition</a> is incomplete. '
              'The last complete edition is below.</p></aside>')
    updated, found = re.subn(r'(<article\b[^>]*>)', lambda m: m[0] + notice, original, count=1)
    if found != 1:
        raise dot.Invalid('homepage article missing')
    path.write_text(updated, encoding='utf-8')
