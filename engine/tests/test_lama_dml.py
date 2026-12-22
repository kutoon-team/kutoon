"""LaMa rewritten for DirectML computes exactly what the original does."""

from __future__ import annotations

from pathlib import Path

import numpy as np
import onnx
import onnxruntime as ort
from onnx import TensorProto, helper, numpy_helper

from kutoon_engine.inpaint.lama_dml import dml_model, rewrite


def _graph(path: Path) -> None:
    """[4, 4] matrix x [1, 2, 3, 4, 1] tensor, as the Fourier unit does, then a ReLU."""
    a = numpy_helper.from_array(np.arange(16, dtype=np.float32).reshape(4, 4) / 10, "A")
    x = helper.make_tensor_value_info("x", TensorProto.FLOAT, [1, 2, 3, 4, 1])
    y = helper.make_tensor_value_info("y", TensorProto.FLOAT, [1, 2, 3, 4, 1])
    nodes = [
        helper.make_node("MatMul", ["A", "x"], ["m"], name="mm"),
        helper.make_node("Relu", ["m"], ["y"], name="relu"),
    ]
    graph = helper.make_graph(nodes, "fft", [x], [y], initializer=[a])
    model = helper.make_model(graph, opset_imports=[helper.make_opsetid("", 17)])
    model.ir_version = 9  # what onnxruntime reads (the real LaMa keeps its own)
    onnx.save(model, str(path))


def test_the_rewrite_is_exact_and_cached(tmp_path: Path) -> None:
    source = tmp_path / "lama.onnx"
    _graph(source)
    _model, count = rewrite(onnx.load(str(source)))
    assert count == 1
    target = dml_model(source, tmp_path / "cache")
    assert target != source and target.is_file()
    assert dml_model(source, tmp_path / "cache") == target, "made once"
    assert not any(n.op_type == "MatMul" and n.input[0] == "A" for n in onnx.load(str(target)).graph.node)
    x = np.random.default_rng(0).standard_normal((1, 2, 3, 4, 1)).astype(np.float32)
    run = lambda p: ort.InferenceSession(str(p), providers=["CPUExecutionProvider"]).run(None, {"x": x})[0]  # noqa: E731
    assert np.array_equal(run(source), run(target))
