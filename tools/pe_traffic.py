"""Byte accounting for W6 tiles in a sequential Qwen3-8B decode scan.

Run from the project root with python3 -m tools.pe_traffic.
Payload counts refer to distinct interfaces. No timing or energy model.
"""
import argparse
import json
from pathlib import Path

from explore import MODELS

ROOT = Path(__file__).resolve().parents[1]
ROWS, K, GROUP, BATCH = 16, 4096, 128, 4
RECORD = GROUP * 6 // 8 + 2    # packed W6 and one binary16 scale
TILE = ROWS * (K // GROUP) * RECORD
POLICIES = ('stream', 'scan_replace', 'pin_one_bypass_rest', 'tile_first')


def model_layout():
    """Count full row/K tiles per projection, not fractional cache entries."""
    model = MODELS['qwen8']
    h, q, kv, f = model.hidden, model.q_dim, model.n_kv * model.head, model.ff

    def tiles(n, k):
        if n % ROWS or k % K:
            raise ValueError("this workload expects no tile padding")
        return (n // ROWS) * (k // K)

    projections = {'q': tiles(q,h), 'k': tiles(kv,h), 'v': tiles(kv,h),
                   'o': tiles(h,q), 'gate': tiles(f,h), 'up': tiles(f,h),
                   'down': tiles(h,f)}
    head = tiles(model.vocab,h)
    count = model.layers * sum(projections.values()) + head
    row = h // GROUP * RECORD
    # Input and output tables are distinct in this model. Norms are pinned
    # elsewhere and lookup traffic depends on requests, outside the scan.
    if model.tied or (model.body+model.embed)*RECORD != count*TILE*GROUP:
        raise ValueError('unexpected model layout')
    payload = count*TILE + row*model.vocab + model.norm_bytes
    pack = json.loads((ROOT/'results/pack8.json').read_text())
    if (pack['model'],pack['bits'],pack['payload_bytes']) != ('qwen3-8b',6,payload):
        raise ValueError('layout disagrees with packed W6 model')
    return dict(model=pack['model'],package_payload_B=payload,
                norm_B=model.norm_bytes,embedding_B=row*model.vocab,
                lookup_per_request_B=row,decoder_layers=model.layers,
                tiles_by_projection_per_layer=projections,head_tiles=head,
                tiles_per_scan=count,scan_B=count*TILE,
                static_pin_one_steady_fraction=1/count)


def activation_traffic(parallel_rows):
    """A8 values only. Activation scales go to the external group reducer."""
    if parallel_rows not in (1,2,4,8,16):
        raise ValueError('parallel rows must divide the tile')
    distinct = BATCH*K
    return dict(parallel_rows=parallel_rows,
                source_A8_B=distinct*(ROWS//parallel_rows),
                all_row_sinks_A8_B=distinct*ROWS)


def accesses(tiles, microbatches, steps, policy):
    """Start empty. Count physical B4 tile issues, including a finite cold fill.

    scan_replace finishes a model for one B4 microbatch before starting the next.
    tile_first processes every ready microbatch before advancing to the next tile.
    pin_one_bypass_rest requires a separate bypass path for other tiles.
    """
    if not all(type(n) is int and n>0 for n in (tiles,microbatches,steps)):
        raise ValueError('positive integer counts required')
    issues = tiles*microbatches*steps
    if policy == 'stream':
        hits, fills = 0, 0
    elif policy == 'pin_one_bypass_rest':
        hits, fills = microbatches*steps-1, 1
    elif policy in ('scan_replace','tile_first'):
        fills = 1 if tiles==1 else (issues if policy=='scan_replace' else tiles*steps)
        hits = issues-fills
    else:
        raise ValueError('unknown policy')
    return dict(policy=policy,issues=issues,hits=hits,hit_fraction=hits/issues,
                backing_matrix_read_B=(issues-hits)*TILE,
                local_fill_write_B=fills*TILE,local_replay_read_B=hits*TILE)


def report(steps=256):
    layout = model_layout()
    tiles = layout['tiles_per_scan']
    workloads = []
    for batches in (1,4,16):
        requests = BATCH*batches
        lookups = requests * steps * layout['lookup_per_request_B']
        policies = []
        for policy in POLICIES:
            record = accesses(tiles,batches,steps,policy)
            record['backing_matrix_plus_lookup_B_per_step'] = (
                record['backing_matrix_read_B']+lookups)/steps
            policies.append(record)
        workloads.append(dict(requests=requests,microbatches_per_step=batches,
                              lookup_B_per_step=lookups//steps,policies=policies))
    return dict(layout=layout,steps=steps,
                tile=dict(output_rows=ROWS,k=K,requests=BATCH,payload_B=TILE,
                          codes_B=ROWS*K*6//8,weight_scales_B=ROWS*K//GROUP*2,
                          distinct_A8_B=BATCH*K,distinct_A8_scales_fp32_B=4*BATCH*K//GROUP,
                          partials_int32_B=4*BATCH*ROWS*K//GROUP,
                          activation_broadcast=[activation_traffic(n) for n in (1,2,4,8,16)]),
                single_tile_repeated=[accesses(1,n,1,'tile_first') for n in (1,4,16)],
                scans=workloads)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--steps',type=int,default=256)
    parser.add_argument('--output',type=Path)
    args = parser.parse_args()
    data = json.dumps(report(args.steps),indent=2,allow_nan=False)+'\n'
    if args.output:
        args.output.write_text(data,encoding='utf-8')
    else:
        print(data,end='')
