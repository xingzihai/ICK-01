"""Inspect all routed edges with the same attribution method as v0.9."""
import argparse
import json
from . import pipe_congestion as grid
from pathlib import Path
from .spine_flow import WORK, OUT, LOCAL, ROOT, require, digest
from .shared_common import write

REPORT=OUT/'spine_grid.json'
HTML=OUT/'spine_grid.html'
NAMES=('control','refined','margin','candidate','compact','offset')


def measure(name,road,export=True):
    d=WORK/name
    key='spine_'+name
    grid.CASES[key]=(d,d,'route.log','fabric.guide')
    try:
        rec=grid.inspect(key,road,export)
    finally:
        del grid.CASES[key]
    rec['summary']=grid.summary(rec)
    grid.check_case(rec)
    return rec


def render(r):
    page=grid.render(r)
    start=page.index('<option value="local">')
    end=page.index('</select>',start)
    return (page[:start]+'''<option value="control">原版复布 · 5 轮</option>
<option value="refined" selected>原版复布 · 9 轮</option>
<option value="margin">外侧留白 · 5 轮</option>
<option value="candidate">分支隔离与保持修复 · 5 轮</option>
<option value="compact">分支隔离与精简缓冲 · 5 轮</option>
<option value="offset">上下错列 · 5 轮</option>'''+page[end:]).replace(
        '在实际宏轮廓上查看全芯片网格，按方向追踪拥塞来源。',
        '八簇顶层 · 同外框、同金属层、分开标注布线轮数。分区内部单独计时和布线。')


def verify(r,flow):
    require(set(r['designs'])==set(NAMES) and r['groups']==grid.GROUPS and
            r['tile']==grid.TILE and r['pitch_nm']==grid.STEP and not r['signoff'] and
            r['sources']=={str(p.relative_to(ROOT)):digest(p) for p in
                (ROOT/'tools/pipe_congestion.py',ROOT/'tools/spine_grid.py')},'grid sources')
    for name,rec in r['designs'].items():
        grid.check_case(rec)
        for f in ('placed.def','fabric.guide','route.log','global.odb','partition.lef'):
            require(rec['inputs'][f]==flow['runs'][name]['hashes'][f],'wrong physical case')
        require(rec['summary']['log_overflow']==flow['summary']['runs'][name]['overflow'],
                'routing discrepancy')
    require(HTML.read_text()==render(r),'stale congestion view')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--openroad',type=Path,default=LOCAL/'usr/bin/openroad')
    parser.add_argument('--collect',action='store_true')
    parser.add_argument('--artifacts',action='store_true')
    args=parser.parse_args()
    if args.collect:
        r=dict(designs={n:measure(n,args.openroad.resolve()) for n in NAMES},
               groups=grid.GROUPS,tile=grid.TILE,pitch_nm=grid.STEP,rim_nm=grid.RIM,signoff=False,
               sources={str(p.relative_to(ROOT)):digest(p) for p in
                        (ROOT/'tools/pipe_congestion.py',ROOT/'tools/spine_grid.py')})
        write(REPORT,r)
        HTML.write_text(render(r))
    r=json.loads(REPORT.read_text())
    verify(r,json.loads((OUT/'spine.json').read_text()))
    if args.artifacts:
        for n in NAMES:
            require(measure(n,args.openroad.resolve(),False)==r['designs'][n],'grid drift')
    print('Checked 6 runs, 4 layers and both routing directions.')
