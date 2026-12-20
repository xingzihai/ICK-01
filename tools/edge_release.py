"""Build and verify the v0.7 source and physical evidence archives."""
import argparse
import json
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from .edge_common import ROOT,BUILD,OUT,digest
from .edge_report import validate,require
from .edge_annotation import report as annotation


def result(name):
    return json.loads((OUT/(name+'.json')).read_text())


def source():
    for filename in ('README.md','.gitignore','Makefile','requirements.txt','requirements-models.txt',
                     'explore.py','split_memory.py'):
        yield ROOT/filename
    extensions={'.py','.sv','.svh','.md','.txt','.json','.csv','.cpp','.sdc','.tcl','.html'}
    for folder in ('configs','docs','examples','ick','results','rtl','tests','tools','constraints','formal'):
        for path in sorted((ROOT/folder).rglob('*')):
            if path.is_file() and '__pycache__' not in path.parts and path.suffix in extensions:
                yield path


def physical():
    for variant in ('store','padded','trim'):
        route=variant!='store'
        r=result('edge_'+variant+('_detailed' if route else '_global'))
        folder=BUILD/variant
        for name,sha in r['outputs'].items():
            if name=='global.odb':  # database contains technology-library contents
                continue
            p=folder/name
            require(digest(p)==sha,'wrong physical artifact '+str(p))
            yield p
        if route:
            require(annotation(variant)==result('edge_'+variant+'_annotation'),'wrong DEF / SPEF')
            yield folder/'road.log'
            yield folder/'routed.v'
        if variant=='trim':
            yield folder/'trim.tcl'
    d=ROOT/'build/physical07'
    r=result('physical07_road')
    for key in ('tile','long'):
        for f,h in [('_routed.def','def_sha256'),('_rcx.spef','spef_sha256')]:
            p=d/(key+f)
            require(digest(p)==r[key][h],'wrong slice artifact '+str(p))
            yield p
        yield d/(key+'_raw.spef')
        yield d/(key+'_rcx_sta.log')
    for n in ('slice.v','slice.def','slice1.spef','slice2.spef','tile.v','tile_routed.v',
              'tile.drc','tile_rcx_loaded.spef','tile_road.log','long_road.log','tiles.json'):
        yield d/n


def pack(kind,files):
    target=ROOT/('ICK-01-'+kind+'-v0.7.zip')
    with ZipFile(target,'w',compression=ZIP_DEFLATED,compresslevel=6) as z:
        for f in files:
            require(not f.is_symlink() and f.resolve().is_relative_to(ROOT),'unexpected path')
            z.write(f,'ick/'+str(f.relative_to(ROOT)))
    with ZipFile(target) as z:
        require(z.testzip() is None and len(set(z.namelist()))==len(z.namelist()),'invalid zip')
        print(target.name,len(z.namelist()),'files')
    Path(str(target)+'.sha256').write_text(digest(target)+'  '+target.name+'\n')


if __name__=='__main__':
    ap=argparse.ArgumentParser(description=__doc__)
    ap.add_argument('--verify',action='store_true',help='verify the unzipped physical set in build/')
    args=ap.parse_args()
    require(validate()==result('edge_summary'),'stale offline report')
    files=list(physical())
    if args.verify:
        print('Checked',len(files),'physical artifacts, including DEF and SPEF evidence.')
    else:
        pack('Edge',source())
        pack('Physical',files)
