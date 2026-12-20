"""Create and recheck the source and P&R evidence archives, without any PDK binaries."""
import argparse
import json
from pathlib import Path
from zipfile import ZipFile,ZIP_DEFLATED

from .edge_release import source
from .pipe_flow import summarize,FLOW,BUILD
from .pipe_relay import collect
from .silicon_capacity import require
from .pipe_report import SUMMARY,validate
from .shared_common import ROOT,OUT,digest,write

MANIFEST=OUT/'pipe_artifacts.json'


def evidence():
    flow=json.loads(FLOW.read_text())
    require(flow==summarize('extracted' in flow['partitions']['pe']),'physical report mismatch')
    for path in flow['outputs']:
        yield BUILD/path
    relay=json.loads((OUT/'pipe_relay.json').read_text())
    require(collect()==relay,'command ECO mismatch')
    for name in relay['outputs']:
        yield BUILD/'relay'/name
    bus=json.loads((OUT/'pipe_bus.json').read_text())
    for key in ('fabric','refined'):
        p=BUILD/'bus'/(key+'.tsv')
        require(digest(p)==bus[key]['table_sha256'],'bus capacitance')
        yield p
    for key in ('silicon','pipe'):
        for name in ['caps.tsv','inputs.power','inputs_20.power','0.1.power','0.3.power','0.5.power']:
            yield BUILD/'energy'/key/name
    for key in ('full','cross'):
        for name in ('observed.txt','run.log'):
            yield BUILD/'rtl'/key/name
    if (BUILD/'pe/detail_partial.log').exists():
        yield BUILD/'pe/detail_partial.log'


def pack(label,paths):
    name='ICK-01-'+label+'-v0.9.zip'
    dest=ROOT/name
    tmp=dest.with_suffix('.zip.part')
    with ZipFile(tmp,'w',compression=ZIP_DEFLATED,compresslevel=5) as z:
        for p in paths:
            require(not p.is_symlink() and p.resolve().is_relative_to(ROOT),'unexpected path')
            z.write(p,'ick/'+str(p.relative_to(ROOT)))
    with ZipFile(tmp) as z:
        require(z.testzip() is None and len(set(z.namelist()))==len(z.namelist()),'archive')
        print(name,len(z.namelist()),'files',flush=True)
    tmp.replace(dest)
    Path(str(dest)+'.sha256').write_text(digest(dest)+'  '+name+'\n')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--verify',action='store_true',help='verify unzipped files')
    args=parser.parse_args()
    require(json.loads(SUMMARY.read_text())==validate(),'stale acceptance report')
    artifacts=list(evidence())
    hashes={str(p.relative_to(ROOT)):digest(p) for p in artifacts}
    require(len(hashes)==len(artifacts),'repeat artifact')
    obj=dict(summary_sha256=digest(SUMMARY),files=hashes)
    if args.verify:
        require(obj==json.loads(MANIFEST.read_text()),'artifact digest')
        print('Verified',len(hashes),'physical artifacts and recomputed STA, routes and connectivity')
    else:
        write(MANIFEST,obj)
        pack('Pipe',source())
        pack('Layout',artifacts)
