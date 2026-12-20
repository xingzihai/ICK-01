"""Experimental compact W6 record. Separate from the stable W4 ICK1 archive."""
import numpy as np
from .quant import _matrix, GROUP, RECORD


def pack6(w):
    w = _matrix(w)
    x = w.reshape(len(w),-1,GROUP)
    peak = np.abs(x).max(-1)
    raw = np.where(peak==0,1.,peak/31)
    if np.any(raw>65504):
        raise ValueError("invalid W6 scale")
    scale = np.maximum(raw,2.**-24).astype('<f2')
    q = np.clip(np.rint(x/scale.astype('f4')[...,None]),-31,31).astype('i1')
    bits = q.view('u1')
    record = np.empty((*x.shape[:2],98),dtype='u1')
    record[...,:64] = (bits[...,::2]&15) | (bits[...,1::2]<<4)
    high = (bits>>4)&3
    record[...,64:96] = (high[...,::4] | (high[...,1::4]<<2) |
                         (high[...,2::4]<<4) | (high[...,3::4]<<6))
    record[...,96:] = scale.view('u1').reshape(*scale.shape,2)
    return record,q,scale


def two_pass(x):
    """Map signed six-bit codes to two signed nibbles. Correct low-digit carry."""
    low = (x<<4)>>4
    high = (x-low)>>4
    return low,high


def w4planes(q, scale):
    out = np.empty((*q.shape[:2],2,RECORD),dtype='u1')
    for i, plane in enumerate(two_pass(q)):
        raw = plane.view('u1')
        out[...,i,:64] = (raw[...,::2]&15) | (raw[...,1::2]<<4)
        out[...,i,64:] = scale.view('u1').reshape(*scale.shape,2)
    return out.reshape(len(q),-1,RECORD)


def group_acts(x):
    g = _matrix(x).reshape(len(x),-1,GROUP)
    peak = np.abs(g).max(-1)
    scale = np.where(peak==0,1.,np.maximum(peak/127,np.finfo('f4').tiny))
    return np.clip(np.rint(g/scale[...,None]),-127,127).astype('i1'),scale


def unpack6(records):
    if records.ndim != 3 or records.shape[-1] != 98 or records.dtype != np.uint8:
        raise ValueError('expected compact W6 bytes')
    x = np.empty((*records.shape[:2],GROUP),dtype='u1')
    x[...,0::2] = records[...,:64]&15
    x[...,1::2] = records[...,:64]>>4
    for j in range(4):
        x[...,j::4] |= ((records[...,64:96]>>(2*j))&3)<<4
    return ((x<<2).view('i1')>>2),records[...,96:].view('<f2')[...,0]


def project6(records, values):
    q,s = unpack6(records)
    a,t = group_acts(values)
    if not 1 <= len(a) <= 4 or a.shape[1] != q.shape[1]:
        raise ValueError("invalid W6 activation shape")
    dot = np.einsum('bgk,ngk->bng',a,q,dtype=np.int32)
    return np.cumsum(dot.astype('f4') * s.astype('f4') * t[:,None,:],axis=-1,dtype='f4')[:,:,-1]
