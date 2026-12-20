"""Reserve all five local layers inside the projection core for internal routing."""
from .silicon_map import BUILD
import re


def abstract():
    d=BUILD/'pe'
    text=(d/'abstract.lef').read_text()
    text=text.replace('  PIN zero_\n    USE GROUND ;\n    DIRECTION INOUT ;\n  END zero_\n','')
    head,obs=text.split('  OBS\n')
    if head.count('  PIN ')!=974 or 'SIZE 1056 BY 1058.4' not in head:
        raise ValueError('pin count')
    head=head.replace('  CLASS BLOCK ;','  CLASS BLOCK ;\n  SYMMETRY X Y ;')
    # Keep the generated PG and signal pins. Block the entire internal
    # standard-cell footprint, including tracks between the PDN stripes.
    reserved=''.join('    LAYER Metal%d ;\n      RECT  8 8 1048 1050.4 ;\n'%n for n in range(1,6))
    result=head+'  OBS\n'+reserved+'  END\nEND ick_projection\nEND LIBRARY\n'
    (BUILD/'fabric/partition.lef').write_text(result)


if __name__=='__main__':
    abstract()
