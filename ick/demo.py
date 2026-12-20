"""A/B deployment demo on two deterministic gated feed-forward blocks."""
from pathlib import Path
import json
import numpy as np

from .image import compile_image
from .quant import project
from .runtime import Slots


def make_ffn(seed):
    rng = np.random.default_rng(seed)
    return {name:rng.normal(0, k**-.5, size=(n,k)).astype('f4') for name,n,k in
            [('gate',512,256), ('up',512,256), ('down',256,512)]}


def forward(x, fn):
    gate = fn('gate',x)
    return fn('down',(gate/(1+np.exp(-gate)))*fn('up',x))


def main():
    output = Path('build/demo')
    output.mkdir(parents=True,exist_ok=True)
    x = np.random.default_rng(1234).normal(size=(4,256)).astype('f4')
    models = {i:make_ffn(i) for i in [1,2]}
    for i, weights in models.items():
        (output/f'{i}.ick').write_bytes(compile_image(i, weights.items()))
    slots = Slots(1<<20)
    slots.switch(slots.stage((output/'1.ick').read_bytes()))
    results, outputs = [], []
    for number in [1,2,1]:
        with slots.pin() as (img,epoch):
            if number != img.image_id:
                raise RuntimeError("unexpected model")
            if epoch==1:
                slots.stage((output/'2.ick').read_bytes())
                try:
                    slots.switch(2)
                except RuntimeError:
                    pass
                else:
                    raise RuntimeError("switched during an in-flight request")
            y = forward(x,lambda key,a: project(img.matrices[key],a))
            ref = forward(x,lambda key,a: a @ models[number][key].T)
            results.append(dict(id=number,epoch=epoch,size_bytes=img.size,
                                relative_l2=float(np.linalg.norm(y-ref)/np.linalg.norm(ref))))
            outputs.append(y)
        if epoch<3:
            slots.switch(3-number)
    np.testing.assert_array_equal(outputs[0],outputs[2])
    if np.array_equal(outputs[0],outputs[1]):
        raise RuntimeError('model outputs identical')
    print(json.dumps(dict(workload='synthetic SwiGLU 4x256',runs=results,
                          rollback_bit_exact=True),indent=2))


if __name__=='__main__':
    main()
