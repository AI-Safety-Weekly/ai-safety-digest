"""Build a read-only interim preview from an independently verified hosted artifact."""
import argparse
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

import interim_site
from safety_digest import dot_handoff as dot, dot_interim, dot_transport as transport
from safety_digest import source_contract


def build(root, artifact, ref, results_ref, site):
    root, site = Path(root).resolve(), Path(site).resolve()
    if site.exists() or root == site or root in site.parents:
        raise dot.Invalid('interim preview requires fresh output outside the repository')
    bundle = transport.active_artifact(artifact, ref)
    results = transport.load_results(root, results_ref)
    bulletin = dot_interim.prepare(bundle, results)
    with tempfile.TemporaryDirectory(prefix='dot-interim-preview-') as scratch:
        stage = Path(scratch)
        shutil.copytree(root / 'docs', stage / 'docs', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
        shutil.copyfile(root / 'mkdocs.yml', stage / 'mkdocs.yml')
        interim_site.assemble(stage, root)
        folder = stage / 'docs' / 'interim'
        folder.mkdir(exist_ok=True)
        name = bulletin['edition']
        report = f'interim-coverage-{name}.json'
        page = stage / 'docs' / f'digest-{name}.md'
        if page.exists():
            raise dot.Invalid('interim cannot replace an existing complete edition')
        page.write_text(
            dot_interim.render(bulletin) + f'\n[Coverage and review accounting]({report})\n',
            encoding='utf-8')
        dot.write_json(stage / 'docs' / report, bulletin)
        index = folder / 'index.md'
        with index.open('a', encoding='utf-8') as stream:
            stream.write(f'\n- [{name} · Interim weekly edition](../digest-{name}.md)\n')
        cfg = stage / 'mkdocs.yml'
        subprocess.run([sys.executable, '-m', 'mkdocs', 'build', '--strict', '--config-file',
                        str(cfg), '--site-dir', str(site)], check=True)
        interim_site.finish_site(site, root)
        source_contract.finish_site(site, stage)
        home = site / 'index.html'
        rendered = home.read_text(encoding='utf-8')
        updated, count = re.subn(
            r'(<article\b[^>]*>)',
            lambda match: match[0] + '<aside class="admonition warning"><p>'
            + f'<a href="digest-{name}/">{name} interim edition</a> is incomplete. '
            + 'The last complete edition is below.</p></aside>',
            rendered, count=1)
        if count != 1:
            raise dot.Invalid('preview homepage article missing')
        home.write_text(updated, encoding='utf-8')
    return bulletin


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--root', type=Path, default=Path.cwd())
    p.add_argument('--artifact-dir', type=Path, required=True)
    p.add_argument('--refs', type=Path, required=True)
    p.add_argument('--out', type=Path, required=True)
    args = p.parse_args()
    refs = dot.read_json(args.refs)
    dot.keys(refs, {'bundle', 'results'}, 'preview input references')
    build(args.root, args.artifact_dir, refs['bundle'], refs['results'], args.out)


if __name__ == '__main__':
    main()
