"""LaMa for DirectML: the same network with its Fourier unit's MatMuls rewritten.

The Carve LaMa export multiplies a DFT matrix by a 5-D tensor ([N, N] x [b, c, h, w, 1]) 144 times;
DirectML refuses that broadcast. Since the last dimension is 1, A·x = (xᵀ·Aᵀ)ᵀ: Squeeze the 5-D
operand to 4-D, multiply by the transposed matrix on the other side, Unsqueeze back. Exact: on the
Windows test PC (GTX 1650, 2026-12-22) the outputs matched the original on the CPU (mean pixel
difference 0.000, worst 0.01 of 255) at 352 ms per inpaint instead of 1791 ms.

The downloaded model is never modified: the rewrite is written once to the app's cache.
"""

from __future__ import annotations

import hashlib
import logging
from pathlib import Path

from kutoon_engine.sfx.dictionary import user_data_dir

log = logging.getLogger(__name__)

CACHE_DIR = "cache"
AXIS = "kutoon_axis4"


def rewrite(model):
    """`model` (an onnx.ModelProto) with its 2-D x 5-D MatMuls rewritten; (model, how many)."""
    import numpy as np
    from onnx import helper, numpy_helper, shape_inference

    inferred = shape_inference.infer_shapes(model)
    rank: dict[str, int] = {}
    last: dict[str, int | None] = {}
    for v in list(inferred.graph.value_info) + list(inferred.graph.input):
        dims = v.type.tensor_type.shape.dim
        rank[v.name] = len(dims)
        last[v.name] = dims[-1].dim_value if dims else None
    for i in model.graph.initializer:
        rank[i.name] = len(i.dims)
        last[i.name] = i.dims[-1] if i.dims else None
    nodes, count = [], 0
    for n in model.graph.node:
        a, b = [*n.input, None, None][:2]
        if n.op_type == "MatMul" and rank.get(a) == 2 and rank.get(b) == 5 and last.get(b) == 1:
            p = f"{n.name}_kutoon"
            nodes += [
                helper.make_node("Squeeze", [b, AXIS], [p + "_sq"], name=p + "_sq"),
                helper.make_node("Transpose", [a], [p + "_aT"], name=p + "_aT", perm=[1, 0]),
                helper.make_node("MatMul", [p + "_sq", p + "_aT"], [p + "_mm"], name=p + "_mm"),
                helper.make_node("Unsqueeze", [p + "_mm", AXIS], [n.output[0]], name=p + "_un"),
            ]
            count += 1
        else:
            nodes.append(n)
    if count:
        model.graph.initializer.append(numpy_helper.from_array(np.array([4], np.int64), AXIS))
        del model.graph.node[:]
        model.graph.node.extend(nodes)
    return model, count


def dml_model(source: Path, cache: Path | None = None) -> Path:
    """The rewritten model for `source`, made once and kept in the cache (keyed by size and date)."""
    import onnx

    stat = source.stat()
    key = hashlib.sha256(f"{source.resolve()}:{stat.st_size}:{stat.st_mtime_ns}".encode()).hexdigest()[:12]
    folder = cache or (user_data_dir() / CACHE_DIR)
    target = folder / f"lama-dml-{key}.onnx"
    if target.is_file():
        return target
    model, count = rewrite(onnx.load(str(source)))
    if not count:
        return source  # another export: nothing DirectML would refuse
    folder.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(".tmp")
    onnx.save(model, str(tmp))
    tmp.replace(target)
    log.info("LaMa rewritten for DirectML (%d MatMuls): %s", count, target)
    return target
