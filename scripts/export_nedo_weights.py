"""Export NVIDIA NeDO checkpoint (PyTorch .pt) to raw float32 binary + reference test vectors.

Usage:
    ./.venv/bin/python scripts/export_nedo_weights.py <path/to/2026-12-08.pt>

No PyTorch dependency required: parses the standard PyTorch ZIP/pickle archive directly
into NumPy float32 arrays, writes ``shared/models/cloth/nedo_2026-12-08.bin`` and
``shared/test-vectors/nedo_cloth.json`` for bit-close verification of the C# / Vulkan port.
"""
import io
import json
import math
import pickle
import struct
import sys
import zipfile
from collections import OrderedDict
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
OUT_BIN = ROOT / "shared" / "models" / "cloth" / "nedo_2026-12-08.bin"
OUT_VECTORS = ROOT / "shared" / "test-vectors" / "nedo_cloth.json"


def load_pt_state_dict(pt_path: Path) -> OrderedDict:
    """Load a PyTorch state_dict ZIP archive into ``OrderedDict[str, np.ndarray]`` without torch."""
    zf = zipfile.ZipFile(pt_path, "r")
    names = zf.namelist()
    prefix = names[0].split("/")[0]
    storages = {}

    dtype_map = {
        "FloatStorage": np.float32,
        "DoubleStorage": np.float64,
        "HalfStorage": np.float16,
        "LongStorage": np.int64,
        "IntStorage": np.int32,
        "BoolStorage": np.bool_,
        "ByteStorage": np.uint8,
    }

    class _FakeStorage:
        def __init__(self, key, dtype):
            self.key = key
            self.dtype = dtype

    def _rebuild_tensor_v2(storage, offset, size, stride, requires_grad, backward_hooks):
        raw = storages[storage.key]
        arr = np.frombuffer(raw, dtype=storage.dtype)
        count = 1
        for d in size:
            count *= int(d)
        sub = arr[offset:offset + count].copy()
        return sub.reshape(tuple(int(d) for d in size)).astype(np.float32)

    class _Unpickler(pickle.Unpickler):
        def find_class(self, module, name):
            if module == "collections" and name == "OrderedDict":
                return OrderedDict
            if module == "torch._utils" and name == "_rebuild_tensor_v2":
                return _rebuild_tensor_v2
            if module == "torch" and name in dtype_map:
                return dtype_map[name]
            return super().find_class(module, name)

        def persistent_load(self, pid):
            # ('storage', dtype, key, location, numel)
            _, dt, key, _loc, _numel = pid
            if key not in storages:
                storages[key] = zf.read(f"{prefix}/data/{key}")
            return _FakeStorage(key, dt)

    pkl_bytes = zf.read(f"{prefix}/data.pkl")
    obj = _Unpickler(io.BytesIO(pkl_bytes)).load()
    zf.close()
    if isinstance(obj, dict) and "state_dict" in obj:
        obj = obj["state_dict"]
    elif isinstance(obj, dict) and "model" in obj:
        obj = obj["model"]
    elif isinstance(obj, dict) and "network" in obj:
        obj = obj["network"]
    return OrderedDict((k, np.asarray(v, dtype=np.float32)) for k, v in obj.items() if isinstance(v, np.ndarray))


def write_bin(sd: OrderedDict, out_path: Path):
    out_path.parent.mkdir(parents=True, exist_ok=True)
    width = int(sd["input_encoder.0.weight"].shape[0])
    depth = sum(1 for k in sd if k.startswith("blocks.") and k.endswith(".projection.weight"))
    buf = io.BytesIO()
    buf.write(b"NEDO")
    buf.write(struct.pack("<IIII", 1, width, depth, len(sd)))
    total_params = 0
    for name, arr in sd.items():
        nb = name.encode("utf-8")
        a = np.ascontiguousarray(arr, dtype="<f4")
        total_params += a.size
        buf.write(struct.pack("<I", len(nb)))
        buf.write(nb)
        buf.write(struct.pack("<I", a.ndim))
        for d in a.shape:
            buf.write(struct.pack("<I", int(d)))
        buf.write(a.tobytes())
    out_path.write_bytes(buf.getvalue())
    print(f"Wrote {out_path} ({out_path.stat().st_size} bytes, {len(sd)} tensors, {total_params} params, width={width}, depth={depth})")


# ---- Pure float32 NumPy reference of nedo/nn/network.py (LearnedOptimizer) ----

def _silu(x):
    return (x / (1.0 + np.exp(-x))).astype(np.float32)


def _gelu(x):
    # PyTorch exact GELU: 0.5 * x * (1 + erf(x / sqrt(2)))
    v = np.vectorize(lambda t: 0.5 * t * (1.0 + math.erf(t / math.sqrt(2.0))), otypes=[np.float32])
    return v(x)


def _layernorm(x, w, b, eps=1e-5):
    mean = x.mean(axis=-1, keepdims=True)
    var = ((x - mean) ** 2).mean(axis=-1, keepdims=True)
    return ((x - mean) / np.sqrt(var + np.float32(eps)) * w + b).astype(np.float32)


def _linear(x, w, b):
    return (x @ w.T + b).astype(np.float32)


def _soft_clip(v):
    return (10.0 * np.tanh(v / 10.0)).astype(np.float32)


def nedo_forward_ref(sd, gradient, last_gradient, last_update, log_scale, pinned, neighbors, row_ptr, max_log_scale=-3.5):
    raw_grad = np.where(pinned[:, None], 0.0, gradient).astype(np.float32)
    peak = float(np.abs(raw_grad).max())
    scale_div = peak if peak > 0.0 else 1.0
    scaled = raw_grad / np.float32(scale_div)
    free_count = max(int((~pinned).sum()) * 3, 1)
    tiny = float(np.finfo(np.float32).tiny)
    ms = max(float((scaled ** 2).sum()) / free_count, tiny)
    grad_rms = np.float32(max(peak * math.sqrt(ms), tiny))
    upd_scale = np.maximum(np.exp(log_scale.astype(np.float32)), np.float32(tiny))

    lg_m = np.where(pinned[:, None], 0.0, last_gradient).astype(np.float32)
    lu_m = np.where(pinned[:, None], 0.0, last_update).astype(np.float32)
    feats = np.concatenate([
        _soft_clip(raw_grad / grad_rms),
        _soft_clip(lg_m / grad_rms),
        _soft_clip(lu_m / upd_scale[None, :]),
    ], axis=-1).astype(np.float32)

    h = _linear(_silu(_linear(feats, sd["input_encoder.0.weight"], sd["input_encoder.0.bias"])),
                sd["input_encoder.2.weight"], sd["input_encoder.2.bias"])

    # MeanGraphBlock 0
    xn = _layernorm(h, sd["blocks.0.norm1.weight"], sd["blocks.0.norm1.bias"])
    nb_mean = np.zeros_like(xn)
    for i in range(len(xn)):
        s, e = int(row_ptr[i]), int(row_ptr[i + 1])
        if e > s:
            nb_mean[i] = xn[neighbors[s:e]].mean(axis=0)
    h = (h + _linear(nb_mean, sd["blocks.0.projection.weight"], sd["blocks.0.projection.bias"])).astype(np.float32)
    xn2 = _layernorm(h, sd["blocks.0.norm2.weight"], sd["blocks.0.norm2.bias"])
    mlp = _linear(_gelu(_linear(xn2, sd["blocks.0.mlp.0.weight"], sd["blocks.0.mlp.0.bias"])),
                  sd["blocks.0.mlp.2.weight"], sd["blocks.0.mlp.2.bias"])
    h = (h + mlp).astype(np.float32)

    normed = _layernorm(h, sd["output_norm.weight"], sd["output_norm.bias"])
    direction = np.tanh(_linear(_silu(_linear(normed, sd["direction_head.0.weight"], sd["direction_head.0.bias"])),
                                sd["direction_head.2.weight"], sd["direction_head.2.bias"])).astype(np.float32)
    pooled = normed.mean(axis=0, keepdims=True).astype(np.float32)
    ctrl = (2.0 * np.tanh(_linear(_silu(_linear(pooled, sd["scale_head.0.weight"], sd["scale_head.0.bias"])),
                                  sd["scale_head.2.weight"], sd["scale_head.2.bias"]) / 2.0) - 1.0).astype(np.float32)[0]
    next_log_scale = np.clip(log_scale + ctrl, -20.0, max_log_scale).astype(np.float32)
    update = (np.exp(next_log_scale)[None, :] * direction).astype(np.float32)
    return update, next_log_scale, raw_grad


def build_reference_vectors(sd: OrderedDict):
    # 6-vertex, 4-triangle cloth patch (2x3 grid in XY plane, Y-up, top 2 vertices pinned)
    rest = np.array([
        [0.0, 1.0, 0.0],
        [0.2, 1.0, 0.0],
        [0.0, 0.8, 0.0],
        [0.2, 0.8, 0.0],
        [0.0, 0.6, 0.0],
        [0.2, 0.6, 0.0],
    ], dtype=np.float32)
    faces = np.array([
        [0, 2, 3], [0, 3, 1],
        [2, 4, 5], [2, 5, 3],
    ], dtype=np.int32)
    pinned = np.array([True, True, False, False, False, False], dtype=bool)
    # Undirected edges + self-loops -> CSR
    edge_set = set()
    for a, b, c in faces:
        for u, v in ((a, b), (b, c), (c, a)):
            edge_set.add((int(u), int(v)))
            edge_set.add((int(v), int(u)))
    for i in range(len(rest)):
        edge_set.add((i, i))
    adj = [[] for _ in range(len(rest))]
    for u, v in sorted(edge_set):
        adj[v].append(u)
    row_ptr = [0]
    neighbors = []
    for lst in adj:
        neighbors.extend(lst)
        row_ptr.append(len(neighbors))
    neighbors_np = np.array(neighbors, dtype=np.int32)
    row_ptr_np = np.array(row_ptr, dtype=np.int32)

    grad = np.array([
        [0.0, 0.0, 0.0],
        [0.0, 0.0, 0.0],
        [0.12, -0.85, 0.04],
        [-0.08, -0.92, -0.03],
        [0.05, -1.15, 0.18],
        [-0.04, -1.10, -0.11],
    ], dtype=np.float32)
    last_grad = (grad * 0.5).astype(np.float32)
    last_upd = np.array([
        [0.0, 0.0, 0.0],
        [0.0, 0.0, 0.0],
        [1e-4, -3e-4, 2e-5],
        [-1e-4, -2.5e-4, -1e-5],
        [5e-5, -4e-4, 8e-5],
        [-5e-5, -3.5e-4, -6e-5],
    ], dtype=np.float32)
    log_scale = np.array([math.log(1e-4)] * 3, dtype=np.float32)

    upd, next_ls, raw_g = nedo_forward_ref(sd, grad, last_grad, last_upd, log_scale, pinned, neighbors_np, row_ptr_np)

    OUT_VECTORS.parent.mkdir(parents=True, exist_ok=True)
    vec = {
        "version": 1,
        "checkpoint": "2026-12-08.pt",
        "width": 96,
        "depth": 1,
        "rest": rest.tolist(),
        "faces": faces.tolist(),
        "pinned": pinned.tolist(),
        "neighbors": neighbors,
        "row_ptr": row_ptr,
        "gnn_step": {
            "gradient": grad.tolist(),
            "last_gradient": last_grad.tolist(),
            "last_update": last_upd.tolist(),
            "log_scale": log_scale.tolist(),
            "max_log_scale": -3.5,
            "expected_update": upd.tolist(),
            "expected_next_log_scale": next_ls.tolist(),
        },
    }
    OUT_VECTORS.write_text(json.dumps(vec, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {OUT_VECTORS}")


def main():
    pt_path = Path(sys.argv[1]) if len(sys.argv) > 1 else (
        Path("/home/dev/.gemini/antigravity-cli/brain/5f8a2f8f-3d53-4187-90c4-cfb1485c6c9f/scratch/nedo-upstream/checkpoints/2026-12-08.pt")
    )
    sd = load_pt_state_dict(pt_path)
    for k, v in sd.items():
        print(f"  {k:36s} {str(list(v.shape)):14s} {v.dtype}")
    write_bin(sd, OUT_BIN)
    build_reference_vectors(sd)


if __name__ == "__main__":
    main()
