"""Smaller textures inside a GLB: the embedded pictures are encoded again, everything else keeps its bytes.

Pure functions, CPU only (Pillow), no Blender round trip: vertices, indices, rig, animations, names and extras are taken
over byte for byte, and the result is compared with its source before anybody gets it (``_checked``).

* :func:`as_jpeg` — the PNG pictures of opaque materials become JPEG at their full size. glTF ignores the alpha of a base
  colour there, so it goes. A picture whose alpha is drawn, a normal map and a picture whose use is unknown stay.
* :func:`for_distance` — what a figure needs that is only seen from afar: colour and relief at most 1024, the
  roughness/metal and occlusion maps at most 512 pixels on the long side.
"""
import copy
import io
from typing import Any, Callable, Collection, Dict, Iterator, Optional, Set, Tuple

from PIL import Image

from app.core.glb_mesh import _parse, pack_glb
from app.core.model_validate import texture_image_index

COLOUR, DATA, NORMAL, OTHER = "colour", "data", "normal", "other"
#: The long side of a far figure's pictures, per use.
FAR_SIZE = {COLOUR: 1024, NORMAL: 1024, DATA: 512}
#: A PNG below this is flat graphics: JPEG would only add noise to it.
MIN_BYTES = 64 * 1024
#: A copy that saves less than this share of the file is not worth a second file.
MIN_SAVING = 0.05
#: The quality of a normal map (``refine.NORMAL_MAP_QUALITY``: its colours are directions).
NORMAL_QUALITY = 95

_READABLE = ("image/png", "image/jpeg", "image/webp")


def _uses(material: Dict[str, Any]) -> Iterator[Tuple[str, Dict[str, Any]]]:
    """Every texture reference of a material with what it is for; one inside an extension is OTHER."""
    pbr = material.get("pbrMetallicRoughness") or {}
    for info, use in ((pbr.get("baseColorTexture"), COLOUR), (material.get("emissiveTexture"), COLOUR),
                      (pbr.get("metallicRoughnessTexture"), DATA), (material.get("occlusionTexture"), DATA),
                      (material.get("normalTexture"), NORMAL)):
        if isinstance(info, dict):
            yield use, info

    def within(value: Any) -> Iterator[Tuple[str, Dict[str, Any]]]:
        if isinstance(value, dict):
            if isinstance(value.get("index"), int):
                yield OTHER, value
            for part in value.values():
                yield from within(part)
        elif isinstance(value, list):
            for part in value:
                yield from within(part)
    yield from within(material.get("extensions"))
    yield from within(pbr.get("extensions"))


class _Picture:
    """One embedded picture (a bufferView) and everything the materials use it for."""

    def __init__(self) -> None:
        self.uses: Set[str] = set()
        self.images: Set[int] = set()
        self.alpha = False      # its alpha channel is drawn


def _pictures(gltf: Dict[str, Any], glass: Collection[str]) -> Dict[int, _Picture]:
    """``{bufferView: picture}`` of every embedded picture a material uses."""
    from app.core.props import detect_slots
    out: Dict[int, _Picture] = {}
    images, textures = gltf.get("images") or [], gltf.get("textures") or []
    for material in gltf.get("materials") or []:
        name = str(material.get("name") or "").strip().lower()
        # The glass look of a slot makes its material transparent, whatever the file says.
        drawn = (material.get("alphaMode") or "OPAQUE") != "OPAQUE" or name in glass or bool(detect_slots([name]))
        for use, info in _uses(material):
            index = texture_image_index(gltf, textures[info["index"]])
            if not isinstance(images[index].get("bufferView"), int):
                continue
            one = out.setdefault(images[index]["bufferView"], _Picture())
            one.uses.add(use)
            one.images.add(index)
            one.alpha = one.alpha or drawn and use == COLOUR
    for index, image in enumerate(images):      # a second image entry over the same bytes
        if image.get("bufferView") in out:
            out[image["bufferView"]].images.add(index)
    return out


def _read(data: bytes, *, load: bool) -> Image.Image:
    """The embedded picture, with ``load=False`` only its header. ValueError for one Pillow cannot read."""
    try:
        image = Image.open(io.BytesIO(data))
        if load:
            image.load()
        return image
    except (OSError, SyntaxError, Image.DecompressionBombError) as e:
        raise ValueError(f"an embedded picture cannot be read: {e}") from e


def _open(data: bytes) -> Image.Image:
    """The decoded picture as RGB or RGBA. ValueError for one that 8 bits per channel do not hold."""
    image = _read(data, load=True)
    if image.mode not in ("RGB", "RGBA", "L", "LA", "P"):
        raise ValueError(f"an embedded picture has the mode {image.mode}")
    has_alpha = image.mode in ("RGBA", "LA") or "transparency" in image.info
    return image.convert("RGBA" if has_alpha else "RGB")


def _jpeg(image: Image.Image, uses: Set[str], quality: int) -> bytes:
    """Data and normal maps without chroma subsampling: their channels are independent values, not a colour."""
    out = io.BytesIO()
    exact = NORMAL in uses
    # convert drops the alpha and keeps the colours under it.
    image.convert("RGB").save(out, "JPEG", quality=max(quality, NORMAL_QUALITY) if exact else quality,
                              subsampling=0 if exact or DATA in uses else 2)
    return out.getvalue()


def _smaller(image: Image.Image, limit: int) -> Image.Image:
    factor = limit / max(image.size)
    size = tuple(max(1, round(side * factor)) for side in image.size)
    if image.mode != "RGBA":
        return image.resize(size, Image.Resampling.LANCZOS)
    # Apart: resized together Pillow blackens the colour under alpha 0, and the mipmaps pull that into the edge.
    colours = image.convert("RGB").resize(size, Image.Resampling.LANCZOS)
    colours.putalpha(image.getchannel("A").resize(size, Image.Resampling.LANCZOS))
    return colours


def _rebuilt(parsed: Dict[str, Any], new: Dict[int, Tuple[bytes, str]], pictures: Dict[int, _Picture]) -> bytes:
    """The GLB with these bufferViews exchanged; every other view keeps its bytes and its place in the row."""
    gltf, binary = copy.deepcopy(parsed["gltf"]), parsed["bin"]
    views = gltf["bufferViews"]
    out = bytearray()
    for index in sorted(range(len(views)), key=lambda i: int(views[i].get("byteOffset", 0))):
        view = views[index]
        start = int(view.get("byteOffset", 0))
        data = new[index][0] if index in new else binary[start:start + int(view["byteLength"])]
        out += b"\0" * (-len(out) % 4)
        view["byteOffset"], view["byteLength"] = len(out), len(data)
        out += data
    out += b"\0" * (-len(out) % 4)
    gltf["buffers"][0]["byteLength"] = len(out)
    for index, (_, mime) in new.items():
        for image in pictures[index].images:
            gltf["images"][image]["mimeType"] = mime
    return pack_glb(gltf, bytes(out))


def _checked(parsed: Dict[str, Any], result: bytes, new: Dict[int, Tuple[bytes, str]], sizes: Dict[int, Tuple[int, int]]) -> bytes:
    """``result`` when it is the source but for the new pictures, and those can be read; else ValueError."""
    after = _parse(result, "Result")

    def bare(gltf: Dict[str, Any]) -> Dict[str, Any]:
        out = {key: value for key, value in gltf.items() if key != "buffers"}
        out["images"] = [{k: v for k, v in image.items() if k != "mimeType"} for image in gltf["images"]]
        out["bufferViews"] = [{k: v for k, v in view.items() if k not in ("byteOffset", "byteLength")} for view in gltf["bufferViews"]]
        return out

    def part(of: Dict[str, Any], index: int) -> memoryview:
        view = of["gltf"]["bufferViews"][index]
        start = int(view.get("byteOffset", 0))
        return memoryview(of["bin"])[start:start + int(view["byteLength"])]

    if bare(parsed["gltf"]) != bare(after["gltf"]):
        raise ValueError("the copy describes another model")
    for index in range(len(parsed["gltf"]["bufferViews"])):
        if index not in new and part(parsed, index) != part(after, index):
            raise ValueError("the copy changed more than its pictures")
    for index, size in sizes.items():
        if _open(bytes(part(after, index))).size != size:
            raise ValueError("a picture of the copy has the wrong size")
    return result


def _reworked(glb: bytes, glass: Collection[str], rework: Callable[[_Picture, bytes, str], Optional[Tuple[bytes, str, Tuple[int, int]]]]
              ) -> Optional[bytes]:
    """The GLB with what ``rework(picture, bytes, mime)`` makes of its pictures; None when it is not worth it.
    ValueError for a file this cannot read or that keeps its data elsewhere."""
    try:
        parsed = _parse(glb, "Source")
        gltf = parsed["gltf"]
        if not gltf.get("images") or not gltf.get("bufferViews"):
            return None
        if len(gltf.get("buffers") or []) != 1 or any(view.get("buffer", 0) != 0 for view in gltf["bufferViews"]):
            raise ValueError("the model has more than one buffer")
        pictures = _pictures(gltf, glass)
        new: Dict[int, Tuple[bytes, str]] = {}
        sizes: Dict[int, Tuple[int, int]] = {}
        for index, one in pictures.items():
            view = gltf["bufferViews"][index]
            start, mimes = int(view.get("byteOffset", 0)), {gltf["images"][i].get("mimeType") for i in one.images}
            if OTHER in one.uses or len(mimes) != 1:
                continue
            data = bytes(parsed["bin"][start:start + int(view["byteLength"])])
            made = rework(one, data, mimes.pop())
            if made is not None and len(made[0]) < len(data):
                new[index], sizes[index] = made[:2], made[2]
        if not new:
            return None
        result = _rebuilt(parsed, new, pictures)
        return _checked(parsed, result, new, sizes) if len(result) <= len(glb) * (1 - MIN_SAVING) else None
    except (KeyError, IndexError, TypeError, AttributeError) as e:
        raise ValueError(f"not a model this can read: {type(e).__name__}: {e}") from e


def as_jpeg(glb: bytes, *, quality: int, glass: Collection[str] = ()) -> Optional[bytes]:
    """The model with the PNG pictures of its opaque materials as JPEG of the same size; None = nothing to gain.
    ``glass``: further material names (lower case) that may be shown as glass, their alpha stays."""
    def rework(one: _Picture, data: bytes, mime: str):
        if mime != "image/png" or NORMAL in one.uses or one.alpha or len(data) < MIN_BYTES:
            return None
        image = _open(data)
        return _jpeg(image, one.uses, quality), "image/jpeg", image.size
    return _reworked(glb, glass, rework)


def for_distance(glb: bytes, *, quality: int) -> Optional[bytes]:
    """The model with pictures of the sizes in FAR_SIZE; None when there is nothing to gain."""
    def rework(one: _Picture, data: bytes, mime: str):
        limit = max(FAR_SIZE[use] for use in one.uses)
        if mime not in _READABLE or max(_read(data, load=False).size) <= limit:
            return None
        image = _smaller(_open(data), limit)
        if mime == "image/webp" or one.alpha and image.mode == "RGBA":
            # A WebP stays one: its texture names it by an extension. Only a PNG or a WebP has an alpha.
            out = io.BytesIO()
            if mime == "image/webp":
                image.save(out, "WEBP", quality=90)
            else:
                image.save(out, "PNG")
            return out.getvalue(), mime, image.size
        return _jpeg(image, one.uses, quality), "image/jpeg", image.size
    return _reworked(glb, (), rework)
