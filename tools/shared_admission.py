"""Four-state command admission and ownership tests against both storage branches."""
import os
from pathlib import Path
import tempfile
from .shared_common import ROOT,OUT,SOURCES,run,write,digest,rtl_id

TB=ROOT/'tests/shared_admission_tb.sv'


def report():
    ivl=os.environ.get('IVL_DIR')
    paths=[]
    for macro in (False,True):
        with tempfile.TemporaryDirectory() as d:
            folder=Path(d)
            run(['iverilog',*(['-B',ivl] if ivl else []),'-g2012','-s','shared_admission_tb',
                 *(['-DICK_ARRAY_MACROS'] if macro else []),'-o','run',*SOURCES,TB],folder)
            log=run(['vvp',*(['-M',ivl] if ivl else []),'run'],folder)
        rejects=[line.split()[1:] for line in log.splitlines() if line.startswith('REJECT')]
        if rejects!=[['1','2'],['2','3'],['3','2']] or 'CONFLICT 4096' not in log.splitlines():
            raise ValueError('incomplete rejection test')
        paths.append(dict(macro=macro,rejected_codes_and_masks=rejects,held_cycles=4096,
                          rejected_spare=True,reset_recovered=True))
    return dict(script_sha256=digest(Path(__file__)),tb_sha256=digest(TB),rtl_sha256=rtl_id(),runs=paths)


if __name__=='__main__':
    result=report()
    write(OUT/'shared_admission.json',result)
    print(result['runs'])
