"""Validation of uploaded 3D models (dependency-free).

The contract a 3D client relies on:

* humanoid  -> ONE .glb: 52-bone Mixamo rig, mesh AND textures embedded.
* generic   -> a rigged .fbx PLUS its basecolor .png (an FBX embeds no
  texture, and the PNG belongs to exactly that mesh — same run).
* none      -> ONE unrigged .glb with mesh and texture embedded (static
  props: the AV3D-9 building models — no skeleton is the point).

Both failure modes below have been seen in the wild and are silent:
a GLB whose only texture is a 2x2 placeholder (a known generation glitch —
the model renders flat grey), and an FBX shipped without its PNG.

Pure stdlib: a GLB is a 12-byte header + a JSON chunk + a BIN chunk, so the
structure can be read without a glTF library.
"""
import json
import math
import struct
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Union

from app.core.log import get_logger

logger = get_logger(__name__)

MIXAMO_JOINT_COUNT = 52
# A texture this small is never real content — it is the known "empty texture"
# artefact of a failed bake.
MIN_TEXTURE_DIM = 8
MAX_TEXTURE_SIDE = 8192
MAX_TEXTURE_PIXELS = 8192 * 8192
# Above this many vertices a primitive is sampled instead of read completely —
# proportions do not get better from the last 100k points.
MAX_POSITION_SAMPLES = 200_000
# The triangle reader and the walk-surface analysis that used it are gone
# (2026-07-28): deciding from a mesh where a figure stands is an automatic
# repair, and it picked the campus ROOFS over the ground. Where the walkable
# surface sits is the admin's walk_y dial.


def _png_size(data: bytes) -> Optional[Tuple[int, int]]:
    """(width, height) of a PNG from its IHDR, or None if it isn't a PNG."""
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        return None
    return struct.unpack(">II", data[16:24])


def _jpeg_size(data: bytes) -> Optional[Tuple[int, int]]:
    """(width, height) of a JPEG from its first SOF marker, or None."""
    if len(data) < 4 or data[:2] != b"\xff\xd8":
        return None
    i = 2
    while i + 9 < len(data):
        if data[i] != 0xFF:
            i += 1
            continue
        marker = data[i + 1]
        if 0xC0 <= marker <= 0xCF and marker not in (0xC4, 0xC8, 0xCC):
            h, w = struct.unpack(">HH", data[i + 5:i + 9])
            return (w, h)
        seg_len = struct.unpack(">H", data[i + 2:i + 4])[0]
        i += 2 + seg_len
    return None


def _webp_size(data: bytes) -> Optional[Tuple[int, int]]:
    """Read the canvas dimensions from a RIFF WebP header without decoding."""
    if len(data) < 20 or data[:4] != b'RIFF' or data[8:12] != b'WEBP':
        return None
    end = struct.unpack_from('<I', data, 4)[0] + 8
    if end > len(data):
        return None
    offset = 12
    while offset + 8 <= end:
        kind = data[offset:offset + 4]
        size = struct.unpack_from('<I', data, offset + 4)[0]
        start = offset + 8
        if start + size > end:
            return None
        chunk = data[start:start + size]
        if kind == b'VP8 ' and len(chunk) >= 10 and chunk[3:6] == b'\x9d\x01\x2a':
            w, h = struct.unpack_from('<HH', chunk, 6)
            return w & 0x3fff, h & 0x3fff
        if kind == b'VP8L' and len(chunk) >= 5 and chunk[0] == 0x2f:
            bits = int.from_bytes(chunk[1:5], 'little')
            return (bits & 0x3fff) + 1, ((bits >> 14) & 0x3fff) + 1
        if kind == b'VP8X' and len(chunk) >= 10:
            return (int.from_bytes(chunk[4:7], 'little') + 1,
                    int.from_bytes(chunk[7:10], 'little') + 1)
        offset = start + size + size % 2
    return None


def _image_size(data: bytes) -> Optional[Tuple[int, int]]:
    return _png_size(data) or _jpeg_size(data) or _webp_size(data)


def texture_image_index(gltf: dict, texture: dict) -> int:
    """Resolve a texture's preferred WebP image or its PNG/JPEG core source.

    A core fallback must remain valid even when the WebP extension is used.
    """
    images = gltf.get('images') or []

    def source_index(value, mime_types):
        if (not isinstance(value, int) or isinstance(value, bool)
                or not 0 <= value < len(images)):
            raise ValueError('invalid texture image index')
        image = images[value]
        if not isinstance(image, dict) or image.get('mimeType') not in mime_types:
            raise ValueError('texture source has an incompatible image mimeType')
        return value

    if not isinstance(texture, dict):
        raise ValueError('invalid texture')
    if 'extensions' in texture:
        extensions = texture['extensions']
        if not isinstance(extensions, dict):
            raise ValueError('texture extensions must be an object')
        unknown = set(extensions) - {'EXT_texture_webp'}
        if unknown:
            raise ValueError('unsupported texture extensions: ' + ', '.join(sorted(unknown)))
        if 'EXT_texture_webp' in extensions:
            if 'EXT_texture_webp' not in (gltf.get('extensionsUsed') or []):
                raise ValueError('EXT_texture_webp is missing from extensionsUsed')
            extension = extensions['EXT_texture_webp']
            if not isinstance(extension, dict):
                raise ValueError('EXT_texture_webp must be an object')
            index = source_index(extension.get('source'), ('image/webp',))
            if 'source' in texture:
                source_index(texture['source'], ('image/png', 'image/jpeg'))
            return index
    return source_index(texture.get('source'), ('image/png', 'image/jpeg'))


def _validate_texture_image(image: dict, raw: bytes) -> None:
    """Check the header and resource limits before decoding one embedded image."""
    import io
    from PIL import Image

    mime = image.get('mimeType')
    formats = {'image/png': 'PNG', 'image/jpeg': 'JPEG', 'image/webp': 'WEBP'}
    matches = (mime == 'image/png' and raw.startswith(b'\x89PNG\r\n\x1a\n')
               or mime == 'image/jpeg' and raw.startswith(b'\xff\xd8\xff')
               or mime == 'image/webp' and len(raw) >= 12
               and raw[:4] == b'RIFF' and raw[8:12] == b'WEBP')
    if not matches:
        raise ValueError('image mimeType and byte magic do not match')
    try:
        with Image.open(io.BytesIO(raw)) as decoded:
            width, height = decoded.size
            if (width <= 0 or height <= 0 or width > MAX_TEXTURE_SIDE
                    or height > MAX_TEXTURE_SIDE or width * height > MAX_TEXTURE_PIXELS):
                raise ValueError('texture dimensions exceed limits')
            if decoded.format != formats[mime]:
                raise ValueError('image format does not match mimeType')
            if getattr(decoded, 'n_frames', 1) != 1:
                raise ValueError('animated textures are unsupported')
            decoded.load()
    except (OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ValueError(f'unusable embedded texture: {exc}') from exc


def material_names(gltf: Dict[str, Any]) -> List[str]:
    """The names of a glTF document's materials, in FILE order.

    A prop's TEXTURE SLOTS are read off exactly this list (``props.detect_slots``
    — a material called ``slot_poster`` or ``picture`` is a surface a picture can
    later be hung on), which is why it travels with every GLB check. Materials
    without a name are left out: an unnamed one can never spell a slot, and a
    placeholder in the list would only have to be filtered by every caller.
    """
    out: List[str] = []
    for mat in (gltf.get("materials") or []):
        if not isinstance(mat, dict):
            continue
        name = str(mat.get("name") or "").strip()
        if name:
            out.append(name)
    return out


def parse_glb(data: bytes) -> Dict[str, Any]:
    """Reads the glTF JSON + embedded image sizes out of a GLB container.

    Returns ``{gltf, images, material_names, joints, joint_count, bin}`` —
    ``bin`` is the raw BIN chunk (needed to decode geometry, see
    ``glb_bounds``); callers index by key, so the extra entries change nothing
    for them.
    """
    if len(data) < 20 or data[:4] != b"glTF":
        raise ValueError("not a GLB file (magic missing)")
    _magic, version, _length = struct.unpack("<III", data[:12])
    if version != 2:
        raise ValueError(f"unsupported glTF version: {version}")

    gltf: Dict[str, Any] = {}
    bin_chunk = b""
    offset = 12
    while offset + 8 <= len(data):
        chunk_len, chunk_type = struct.unpack("<II", data[offset:offset + 8])
        body = data[offset + 8:offset + 8 + chunk_len]
        if chunk_type == 0x4E4F534A:      # 'JSON'
            gltf = json.loads(body.decode("utf-8"))
        elif chunk_type == 0x004E4942:    # 'BIN'
            bin_chunk = body
        offset += 8 + chunk_len + ((4 - chunk_len % 4) % 4)

    views = gltf.get("bufferViews") or []
    images: List[Dict[str, Any]] = []
    for img in (gltf.get("images") or []):
        entry: Dict[str, Any] = {"name": img.get("name", "")}
        idx = img.get("bufferView")
        if idx is not None and 0 <= idx < len(views):
            bv = views[idx]
            start = int(bv.get("byteOffset", 0))
            end = start + int(bv.get("byteLength", 0))
            size = _image_size(bin_chunk[start:end])
            entry["embedded"] = True
            entry["size"] = size
        else:
            # An external URI is not embedded — the client would have to fetch
            # a file we do not ship.
            entry["embedded"] = False
            entry["uri"] = img.get("uri", "")
        images.append(entry)

    joints: List[str] = []
    nodes = gltf.get("nodes") or []
    skins = gltf.get("skins") or []
    if skins:
        for j in (skins[0].get("joints") or []):
            if 0 <= j < len(nodes):
                joints.append(str(nodes[j].get("name", "")))
    return {"gltf": gltf, "images": images,
            "material_names": material_names(gltf), "joints": joints,
            "joint_count": len(joints), "bin": bin_chunk}


# ── Capability probe: what a stored mesh BRINGS ─────────────────────────
# Two mesh shapes reach our stores, and they are not interchangeable: a
# TEXTURED mesh (UVs + texture images) and a VERTEX-COLOURED one (colour in
# COLOR_0, material KHR_materials_unlit, no UVs, no image at all). Both render
# fine, but every post-process that re-bakes a texture — the mesh→mesh
# reduction, an FBX rigging, later maps — needs the textured shape. The probe
# answers that from the FILE; which alias produced it is irrelevant (and a
# name in the code would be a lie the moment a new alias appears).


class MeshNotShrinkable(ValueError):
    """A stored mesh cannot be reduced / re-textured — carries the reason.

    Raised by the ``trigger_shrink`` entry points so the reason reaches the
    route (and from there the admin) instead of turning into a bare False.
    """

    def __init__(self, reason: str):
        super().__init__(reason)
        self.reason = reason


def read_glb_json(path: Union[str, Path]) -> Dict[str, Any]:
    """The glTF JSON of a GLB, read from the HEADER + JSON chunk ONLY.

    A GLB is a 12-byte header followed by length/type-prefixed chunks, and the
    JSON chunk comes first per spec — so everything the capability probe needs
    sits in the first few hundred kB of a file that may be >100 MB. Chunks
    before the JSON one are skipped by ``seek``, never read.

    Raises ValueError when the file is not a readable glTF 2 container.
    """
    with open(path, "rb") as fh:
        header = fh.read(12)
        if len(header) < 12 or header[:4] != b"glTF":
            raise ValueError("not a GLB file (magic missing)")
        _magic, version, _length = struct.unpack("<III", header)
        if version != 2:
            raise ValueError(f"unsupported glTF version: {version}")
        while True:
            head = fh.read(8)
            if len(head) < 8:
                raise ValueError("no JSON chunk in the GLB")
            chunk_len, chunk_type = struct.unpack("<II", head)
            if chunk_type == 0x4E4F534A:      # 'JSON'
                body = fh.read(chunk_len)
                if len(body) < chunk_len:
                    raise ValueError("truncated JSON chunk")
                return json.loads(body.decode("utf-8"))
            fh.seek(chunk_len + ((4 - chunk_len % 4) % 4), 1)


def gltf_capabilities(gltf: Dict[str, Any]) -> Dict[str, Any]:
    """What a glTF document brings: ``{images, uv, vertex_colors, unlit,
    meshes}``.

    ``images`` counts the texture images the document declares, ``uv`` is True
    as soon as ONE primitive carries a ``TEXCOORD_*`` attribute,
    ``vertex_colors`` likewise for ``COLOR_*``, ``unlit`` reports the
    ``KHR_materials_unlit`` extension. Every mesh of the document is looked at,
    not only the ones the default scene reaches — a re-bake would have to cope
    with all of them.
    """
    uv = False
    vertex_colors = False
    meshes = gltf.get("meshes") or []
    for mesh in meshes:
        for prim in (mesh.get("primitives") or []):
            attrs = prim.get("attributes") or {}
            if not isinstance(attrs, dict):
                continue
            for key in attrs:
                if str(key).startswith("TEXCOORD_"):
                    uv = True
                elif str(key).startswith("COLOR_"):
                    vertex_colors = True
    return {
        "images": len(gltf.get("images") or []),
        "uv": uv,
        "vertex_colors": vertex_colors,
        "unlit": "KHR_materials_unlit" in (gltf.get("extensionsUsed") or []),
        "meshes": len(meshes),
    }


def glb_capabilities_at(path: Union[str, Path]) -> Dict[str, Any]:
    """``gltf_capabilities`` of a STORED GLB — header + JSON chunk only, so a
    100-MB mesh costs a few hundred kB of reading."""
    return gltf_capabilities(read_glb_json(path))


def glb_material_names_at(path: Union[str, Path]) -> List[str]:
    """:func:`material_names` of a STORED GLB — header + JSON chunk only, for
    the same reason as :func:`glb_capabilities_at`.

    Raises ValueError when the file is not a readable glTF 2 container; the
    caller decides whether that blocks anything.
    """
    return material_names(read_glb_json(path))


def shrink_capability(path: Union[str, Path]) -> Dict[str, Any]:
    """Can this stored mesh be reduced / re-textured? ``{shrinkable, reason,
    caps}`` — ``reason`` is a short human sentence and empty when it can.

    The blocking condition is what the FILE lacks: no UV coordinates and/or no
    texture image means the reduction has nothing to bake the texture onto (or
    nothing to bake). A file we cannot read is NOT blocked — only a positive
    finding blocks, so an exotic or non-GLB entry keeps its action and the
    gateway stays the authority on it.
    """
    try:
        caps = glb_capabilities_at(path)
    except (OSError, ValueError, KeyError, struct.error,
            json.JSONDecodeError, UnicodeDecodeError):
        return {"shrinkable": True, "reason": "", "caps": {}}
    uv = bool(caps.get("uv"))
    images = int(caps.get("images") or 0)
    if uv and images:
        return {"shrinkable": True, "reason": "", "caps": caps}
    if not uv and caps.get("vertex_colors"):
        reason = ("vertex-coloured mesh without UVs — a reduction would have "
                  "nothing to re-bake")
    elif not uv and not images:
        reason = ("mesh without UVs and without a texture image — a reduction "
                  "would have nothing to re-bake")
    elif not uv:
        reason = ("mesh without UV coordinates — the reduction cannot bake the "
                  "texture onto the new topology")
    else:
        reason = ("mesh without an embedded texture image — the reduction has "
                  "nothing to re-bake")
    return {"shrinkable": False, "reason": reason, "caps": caps}


# ── Geometry: raw-axis bounding box ─────────────────────────────────────
# Only the glTF node tree + POSITION accessors are needed, so this stays in
# the same dependency-free style as the validators above.


def _mat_identity() -> List[List[float]]:
    return [[1.0, 0.0, 0.0, 0.0], [0.0, 1.0, 0.0, 0.0],
            [0.0, 0.0, 1.0, 0.0], [0.0, 0.0, 0.0, 1.0]]


def _mat_mul(a: List[List[float]], b: List[List[float]]) -> List[List[float]]:
    return [[sum(a[i][k] * b[k][j] for k in range(4)) for j in range(4)]
            for i in range(4)]


def _node_matrix(node: Dict[str, Any]) -> List[List[float]]:
    """Local transform of a glTF node as a row-major 4x4 — either its explicit
    ``matrix`` (16 floats, COLUMN-major per spec) or T·R·S from the separate
    translation / rotation (quaternion xyzw) / scale fields."""
    m = node.get("matrix")
    if isinstance(m, (list, tuple)) and len(m) == 16:
        return [[float(m[c * 4 + r]) for c in range(4)] for r in range(4)]
    t = node.get("translation") or [0.0, 0.0, 0.0]
    q = node.get("rotation") or [0.0, 0.0, 0.0, 1.0]
    s = node.get("scale") or [1.0, 1.0, 1.0]
    x, y, z, w = (float(q[0]), float(q[1]), float(q[2]), float(q[3]))
    rot = [[1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
           [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
           [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)]]
    sc = [float(s[0]), float(s[1]), float(s[2])]
    tr = [float(t[0]), float(t[1]), float(t[2])]
    return [[rot[r][0] * sc[0], rot[r][1] * sc[1], rot[r][2] * sc[2], tr[r]]
            for r in range(3)] + [[0.0, 0.0, 0.0, 1.0]]


def _mat_apply(m: List[List[float]], p: Sequence[float]) -> Tuple[float, float, float]:
    x, y, z = float(p[0]), float(p[1]), float(p[2])
    return (m[0][0] * x + m[0][1] * y + m[0][2] * z + m[0][3],
            m[1][0] * x + m[1][1] * y + m[1][2] * z + m[1][3],
            m[2][0] * x + m[2][1] * y + m[2][2] * z + m[2][3])


def _accessor_corners(acc: Dict[str, Any]) -> Optional[List[Tuple[float, float, float]]]:
    """The 8 corners of an accessor's declared min/max box (the glTF spec
    requires both on POSITION accessors, sparse and Draco included)."""
    mn, mx = acc.get("min"), acc.get("max")
    if not (isinstance(mn, (list, tuple)) and isinstance(mx, (list, tuple))):
        return None
    if len(mn) < 3 or len(mx) < 3:
        return None
    return [(float(a[0]), float(b[1]), float(c[2]))
            for a in (mn, mx) for b in (mn, mx) for c in (mn, mx)]


def _accessor_vec3(acc: Dict[str, Any], views: List[Dict[str, Any]],
                   bin_chunk: bytes, step: int = 1) -> List[Tuple[float, float, float]]:
    """Raw FLOAT/VEC3 data of an accessor out of the GLB's BIN chunk, every
    ``step``-th element. Sparse and Draco-compressed accessors cannot be read
    this way and yield []."""
    if acc.get("sparse") is not None:
        return []
    if acc.get("componentType") != 5126 or acc.get("type") != "VEC3":
        return []
    bv_idx = acc.get("bufferView")
    if not isinstance(bv_idx, int) or not (0 <= bv_idx < len(views)):
        return []
    bv = views[bv_idx]
    if int(bv.get("buffer", 0)) != 0:
        # Only buffer 0 is the embedded BIN chunk; an external buffer is a
        # file we do not have.
        return []
    stride = int(bv.get("byteStride") or 12)
    if stride < 12:
        return []
    base = int(bv.get("byteOffset", 0)) + int(acc.get("byteOffset", 0))
    count = int(acc.get("count") or 0)
    if count <= 0 or base < 0:
        return []
    out: List[Tuple[float, float, float]] = []
    for i in range(0, count, max(1, step)):
        off = base + i * stride
        if off < 0 or off + 12 > len(bin_chunk):
            break
        out.append(struct.unpack_from("<fff", bin_chunk, off))
    return out


def _accessor_positions(acc: Dict[str, Any], views: List[Dict[str, Any]],
                        bin_chunk: bytes) -> List[Tuple[float, float, float]]:
    """Positions of an accessor, SAMPLED down to ``MAX_POSITION_SAMPLES`` —
    the fallback for the (spec-violating) accessors without min/max, where
    only the extent matters."""
    count = int(acc.get("count") or 0)
    step = 1 if count <= MAX_POSITION_SAMPLES else math.ceil(count / MAX_POSITION_SAMPLES)
    return _accessor_vec3(acc, views, bin_chunk, step)


def _iter_primitives(gltf: Dict[str, Any]):
    """Yields ``(primitive, world_matrix)`` for every mesh primitive of the
    default scene, node transforms already accumulated — the node walk exists
    once for the bounding box and the walk-surface analysis alike."""
    nodes = gltf.get("nodes") or []
    meshes = gltf.get("meshes") or []
    scenes = gltf.get("scenes") or []

    roots: List[Any] = []
    scene_idx = gltf.get("scene", 0)
    if scenes:
        if isinstance(scene_idx, int) and 0 <= scene_idx < len(scenes):
            roots = list(scenes[scene_idx].get("nodes") or [])
        else:
            for sc in scenes:
                roots.extend(sc.get("nodes") or [])
    if not roots:
        roots = list(range(len(nodes)))

    # (node index, world matrix of the PARENT, ancestor chain) — the chain
    # guards against a cyclic node graph.
    stack: List[Tuple[Any, List[List[float]], Tuple[int, ...]]] = [
        (i, _mat_identity(), ()) for i in roots]
    while stack:
        idx, parent, chain = stack.pop()
        if not isinstance(idx, int) or not (0 <= idx < len(nodes)) or idx in chain:
            continue
        node = nodes[idx]
        world = _mat_mul(parent, _node_matrix(node))
        mesh_idx = node.get("mesh")
        if isinstance(mesh_idx, int) and 0 <= mesh_idx < len(meshes):
            for prim in (meshes[mesh_idx].get("primitives") or []):
                yield prim, world
        for child in (node.get("children") or []):
            stack.append((child, world, chain + (idx,)))


def glb_bounds(data: bytes) -> Optional[Tuple[List[float], List[float]]]:
    """Raw-axis AABB (min, max) of all rendered POSITION data in a GLB —
    node transforms applied; None when nothing is measurable.

    "Raw-axis" means the MESH axes as they come out of the file: no
    orientation fix, no normalization. Callers turn (max - min) into the
    ``bbox`` edge lengths that the prop dims are derived from
    (``app/core/props.py``). Never raises — an unreadable or exotic file
    (Draco-only geometry, external buffers) simply yields None.
    """
    try:
        info = parse_glb(data)
        gltf: Dict[str, Any] = info["gltf"]
        bin_chunk: bytes = info.get("bin") or b""
        accessors = gltf.get("accessors") or []
        views = gltf.get("bufferViews") or []

        lo = [math.inf] * 3
        hi = [-math.inf] * 3
        for prim, world in _iter_primitives(gltf):
            acc_idx = (prim.get("attributes") or {}).get("POSITION")
            if not isinstance(acc_idx, int) or not (0 <= acc_idx < len(accessors)):
                continue
            acc = accessors[acc_idx]
            pts = _accessor_corners(acc)
            if pts is None:
                pts = _accessor_positions(acc, views, bin_chunk)
            for p in pts:
                wp = _mat_apply(world, p)
                for k in range(3):
                    if wp[k] < lo[k]:
                        lo[k] = wp[k]
                    if wp[k] > hi[k]:
                        hi[k] = wp[k]
    except (ValueError, KeyError, IndexError, TypeError, struct.error,
            json.JSONDecodeError):
        return None
    if any(not math.isfinite(v) for v in lo + hi):
        return None
    return (lo, hi)


def rig_frames_preserved(before: bytes, after: bytes,
                         tol_deg: float = 5.0, *,
                         base_joints_only: bool = False,
                         allowed_deg: Optional[Dict[str, float]] = None) -> Dict[str, Any]:
    """Whether a refinement kept every skin joint's LOCAL ROTATION frame.

    ``{ok, errors}``. The invariant behind it: none of our mesh steps
    (re-encode, reduce, normalize) has any business changing a joint's local
    rotation. A Blender round trip CAN rewrite all of them consistently — the
    rest pose still binds perfectly, so ordinary validation passes — but the
    clients apply the shared Mixamo clips INTO those local frames, and a rig
    in a re-derived convention animates broken (2026-08-06: hips pitched
    ~90-180° on 57 store files). Joints are matched by node name; a joint
    that disappeared is an error, a ``before`` without skins passes (nothing
    to preserve). Never raises — an unreadable file yields ok with a warning
    in ``errors``-free form, because only a POSITIVE finding may block.

    ``allowed_deg`` maps a NORMALISED joint name (``rig_contract.norm_bone_name``)
    to the rotation a step deliberately applied to that joint (normalize's head
    untwist reports it); that joint may then move up to that angle plus
    ``tol_deg``. Every other joint keeps the plain tolerance.
    """
    def _joint_rots(data: bytes) -> Optional[Dict[str, List[float]]]:
        try:
            gltf = parse_glb(data)["gltf"]
            nodes = gltf.get("nodes") or []
            out: Dict[str, List[float]] = {}
            for skin in gltf.get("skins") or []:
                for j in skin.get("joints") or []:
                    if isinstance(j, int) and 0 <= j < len(nodes):
                        n = nodes[j]
                        name = str(n.get("name") or f"joint{j}")
                        out[name] = [float(v) for v in
                                     (n.get("rotation") or [0, 0, 0, 1])]
            return out
        except (ValueError, KeyError, IndexError, TypeError, struct.error,
                json.JSONDecodeError):
            return None

    b = _joint_rots(before)
    if not b:
        return {"ok": True, "errors": []}     # no skins / unreadable: no claim
    a = _joint_rots(after)
    if a is None:
        return {"ok": True, "errors": []}
    errors: List[str] = []
    for name, qb in b.items():
        if base_joints_only:
            from app.core.rig_contract import BASE_JOINT_KEYS, norm_bone_name
            if norm_bone_name(name) not in BASE_JOINT_KEYS:
                continue
        qa = a.get(name)
        if qa is None:
            errors.append(f"joint '{name}' disappeared")
            continue
        # from the turn itself, not from acos(dot): near 1 that makes 0.05° out of a float32 rounding of 1e-7
        ax, ay, az, aw = qa
        bx, by, bz, bw = qb
        turn = math.hypot(bw * ax - aw * bx - (ay * bz - az * by), bw * ay - aw * by - (az * bx - ax * bz),
                          bw * az - aw * bz - (ax * by - ay * bx))
        ang = math.degrees(2 * math.atan2(turn, abs(sum(x * y for x, y in zip(qa, qb)))))
        limit = tol_deg
        if allowed_deg:
            from app.core.rig_contract import norm_bone_name
            extra = abs(float(allowed_deg.get(norm_bone_name(name), 0.0)))
            if math.isfinite(extra):
                limit += extra
        if ang > limit:
            errors.append(f"joint '{name}' frame rotated {ang:.1f}°")
    if errors:
        head = errors[:3]
        if len(errors) > 3:
            head.append(f"... and {len(errors) - 3} more")
        return {"ok": False, "errors": head}
    return {"ok": True, "errors": []}


# ── Geometry: walkable floor height (contract § B6 no. 7) ───────────────
def _has_non_texture_color(gltf: Dict[str, Any]) -> bool:
    """True when a texture-free GLB still carries intentional colour: vertex
    colours (``COLOR_*``) or an explicit non-default PBR ``baseColorFactor``
    (e.g. procedural/CAD multi-material models such as Dust-9B)."""
    if gltf_capabilities(gltf).get("vertex_colors"):
        return True
    for mat in gltf.get("materials") or []:
        if not isinstance(mat, dict):
            continue
        pbr = mat.get("pbrMetallicRoughness")
        if not isinstance(pbr, dict):
            continue
        factor = pbr.get("baseColorFactor")
        if isinstance(factor, (list, tuple)) and len(factor) >= 3:
            try:
                rgb = [float(factor[i]) for i in range(3)]
            except (TypeError, ValueError):
                continue
            if any(abs(c - 1.0) > 1e-3 for c in rgb):
                return True
    return False


def _check_embedded_textures(info: Dict[str, Any], subject: str,
                             errors: List[str], warnings: List[str],
                             *, allow_material_color: bool = False) -> None:
    """Shared texture gate: at least one REAL embedded image (external URIs
    do not ship with the file; a tiny image is the known empty-texture
    artefact of a failed bake). Static models may alternatively carry colour
    via vertex colours or explicit PBR ``baseColorFactor`` materials. Appends
    findings in place."""
    embedded = [i for i in info["images"] if i.get("embedded")]
    if not info["images"]:
        if allow_material_color and _has_non_texture_color(info["gltf"]):
            return
        errors.append(f"no texture in the GLB — a {subject} must embed it")
    elif not embedded:
        errors.append("textures are referenced externally, not embedded")
    else:
        # At least ONE real-sized image must exist. Additional SMALL maps are
        # legitimate (a uniform 4x4 metallic-roughness map is valid glTF —
        # AV3D-14 GLBs ship one); the failed-bake artefact is a file whose
        # ONLY embedded texture is tiny.
        sizes = [img.get("size") for img in embedded]
        known = [sz for sz in sizes if sz]
        real = [sz for sz in known if max(sz) >= MIN_TEXTURE_DIM]
        if known and not real:
            sz = known[0]
            errors.append(
                f"texture is {sz[0]}x{sz[1]} px — that is the known "
                "empty-texture artefact of a failed generation, not a result")
        elif not known:
            warnings.append("embedded texture size could not be read")


def validate_glb(data: bytes, extension_names=None) -> Dict[str, Any]:
    """Validate canonical Mixamo base joints and declared optional groups.

    ``extension_names`` maps full names to ``{parent, group}`` declarations
    from extension_rig.extension_bone_names. Groups must be complete or absent;
    their names are exact, while base identity follows normBoneName. HairDeck
    spring-chain joints (``rig_contract.HAIR_CHAIN_JOINT_RE``) are declared by
    that rule, and their parent is checked by ``rig_contract.hair_chain_parent``.

    Returns {"ok", "errors": [...], "warnings": [...], "joint_count", "rig",
    "material_names"}. The material names are not a criterion — they ride along
    because the ingest reads the prop's texture slots off them.
    """
    errors: List[str] = []
    warnings: List[str] = []
    try:
        info = parse_glb(data)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError, UnicodeDecodeError,
            struct.error, json.JSONDecodeError) as e:
        return {"ok": False, "errors": [f"GLB unreadable: {e}"],
                "warnings": [], "joint_count": 0, "rig": "generic",
                "material_names": []}

    # The humanoid contract covers all skins. Keep parse_glb's existing
    # first-skin view unchanged for static/generic consumers.
    nodes = info["gltf"].get("nodes", [])
    skins = info["gltf"].get("skins", [])
    structure_errors = []
    if not isinstance(nodes, list) or any(not isinstance(n, dict) for n in nodes):
        structure_errors.append("nodes must be a list of objects")
    if not isinstance(skins, list):
        structure_errors.append("skins must be a list of objects")
    else:
        for skin in skins:
            if not isinstance(skin, dict) or not isinstance(skin.get("joints"), list):
                structure_errors.append("skin must be an object with a joints list")
    if isinstance(nodes, list):
        for node in nodes:
            if not isinstance(node, dict):
                continue
            children = node.get("children", [])
            if not isinstance(children, list) or any(
                    type(child) is not int or not 0 <= child < len(nodes) for child in children):
                structure_errors.append("children must be a list of valid integer node indices")
    if structure_errors:
        return {"ok": False, "errors": structure_errors, "warnings": [],
                "joint_count": 0, "rig": "generic", "material_names": info["material_names"]}
    joint_indices = set()
    joints = []
    contract_errors = []
    for skin in skins:
        local = set()
        for index in skin.get("joints") or []:
            if type(index) is not int or not 0 <= index < len(nodes):
                contract_errors.append("invalid skin joint index")
                continue
            if index not in joint_indices or index in local:
                joints.append(str(nodes[index].get("name", "")))
            joint_indices.add(index)
            local.add(index)
    count = len(joints)
    from app.core.rig_contract import BASE_JOINT_KEYS, HAIR_CHAIN_JOINT_RE, hair_chain_parent, norm_bone_name
    keys = [norm_bone_name(j) for j in joints]
    present = set(keys)
    if len(keys) != len(present):
        contract_errors.append("duplicate joint names after normalization")
    missing = BASE_JOINT_KEYS - present
    if missing:
        contract_errors.append("missing base joints: " + ", ".join(sorted(missing)))
    declarations = extension_names or {}
    if not isinstance(declarations, dict):
        raise ValueError("extension_names must map full names to parent/group declarations")
    extra = {j for j in joints if norm_bone_name(j) not in BASE_JOINT_KEYS}
    hair_chain = {j for j in extra if HAIR_CHAIN_JOINT_RE.match(j)}
    foreign = extra - declarations.keys() - hair_chain
    if foreign:
        contract_errors.append("undeclared joints: " + ", ".join(sorted(foreign)))
    groups = {}
    for name, declaration in declarations.items():
        groups.setdefault(declaration["group"], set()).add(name)
    for group, names in groups.items():
        if extra & names and not names <= extra:
            contract_errors.append(f"partial extension group: {group}")
    nodes = info["gltf"].get("nodes") or []
    parents = {}
    for index, node in enumerate(nodes):
        for child in node.get("children") or []:
            parents.setdefault(child, []).append(index)
    for index in sorted(joint_indices):
        name = str(nodes[index].get("name", ""))
        if norm_bone_name(name) in BASE_JOINT_KEYS:
            continue
        if name in hair_chain:
            expected = hair_chain_parent(name, joints)
        else:
            declaration = declarations.get(name)
            if declaration is None:
                continue  # reported in the foreign-name check above
            expected = declaration["parent"]
        parent_indices = parents.get(index, [])
        actual = str(nodes[parent_indices[0]].get("name", "")) if len(parent_indices) == 1 else ""
        if expected is None:
            matches = False
        else:
            matches = (norm_bone_name(actual) == norm_bone_name(expected)
                       if norm_bone_name(expected) in BASE_JOINT_KEYS else actual == expected)
        if not matches or parent_indices[0] not in joint_indices:
            contract_errors.append(f"wrong parent for {name}: expected {expected or 'none'}, "
                                   f"got {actual or 'none/ambiguous'}")
    errors.extend(contract_errors)

    _check_embedded_textures(info, "humanoid model", errors, warnings)

    rig = "mixamo" if not contract_errors else "generic"
    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "joint_count": count, "rig": rig,
            "material_names": info["material_names"]}


def validate_static_glb(data: bytes, *, require_texture: bool = True) -> Dict[str, Any]:
    """Validates an UNRIGGED GLB (rig "none" — the AV3D-9 building models):
    readable container, at least one mesh, a real embedded texture. No
    skeleton requirement, and a present skin is not an error either — the
    client simply never animates these.

    Returns the same shape as validate_glb, with rig fixed to "none" — the
    ``material_names`` in it are what a prop's texture slots are detected from.
    """
    errors: List[str] = []
    warnings: List[str] = []
    try:
        info = parse_glb(data)
    except (ValueError, KeyError, struct.error, json.JSONDecodeError) as e:
        return {"ok": False, "errors": [f"GLB unreadable: {e}"],
                "warnings": [], "joint_count": 0, "rig": "none",
                "material_names": []}

    if not (info["gltf"].get("meshes") or []):
        errors.append("no mesh in the GLB — an empty scene is not a model")

    if require_texture:
        _check_embedded_textures(
            info, "3D model", errors, warnings, allow_material_color=True
        )

    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "joint_count": info["joint_count"], "rig": "none",
            "material_names": info["material_names"]}


def validate_fbx(data: bytes, texture: Optional[bytes], meta: Optional[dict] = None) -> Dict[str, Any]:
    """Validates a generic FBX: it must come WITH its basecolor texture."""
    errors: List[str] = []
    warnings: List[str] = []
    if not data.startswith(b"Kaydara FBX Binary"):
        warnings.append("no binary-FBX signature — ASCII FBX may not load "
                        "in every client")
    if texture is None:
        errors.append("FBX without a texture PNG — an FBX embeds no texture, "
                      "so the basecolor image of the SAME run must be uploaded "
                      "with it")
    else:
        size = _image_size(texture)
        if not size:
            errors.append("the texture is not a readable PNG/JPEG")
        elif max(size) < MIN_TEXTURE_DIM:
            errors.append(
                f"texture is {size[0]}x{size[1]} px — that is the known "
                "empty-texture artefact of a failed generation, not a result")
    metrics = (meta or {}).get("rig_metrics") or {}
    if "takes" in metrics and "clips" in (meta or {}):
        for take in (meta or {})["clips"]:
            if take not in metrics["takes"]:
                warnings.append(f"missing animation take: {take}")
    return {"ok": not errors, "errors": errors, "warnings": warnings,
            "joint_count": 0, "rig": "generic"}


def face_texture_geometry(data: bytes, *, original: bool = False,
                          rigged: bool = False) -> Dict[str, Any]:
    """Validate projection inputs and material preservation; count triangles."""
    errors = []
    triangles = 0
    primitive_count = 0
    try:
        parsed = parse_glb(data)
        gltf, binary = parsed['gltf'], parsed['bin']
        required = set(gltf.get('extensionsRequired') or [])
        unsupported = required - {'EXT_texture_webp'}
        if unsupported:
            raise ValueError('unsupported required extensions: ' + ', '.join(sorted(unsupported)))
        missing = required - set(gltf.get('extensionsUsed') or [])
        if missing:
            raise ValueError('required extensions missing from extensionsUsed: ' + ', '.join(sorted(missing)))
        forbidden = {'KHR_draco_mesh_compression', 'EXT_meshopt_compression',
                     'KHR_texture_basisu'}

        if forbidden.intersection(gltf.get('extensionsUsed') or []):
            raise ValueError('compressed geometry or textures are unsupported')

        def extensions(value):
            if isinstance(value, dict):
                if forbidden.intersection(value.get('extensions') or {}):
                    raise ValueError('compressed geometry or textures are unsupported')
                for child in value.values():
                    extensions(child)
            elif isinstance(value, list):
                for child in value:
                    extensions(child)
        extensions(gltf)
        if not rigged and (gltf.get('skins') or gltf.get('animations') or
                           any('skin' in n for n in gltf.get('nodes', []))):
            raise ValueError('skins and animations are unsupported')
        buffers = gltf.get('buffers') or []
        if len(buffers) != 1 or any('uri' in b for b in buffers):
            raise ValueError('buffers must be embedded')
        if int(buffers[0]['byteLength']) > len(binary):
            raise ValueError('embedded buffer is truncated')
        if any('uri' in i for i in gltf.get('images', [])):
            raise ValueError('images must use embedded bufferViews')
        meshes = gltf.get('meshes') or []
        primitives = [p for m in meshes for p in m.get('primitives', [])]
        primitive_count = len(primitives)
        if not primitives or (original and (len(meshes) != 1 or len(primitives) != 1)):
            raise ValueError('expected one mesh with one primitive' if original else 'no primitives')
        if rigged and (len(primitives) < 2 or len({p.get('material') for p in primitives}) < 2):
            raise ValueError('rigger lost the separate face/body materials')

        def at(items, index):
            if not isinstance(index, int) or isinstance(index, bool) or index < 0:
                raise ValueError('invalid GLB reference')
            return items[index]

        def view_bytes(index):
            view = at(gltf.get('bufferViews') or [], index)
            start, size = int(view.get('byteOffset', 0)), int(view['byteLength'])
            if view.get('buffer', 0) != 0 or start < 0 or size <= 0 or start + size > int(buffers[0]['byteLength']):
                raise ValueError('invalid embedded bufferView')
            return view, binary[start:start + size]

        for image in gltf.get('images') or []:
            _, raw = view_bytes(image.get('bufferView'))
            _validate_texture_image(image, raw)
        for texture in gltf.get('textures') or []:
            texture_image_index(gltf, texture)

        def accessor(index, kind, components):
            acc = at(gltf.get('accessors') or [], index)
            if acc.get('sparse') is not None or acc.get('type') != kind or acc.get('componentType') not in components:
                raise ValueError('unsupported index/UV accessor')
            view, raw = view_bytes(acc.get('bufferView'))
            count = int(acc['count'])
            width = {5121: 1, 5123: 2, 5125: 4, 5126: 4}[acc['componentType']] * (2 if kind == 'VEC2' else 1)
            offset, stride = int(acc.get('byteOffset', 0)), int(view.get('byteStride', width))
            if count <= 0 or offset < 0 or stride < width or offset + (count - 1) * stride + width > len(raw):
                raise ValueError('index/UV accessor is truncated')
            return acc, raw, offset, stride

        for primitive in primitives:
            if primitive.get('mode', 4) != 4 or primitive.get('targets'):
                raise ValueError('only static triangles are supported')
            if not rigged:
                acc, raw, offset, stride = accessor(primitive.get('indices'), 'SCALAR', (5121, 5123, 5125))
                uv, _, _, _ = accessor((primitive.get('attributes') or {}).get('TEXCOORD_0'), 'VEC2', (5121, 5123, 5126))
                if acc['count'] % 3:
                    raise ValueError('triangle indices must be a multiple of three')
                fmt = {5121: '<B', 5123: '<H', 5125: '<I'}[acc['componentType']]
                if any(struct.unpack_from(fmt, raw, offset + i * stride)[0] >= uv['count'] for i in range(acc['count'])):
                    raise ValueError('triangle index exceeds UV accessor')
                triangles += acc['count'] // 3
            material = at(gltf.get('materials') or [], primitive.get('material'))
            if material.get('alphaMode', 'OPAQUE') != 'OPAQUE':
                raise ValueError('basecolor must be opaque')
            ref = material['pbrMetallicRoughness']['baseColorTexture']['index']
            texture = at(gltf.get('textures') or [], ref)
            texture_image_index(gltf, texture)
    except (ValueError, OSError, KeyError, IndexError, TypeError, struct.error) as exc:
        errors.append(str(exc))
    return {'ok': not errors, 'errors': errors, 'triangles': triangles,
            'primitives': primitive_count}
