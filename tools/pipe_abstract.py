"""Retain PG and signal pins. Reserve internal routing through the last used metal."""
from .pipe_map import BUILD, TOP, OUT
import re, json


def abstract(part):
    child={'lane':'pe','fabric':'lane'}[part]
    name=TOP[child]
    text=(BUILD/child/'abstract.lef').read_text()
    text=text.replace('  PIN zero_\n    USE GROUND ;\n    DIRECTION INOUT ;\n  END zero_\n','')
    head,obs=text.split('  OBS\n')
    w,h=map(float,re.search(r'SIZE ([.\d]+) BY ([.\d]+)',head).groups())
    if head.count('  PIN ')!=json.loads((OUT/'pipe_map.json').read_text())[child]['pins']+2:
        raise ValueError('pin count')
    head=head.replace('  CLASS BLOCK ;','  CLASS BLOCK ;\n  SYMMETRY X Y ;')
    layers=['Metal%d'%n for n in range(1,6)]
    if part=='fabric': layers.append('TopMetal1')
    reserved=''.join(f'    LAYER {m} ;\n      RECT  8 8 {w-8:g} {h-8:g} ;\n' for m in layers)
    (BUILD/part/'partition.lef').write_text(head+'  OBS\n'+reserved+'  END\nEND '+name+'\nEND LIBRARY\n')
