"""Create and recheck the source and P&R evidence archives, without any PDK binaries."""
import argparse
import json
from pathlib import Path
from zipfile import ZipFile,ZIP_DEFLATED

from .edge_release import source
from .silicon_flow import summarize,FLOW,BUILD
from .silicon_capacity import require
from .silicon_layout import pages
from .silicon_report import SUMMARY,validate
from .shared_common import ROOT,OUT,digest,write

MANIFEST=OUT/'silicon_artifacts.json'


def evidence():
    flow=json.loads(FLOW.read_text())
    require(flow==summarize(flow['refined_congestion_iterations'] is not None,'detailed' in flow['pe']),
            'physical flow report cannot be regenerated')
    for file,html in pages():
        require(file.read_text()==html,'floorplan viewer changed')
    for path in flow['outputs']:
        yield BUILD/path
    for path in ('pe/partial_drt.log','fabric/partial_12.log'):
        if (BUILD/path).is_file():
            yield BUILD/path
    weight=json.loads((OUT/'silicon_wbank.json').read_text())
    for key in ('base','fixed'):
        folder=BUILD/'wbank'/key
        for name,h in weight[key]['sha256'].items():
            require(digest(folder/name)==h,'weight bank '+name)
            yield folder/name
        for name in ('bank.drc','antenna.rpt','bank.guide','road.log','drt.log','grt.log','mapped.v','bank.ys'):
            yield folder/name
        for corner in ('typ','slow','fast')+(('six',) if key=='fixed' else ()):
            for item in ('log','max.json','min.json','violators'):
                yield folder/(corner+'.'+item)
        if key=='fixed':
            yield folder/'routed.sim'
            yield folder/'rtl.sim'
    bank=json.loads((OUT/'silicon_bank.json').read_text())
    for rec in bank['layouts']:
        folder=BUILD/'bank'/str(rec['rows'])
        for name,h in rec['sha256'].items():
            require(digest(folder/name)==h,'bank '+name)
            yield folder/name
        for name in ('bank.drc','antenna.rpt','bank.guide','road.log','mapped.v','routed.sim',
                     'VDD.src','VSS.src'):
            yield folder/name
        for corner in ('typ','slow','fast'):
            for item in ('log','max.json','min.json','violators'):
                yield folder/(corner+'.'+item)
        for mode in ('read','write','idle'):
            for item in ('power','instances','vcd','loads.tcl','log','sim','VDD.sp','VSS.sp','VDD.csv','VSS.csv'):
                yield folder/(mode+'.'+item)


def pack(label,paths):
    name='ICK-01-'+label+'-v0.8.zip'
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
        pack('Silicon',source())
        pack('Routing',artifacts)
