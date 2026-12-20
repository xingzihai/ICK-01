"""Verify IHP wafer process inputs by content. Optionally fetch missing files."""
import argparse
import hashlib
import json
from pathlib import Path
from urllib.request import urlopen
from .shared_common import ROOT,digest
from .silicon_map import BUILD

LOCK=ROOT/'configs/sg13g2.json'
PDK=BUILD/'pdk'


def check(fetch=False):
    spec=json.loads(LOCK.read_text())
    total=0
    for folder,files,remote in [
        (PDK/'catalog',spec['files'],'IHP-GmbH/IHP-Open-PDK/'+spec['commit']),
        (PDK,spec['openroad_flow'],'The-OpenROAD-Project/OpenROAD-flow-scripts/master/flow/platforms/ihp-sg13g2')
    ]:
        for rel,h in files.items():
            file=folder/rel
            if not file.resolve().is_relative_to(folder.resolve()):
                raise ValueError('unexpected input path')
            if fetch and not file.exists():
                with urlopen('https://raw.githubusercontent.com/'+remote+'/'+rel,timeout=90) as response:
                    data=response.read()
                if hashlib.sha256(data).hexdigest()!=h:
                    raise ValueError('source revision differs: '+rel)
                file.parent.mkdir(parents=True,exist_ok=True)
                with file.open('xb') as f:
                    f.write(data)
            if not file.is_file() or digest(file)!=h:
                raise ValueError('missing or modified file: '+rel)
            total+=1
    return total


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fetch',action='store_true',help='Download missing public files to build/silicon/pdk')
    print('Matched',check(parser.parse_args().fetch),'PDK and platform inputs')
