"""GitHub transport for authenticated late evidence, never a Git or Pages writer."""
import argparse
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import subprocess
import tempfile
from zipfile import ZipFile

import dot_interim_receipt as pages
import dot_interim_rehearsal as rehearsal
import dot_late_evidence_handoff as handoff
import dot_late_evidence_preview as preview
from dot_resume_editorial import result_ref
from safety_digest import dot_edition, dot_handoff as dot, dot_interim, dot_transport as transport

WORKFLOW = '.github/workflows/dot-late-evidence.yml'
REQUEST = r'dot-late-requests/[A-Za-z0-9_-]{1,100}\.json'
FILES = {'receipt.json', 'bundle.json', 'editorial-input.json'}
MAX_CHAIN = 20


def require(ok, message):
    if not ok:
        raise dot.Invalid(message)


def exact_sha(s):
    require(isinstance(s,str) and re.fullmatch('[0-9a-f]{40}',s), 'expected exact Git commit')
    return s


def num(n):
    require(type(n) is int and n > 0, 'expected positive GitHub ID')
    return n


def parse(raw):
    return pages._parse(raw)


def gh(path):
    return subprocess.check_output(['gh','api',f'repos/{rehearsal.REPO}/actions/{path}'])


def read_git(root, commit, path):
    return subprocess.check_output(['git','-C',str(root),'show',f'{exact_sha(commit)}:{path}'])


def ancestor(root, parent, head):
    require(subprocess.run(['git','-C',str(root),'merge-base','--is-ancestor',
                            exact_sha(parent),exact_sha(head)],check=False).returncode == 0,
            'late input is not on the observed ancestry')


def changes(root, base, head):
    return subprocess.check_output(['git','-C',str(root),'diff','--name-status','--no-renames',
                                    exact_sha(base),exact_sha(head)],text=True).splitlines()


def artifact(run_id, artifact_id, api=gh):
    run_id,artifact_id=num(run_id),num(artifact_id)
    listing=parse(api(f'runs/{run_id}/artifacts?per_page=100'))
    candidates=[a for a in listing.get('artifacts',[]) if a.get('id')==artifact_id]
    require(len(candidates)==1 and candidates[0].get('expired') is False,
            'late evidence artifact missing or expired')
    return listing,candidates[0]


def archive(meta, api=gh, *, cap=48 * 1024**2):
    require(type(meta.get('size_in_bytes')) is int and 0<meta['size_in_bytes']<=cap,
            'artifact compressed size exceeds bound')
    raw=api(f"artifacts/{num(meta['id'])}/zip")
    require(len(raw)<=cap and meta.get('digest')=='sha256:'+dot.bytehash(raw),
            'artifact ZIP digest or size mismatch')
    return raw


def safe_packet(path):
    with ZipFile(path) as z:
        files={}
        for m in z.infolist():
            require(m.filename in FILES and m.filename not in files
                    and (m.external_attr>>16)&0o170000 in (0,0o100000), 'unsafe late evidence member')
            files[m.filename]=m
        require(set(files)==FILES and sum(m.file_size for m in files.values())<=192*1024**2,
                'invalid late evidence archive size or membership')
        return {name:parse(z.read(member)) for name,member in files.items()}


def owner_ok(root, edition, at):
    state=dot_edition.validate(parse(read_git(root,at,dot_edition.PATH)))
    live=dot_edition.validate(dot.read_json(root/dot_edition.PATH))
    require(state==live and live['pending'] is None and live['status']!='active'
            and edition<=live['edition_id'], 'ordinary weekly writer is active or changed')


def request_at(root, path, commit):
    require(isinstance(path,str) and re.fullmatch(REQUEST,path),'invalid late evidence request path')
    raw=read_git(root,commit,path)
    q=parse(raw)
    dot.keys(q,{'schema_version','edition','base_commit','pages_run_id','pages_artifact_id',
                'primary_reviews','deep_read_ids'},'late evidence request')
    require(type(q['schema_version']) is int and q['schema_version']==1,'unsupported late evidence request')
    pages._paths(q['edition'])
    num(q['pages_run_id']); num(q['pages_artifact_id'])
    require(changes(root,q['base_commit'],commit)==[f'A\t{path}'],
            'late evidence must be one immutable request commit')
    require(transport.git(root,'rev-parse',commit+'^')==q['base_commit'],
            'late evidence request parent mismatch')
    return q


def entry_at(root, edition, sha):
    pages._paths(edition)
    return parse(read_git(root,sha,f'weekly-interims/{edition}.json'))


def source_inputs(root, spec, d, api):
    """Authenticate the original capture, not a descendant Pages bundle."""
    run_id=spec['bundle']['artifact_run_id']
    source_run=parse(api(f'runs/{num(run_id)}'))
    listing,meta=artifact(run_id,spec['artifact_id'],api)
    rehearsal.verify_run(source_run,listing,spec)
    out=d/'source'; out.mkdir()
    f=d/'source.zip'
    f.write_bytes(archive(meta,api))
    rehearsal.extract_checked(f,spec['archive_sha256'],out)
    # active_artifact binds the original archive's canonical bundle hash to
    # spec['bundle']; descendants can only come from consume's exact replay.
    b=transport.active_artifact(out,spec['bundle'])
    raw=(out/'checkpoints/collection-checkpoint.json').read_bytes()
    rpath=spec['request_path']
    require(isinstance(rpath,str) and re.fullmatch(r'dot-requests/[A-Za-z0-9_-]+\.json',rpath),
            'unexpected original request path')
    q=parse(read_git(root,spec['request_commit'],rpath))
    receipt=dot.read_json(out/'transport-receipt.json')
    require(receipt.get('request_sha256')==dot.digest(q)
            and receipt.get('repository')==rehearsal.REPO
            and receipt.get('published') is False
            and receipt.get('candidate_count')==len(b['candidates'])
            and all(receipt.get(k)==q.get(k) for k in ('base_commit','mode','run_id')),
            'source transport receipt does not bind original capture')
    return b,raw


def verified_page(root, q, base_entry, d, api, fetch=None):
    """Verify original Pages deployment and, at a write boundary, the served edition."""
    run_id, a_id=q['pages_run_id'],q['pages_artifact_id']
    run=parse(api(f'runs/{run_id}'))
    require(run.get('id')==run_id,'Pages run ID mismatch')
    jobs=parse(api(f"runs/{run_id}/attempts/{num(run['run_attempt'])}/jobs"))
    listing, meta=artifact(run_id,a_id,api)
    f=d/'pages.zip'; f.write_bytes(archive(meta,api,cap=2*1024**2))
    ancestor(root,run['head_sha'],q['base_commit'])
    # The deployment may be followed by unrelated data-only commits. Its
    # edition entry must be byte-identical to the base entry in Git.
    rel=f"weekly-interims/{q['edition']}.json"
    require(read_git(root,run['head_sha'],rel)==read_git(root,q['base_commit'],rel),
            'Pages receipt is not the exact base interim revision')
    receipt=preview.expected_receipt(root,q['edition'],f,run,jobs,listing,a_id,
                                     entry_commit=q['base_commit'])
    p=base_entry['projection']
    require(receipt['bundle_sha256']==p['bundle_sha256'] and
            receipt['results_sha256']==p['results_sha256'],'base projection and Pages evidence disagree')
    if fetch is not None:
        pages.verify(q['edition'],expected=receipt,fetch=fetch)
    return receipt


def resolve(root, edition, commit, scratch, api=gh, depth=0):
    require(depth<=MAX_CHAIN,'late evidence history exceeds bounded replay')
    entry=entry_at(root,edition,commit)
    spec=dot.read_json(transport.input_file(root,entry['proof']))
    require(parse(read_git(root,commit,entry['proof']['path']))==spec,
            'proof differs from immutable interim entry')
    if 'late_evidence' in spec:
        return consume(root,edition,entry,spec,scratch,api=api,head=commit,depth=depth)
    b,raw=source_inputs(root,spec,scratch,api)
    r=transport.load_results(root,result_ref(root,spec))
    require(dot_interim.prepare(b,r)==entry['projection'],'exact base results disagree with deployed projection')
    return spec,b,r,raw


def binding(q, now):
    return dict(now=now,primary_reviews=q['primary_reviews'],deep_read_ids=q['deep_read_ids'])


def produce(root, path, commit, out, scratch, *, api=gh, fetch=None, fetch_body=None):
    q=request_at(root,path,commit)
    owner_ok(root,q['edition'],q['base_commit'])
    base_entry=entry_at(root,q['edition'],q['base_commit'])
    receipt=verified_page(root,q,base_entry,scratch,api,fetch)
    data=scratch/'base'; data.mkdir()
    source,b,r,raw=resolve(root,q['edition'],q['base_commit'],data,api)
    baseline=handoff.identity(q['edition'],source,receipt,b,r,raw)
    now=datetime.now(timezone.utc).isoformat()
    request=binding(q,now)
    advanced,rebased=preview.prepare(b,r,parse(raw),q['primary_reviews'],q['deep_read_ids'],
                                    now=now,fetch=fetch_body)
    packet=handoff.receipt(baseline,request,advanced,rebased)
    packet=dict(packet,request_commit=commit,request_path=path,request_value_sha256=dot.digest(q), observed_at=now)
    owner_ok(root,q['edition'],q['base_commit'])
    out.mkdir()
    for n,v in [('receipt.json',packet),('bundle.json',advanced),('editorial-input.json',rebased)]:
        dot.write_json(out/n,v)


def consume(root, edition, entry, spec, scratch, *, api=gh, fetch=None, head=None, base=None, depth=0):
    dot.keys(spec,{'late_evidence','results'},'late evidence interim proof')
    ref=spec['late_evidence']
    dot.keys(ref,{'run_id','artifact_id','attempt','request_commit','request_path','archive_sha256'},'late artifact')
    run_id=num(ref['run_id'])
    commit=exact_sha(ref['request_commit'])
    q=request_at(root,ref['request_path'],commit)
    require(q['edition']==edition,'late request refers to different edition')
    ancestor(root,commit,head or transport.git(root,'rev-parse','HEAD'))
    if base is not None:
        owner_ok(root,edition,base)
        require(entry_at(root,edition,base)==entry_at(root,edition,q['base_commit']),
                'late evidence does not start from the immediate prior edition')
    metadata=parse(api(f'runs/{run_id}'))
    require((metadata.get('id'),metadata.get('path'),metadata.get('head_sha'),metadata.get('head_branch'),
             metadata.get('event'),metadata.get('status'),metadata.get('conclusion'),metadata.get('run_attempt'))
            ==(run_id,WORKFLOW,commit,'main','push','completed','success',num(ref['attempt']))
            and all(metadata.get(k,{}).get('full_name')==rehearsal.REPO for k in ('repository','head_repository')),
            'not an exact successful main late evidence run')
    _,a=artifact(run_id,ref['artifact_id'],api)
    require(a.get('name')=='dot-late-evidence-'+commit and
            a.get('workflow_run',{}).get('id')==run_id and
            a.get('workflow_run',{}).get('head_sha')==commit and
            a.get('digest')=='sha256:'+ref['archive_sha256'],'late artifact binding mismatch')
    f=scratch/'late.zip'; f.write_bytes(archive(a,api))
    staged=safe_packet(f)
    p=staged['receipt.json']
    require((p.get('request_commit'),p.get('request_path'),p.get('request_value_sha256'))
            ==(commit,ref['request_path'],dot.digest(q)),'late receipt does not bind immutable request')
    require(dot.utc(metadata['created_at'])<=dot.utc(p['observed_at'])<=dot.utc(metadata['updated_at']),
            'observed time not inside producer run')
    previous=entry_at(root,edition,q['base_commit'])
    page=verified_page(root,q,previous,scratch,api,fetch)
    data=scratch/'prior'; data.mkdir()
    source,b,r,raw=resolve(root,edition,q['base_commit'],data,api,depth+1)
    baseline=handoff.identity(edition,source,page,b,r,raw)
    packet={k:v for k,v in p.items() if k not in {'request_commit','request_path','request_value_sha256','observed_at'}}
    reviewed=transport.load_results(root,spec['results'])
    projection=handoff.verify_projection(baseline,binding(q,p['observed_at']),packet,b,r,raw,
        staged['bundle.json'],staged['editorial-input.json'],reviewed,expected_pages_receipt_sha256=dot.digest(page))
    require(projection==entry['projection'],'late projection differs from verified decision delta')
    return source,staged['bundle.json'],reviewed,raw


def main():
    import dot_interim_release as release
    arg=argparse.ArgumentParser(description=__doc__)
    arg.add_argument('--base',required=True)
    arg.add_argument('--out',type=Path,required=True)
    a=arg.parse_args()
    root=Path.cwd().resolve()
    head=exact_sha(os.environ['GITHUB_SHA'])
    edits=changes(root,a.base,head)
    require(len(edits)==1 and edits[0].startswith('A\t'),'exactly one new request required')
    path=edits[0][2:]
    require(a.out.resolve()!=root and root not in a.out.resolve().parents,'output must be outside checkout')
    with tempfile.TemporaryDirectory(prefix='dot-late-') as s:
        produce(root,path,head,a.out,Path(s),fetch=release.fetch)


if __name__=='__main__':
    main()
