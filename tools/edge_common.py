"""Common RTL, fixtures and tool paths for the one-wave gated cluster."""
from .shared_common import ROOT, OUT, SOURCES, digest
from hashlib import sha256

BUILD=ROOT/'build/edge'
FILES=SOURCES[:-4]+[ROOT/f'rtl/{n}.sv' for n in
                    ('ick_compact_store','ick_shared_flow','ick_edge_gate','ick_edge_array')]


def edge_id():
    return sha256(b''.join(p.read_bytes() for p in FILES)).hexdigest()
