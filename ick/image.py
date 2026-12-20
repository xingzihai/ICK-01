"""ICK1 archive, host-side. File is immutable after validation."""
from dataclasses import dataclass
from io import BytesIO
from struct import Struct
from types import MappingProxyType
import re
import zlib
import numpy as np
from .quant import GROUP, RECORD, pack_weights, scales
from .w6 import pack6

FORMATS = {4: (b'ICK1', RECORD), 6: (b'ICK6', 98)}

HEADER = Struct('<4sHHIQQI')  # magic, version, group, count, image id, payload size, CRC32
ENTRY = Struct('<64sIIQ')     # name, rows, columns, size in bytes
NAME = re.compile(r'[A-Za-z0-9_.-]{1,63}')


@dataclass(frozen=True)
class Image:
    image_id: int
    bits: int
    matrices: object
    size: int


def compile_image(image_id, matrices, bits=4):
    """Stream (name, float matrix) entries in row blocks to bound peak RAM."""
    if type(image_id) is not int or not 0 < image_id < 2**64:
        raise ValueError("invalid image id")
    if bits not in FORMATS:
        raise ValueError("unsupported precision")
    magic, stride = FORMATS[bits]
    f = BytesIO()
    f.write(bytes(HEADER.size))
    seen = set()
    for name, w in matrices:
        if not NAME.fullmatch(name) or name in seen:
            raise ValueError("invalid or duplicate matrix name")
        seen.add(name)
        if w.ndim != 2 or min(w.shape) == 0 or w.shape[1] % GROUP:
            raise ValueError("invalid shape")
        n, k = w.shape
        f.write(ENTRY.pack(name.encode('ascii'), n, k, n*(k//GROUP)*stride))
        for start in range(0, n, 256):
            block = w[start:start+256]
            f.write(pack_weights(block) if bits==4 else pack6(block)[0])
    if not seen:
        raise ValueError("empty image")
    header = HEADER.pack(magic, 1, GROUP, len(seen), image_id, f.tell()-HEADER.size, 0)
    with f.getbuffer() as buf:
        crc = zlib.crc32(buf[HEADER.size:], zlib.crc32(header[:-4]))
    f.seek(0)
    f.write(header[:-4]+crc.to_bytes(4,'little'))
    return f.getvalue()


def load_image(data):
    if not isinstance(data, bytes):
        raise TypeError("immutable bytes required")
    if len(data) < HEADER.size:
        raise ValueError("short header")
    magic, version, group, count, image_id, size, crc = HEADER.unpack_from(data)
    bits = next((key for key,(tag,_) in FORMATS.items() if tag==magic),None)
    if bits is None or (version, group) != (1, GROUP) or not image_id or not count:
        raise ValueError("unsupported image header")
    stride = FORMATS[bits][1]
    view = memoryview(data)
    off = HEADER.size
    if size != len(data)-off or crc != zlib.crc32(view[off:], zlib.crc32(view[:off-4])):
        raise ValueError("size or CRC mismatch")
    matrices = {}
    for _ in range(count):
        if len(data)-off < ENTRY.size:
            raise ValueError("short directory entry")
        raw, n, k, length = ENTRY.unpack_from(data, off)
        off += ENTRY.size
        name = raw.rstrip(b'\0').decode('ascii')
        if not NAME.fullmatch(name) or name in matrices:
            raise ValueError("invalid or duplicate name")
        if (not n or not k or k % GROUP or n*(k//GROUP)*stride != length or
                length > len(data)-off):
            raise ValueError("invalid record length")
        w = np.frombuffer(data, np.uint8, count=length, offset=off).reshape(n, k//GROUP, stride)
        s = scales(w) if bits==4 else w[...,96:].view('<f2')[...,0]
        if not np.all(np.isfinite(s) & (s > 0)):
            raise ValueError("invalid weight scale")
        matrices[name] = w
        off += length
    if off != len(data):
        raise ValueError("trailing payload")
    return Image(image_id, bits, MappingProxyType(matrices), len(data))
