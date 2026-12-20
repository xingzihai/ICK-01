"""Common paths and reproducibility checks for v0.6."""
import json
from hashlib import sha256
from pathlib import Path
from .array_rtl import ROOT, FILES as PRIOR
from .projection_rtl import run,verilator

BUILD=ROOT/'build/shared'
OUT=ROOT/'results'
SOURCES=PRIOR[:-1]+[ROOT/'rtl'/f'ick_shared_{i}.sv' for i in ('flow','lane','array')]
TB=ROOT/'tests/shared_tb.sv'


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def rtl_id():
    return sha256(b''.join(f.read_bytes() for f in SOURCES)).hexdigest()


def write(path,obj):
    path.write_text(json.dumps(obj,indent=2,allow_nan=False)+'\n')
