from pathlib import Path
import subprocess
import sys
from zipfile import ZipFile

import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/'scripts'))
import dot_late_evidence_transport as t
from safety_digest import dot_handoff as dot


def test_hosted_packet_demands_exact_members(tmp_path):
    path=tmp_path/'packet.zip'
    with ZipFile(path,'w') as f:
        for name in t.FILES:
            f.writestr(name,'{}')
    assert t.safe_packet(path)=={name:{} for name in t.FILES}
    with ZipFile(path,'a') as f:
        f.writestr('../bundle.json','{}')
    with pytest.raises(dot.Invalid,match='unsafe'):
        t.safe_packet(path)


def test_archive_verifies_authenticated_byte_hash():
    raw=b'opaque ZIP bytes'
    meta={'id':1,'digest':'sha256:'+dot.bytehash(raw),'size_in_bytes':len(raw)}
    assert t.archive(meta,api=lambda n:raw)==raw
    with pytest.raises(dot.Invalid,match='digest'):
        t.archive(meta,api=lambda n:b'swapped bytes')
    with pytest.raises(dot.Invalid,match='size'):
        t.archive(dict(meta,size_in_bytes=100),cap=99,api=lambda _:pytest.fail('called API'))


def test_request_must_be_sole_change_in_one_exact_commit(tmp_path):
    def git(*args):
        return subprocess.check_output(['git','-C',str(tmp_path),'-c','user.name=Fixture',
                                        '-c','user.email=fixture@example.invalid',*args],text=True).strip()
    git('init','-q'); (tmp_path/'seed').write_text('seed')
    git('add','.');git('commit','-m','seed')
    base=git('rev-parse','HEAD')
    name='dot-late-requests/one.json'
    p=tmp_path/name;p.parent.mkdir()
    q=dict(schema_version=1,edition='2026-W50',base_commit=base,pages_run_id=1,pages_artifact_id=2,
           primary_reviews={},deep_read_ids=[])
    dot.write_json(p,q)
    git('add','.');git('commit','-m','one')
    assert t.request_at(tmp_path,name,git('rev-parse','HEAD'))==q
    q['base_commit']=git('rev-parse','HEAD')
    (tmp_path/'seed').write_text('unrelated change')
    dot.write_json(p.with_name('two.json'),q)
    git('add','.');git('commit','-m','two')
    with pytest.raises(dot.Invalid,match='one immutable request'):
        t.request_at(tmp_path,'dot-late-requests/two.json',git('rev-parse','HEAD'))
