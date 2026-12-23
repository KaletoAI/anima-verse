"""Eligibility, reference-photo preparation and face texture baking."""
import hashlib
import io
import json
import re
from pathlib import Path

from PIL import Image

MAX_BYTES = 64 * 1024 * 1024


def safe_signature(signature: str) -> str:
    """Accept a single cache key, never a glob or path."""
    if not isinstance(signature, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{1,128}', signature):
        raise ValueError('Invalid model signature')
    return signature


def read_meta(path: Path) -> dict:
    try:
        value = json.loads(path.with_suffix('.json').read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def photo_path(character: str, signature: str, meta: dict, reference: str = "front") -> Path:
    from app.models.character import get_character_dir
    root = get_character_dir(character) / 'model_refs'
    safe_signature(signature)
    if reference not in ('face', 'front'):
        raise ValueError('Invalid face reference choice')
    if reference == 'face':
        name = 'face_view.png'
    else:
        name = meta.get('source_image') or f'tpose_{signature}.png'
    if not isinstance(name, str) or Path(name).name != name or '\\' in name:
        raise ValueError('Invalid source image name')
    path = root / name
    if not path.resolve().is_relative_to(root.resolve()):
        raise ValueError('Invalid source image path')
    return path


def flatten_photo(raw: bytes, photo: dict | None = None, *, max_size: int | None = None) -> bytes:
    """Decode the original photo and flatten alpha onto white as RGB PNG."""
    if len(raw) > MAX_BYTES:
        raise ValueError('Reference photo exceeds the 64 MB upload limit')
    image = Image.open(io.BytesIO(raw))
    from app.core.face_photo_adjust import check_size
    check_size(image.size)
    image.load()
    rgba = image.convert('RGBA')
    if max_size is not None:
        rgba.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)
    if photo is not None:
        from app.core.face_photo_adjust import adjust
        rgba = Image.fromarray(adjust(rgba, balance=photo['balance'], brightness=photo['brightness']))
    white = Image.new('RGBA', rgba.size, 'white')
    white.alpha_composite(rgba)
    out = io.BytesIO()
    white.convert('RGB').save(out, 'PNG')
    result = out.getvalue()
    if len(result) > MAX_BYTES:
        raise ValueError('Reference photo exceeds the 64 MB upload limit')
    return result


def use_upscale(reference: str, upscale: bool | None) -> bool:
    """Close-ups need no enlargement unless explicitly requested."""
    return reference != 'face' if upscale is None else bool(upscale)


#: The face texture source a character uses (A163): ``model3d_opts.face_source``, ``face`` (the bald face view made
#: from the profile picture) unless the Base body settings chose ``front`` (the T-pose front view).
FACE_SOURCES = ('face', 'front')
#: ``face_problem`` codes a render of the face view fixes — a run renders it first (``ensure_face_view``).
FACE_VIEW_DUE_CODES = ('no_face_photo', 'face_stale', 'face_unverified')


def stored_source(character: str) -> str:
    """The character's face texture source setting (``face`` by default)."""
    from app.core.model3d import get_model3d_options
    value = get_model3d_options(character).get('face_source')
    return value if value in FACE_SOURCES else 'face'


def face_view_due(character: str) -> str:
    """Why the next run renders the face view first: a ``FACE_VIEW_DUE_CODES`` code, else '' (current, the
    setting is ``front``, or no profile picture — that stays a visible problem of the run)."""
    if stored_source(character) != 'face':
        return ''
    # Hashes only (no decode): the run's own ``reference_info`` certifies and freezes the bytes afterwards.
    from app.core.model_refs import current_profile_image
    profile = current_profile_image(character)
    try:
        expected = hashlib.sha256(profile.read_bytes()).hexdigest() if profile else ''
    except OSError:
        expected = ''
    if not expected:
        return ''
    path = photo_path(character, 'x', {}, 'face')
    try:
        raw = path.read_bytes()
    except OSError:
        return 'no_face_photo'
    meta = read_meta(path)
    if not meta.get('image_sha256'):
        return 'face_unverified'
    if hashlib.sha256(raw).hexdigest() != meta['image_sha256']:
        return ''  # being re-rendered: the render in flight publishes a current one
    return '' if meta.get('reference_sha256') == expected else 'face_stale'


def blocking_problems(eligibility: dict) -> list:
    """``check``'s problems without the ones a run fixes itself (A163): with the face view as the source, a
    missing / stale / unverified face view (``FACE_VIEW_DUE_CODES``) is rendered first by the run
    (``ensure_face_view``), so it never refuses a start."""
    return [p for p in eligibility.get('problems') or []
            if not (eligibility.get('reference') == 'face' and p.get('code') in FACE_VIEW_DUE_CODES)]


def ensure_face_view(character: str) -> dict | None:
    """Render the face view as a step of the calling run when the setting is ``face`` and the view is missing,
    stale or unverified (``model_refs.generate_face_view`` — an image job on its routed occasion). Returns None
    when nothing blocks the face reference, else the problem that does (the run reports it; never a silent
    fallback to the front view)."""
    if stored_source(character) != 'face':
        return None
    due = face_view_due(character)
    if due:
        from app.core.model_refs import generate_face_view
        try:
            path = generate_face_view(character, force=due == 'face_unverified')
        except Exception as exc:  # noqa: BLE001 — reported as the run's face problem
            return {'code': 'face_view_failed', 'message': f'The face view could not be rendered: {exc}',
                    'fix': 'Check the face view route, or switch the face texture source to Front'}
        if path is None:
            return {'code': 'face_view_failed', 'message': 'The face view could not be rendered.',
                    'fix': 'Check the face view route, or switch the face texture source to Front'}
    # What remains (no profile picture, a render in flight) the run's own reference check reports.
    return None


def reference_info(character: str, signature: str, meta: dict, reference: str = '', *,
                   _snapshot: dict | None = None) -> dict:
    """Check the self-verified close-up of the current profile, independent of outfit. ``reference`` ''
    = the character's stored setting (``stored_source``) — never a silent fallback to the front view."""
    if reference not in ('', 'face', 'front'):
        raise ValueError('Invalid face reference choice')
    reference = reference or stored_source(character)
    from app.core.model_refs import current_profile_image
    profile = current_profile_image(character)
    try:
        expected = hashlib.sha256(profile.read_bytes()).hexdigest() if profile else ""
    except OSError:
        expected = ""
    if not expected:
        problem = {'code': 'no_profile_image', 'message': 'No profile picture.',
                   'fix': 'Set a profile picture, then render the face view'}
        selected = reference or 'front'
        return {'reference': selected, 'face_available': False, 'face_problem': problem,
                'problems': [problem] if selected == 'face' else []}
    problem = None
    # The render lock covers minutes of GPU work. Certify the published pair
    # by content instead, then freeze only the bytes that passed this check.
    for attempt in range(3):
        path = photo_path(character, signature, meta, 'face')
        try:
            face_meta = read_meta(path)
            raw = path.read_bytes()
            published_hash = face_meta.get('image_sha256')
            if not published_hash:
                problem = {'code': 'face_unverified', 'message': 'The face view has no image hash.',
                           'fix': 'Regenerate the face view'}
                break
            if hashlib.sha256(raw).hexdigest() != published_hash:
                problem = {'code': 'face_rendering', 'message': 'The face view is being re-rendered.',
                           'fix': 'Wait for the render to finish or regenerate the face view'}
                continue
            image = flatten_photo(raw)
        except (OSError, ValueError, Image.DecompressionBombError):
            problem = {'code': 'no_face_photo', 'message': 'No face view.',
                       'fix': 'Render the face view from the profile picture'}
        else:
            if not expected or face_meta.get('reference_sha256') != expected:
                problem = {'code': 'face_stale', 'message': 'The profile picture changed after the face view was rendered.',
                           'fix': 'Regenerate the face view'}
            else:
                problem = None
                if _snapshot is not None:
                    _snapshot['image'] = image
                    _snapshot['rgba'] = raw
        break
    selected = reference
    return {'reference': selected, 'face_available': problem is None,
            'face_problem': problem, 'problems': [problem] if selected == 'face' and problem else []}


def check(character: str, signature: str, reference: str = '', *,
          _snapshot: dict | None = None) -> dict:
    """Report permanent asset properties without probing any backend."""
    from app.core import model3d
    from app.models.character import get_character_dir
    from app.core.mesh_source import validate_face_source
    safe_signature(signature)
    root = getattr(model3d._staging, 'directories', {}).get(character)
    root = root if root is not None else get_character_dir(character) / 'model3d'
    problems, warnings = [], []

    def problem(code, message, fix):
        problems.append({'code': code, 'message': message, 'fix': fix})
    if not any((root / f'{signature}{ext}').is_file() for ext in model3d.MODEL_EXTS):
        problem('no_model', 'No model for this outfit.', 'Generate a model for this outfit first.')
    if model3d.required_rig(character) != 'mixamo':
        problem('not_humanoid', 'This character is not humanoid.', 'Face retexture only works on humanoid (mixamo) character models.')
    source = root / 'unrigged' / f'{signature}.glb'
    choice = reference_info(character, signature, read_meta(source), reference, _snapshot=_snapshot)
    problems.extend(choice['problems'])
    if not source.is_file():
        problem('no_source', 'No retained unrigged mesh source.', "This model predates the mesh/rig split and has no retained unrigged mesh. Regenerate this outfit's model.")
    else:
        if source.stat().st_size > MAX_BYTES:
            problem('too_large', 'The mesh exceeds the 64 MB upload limit.', 'The mesh is too large for the gateway upload. Regenerate with fewer faces.')
        else:
            verdict = validate_face_source(source.read_bytes(), original=True)
            if not verdict['ok']:
                problem('bad_source', 'The retained mesh does not meet the input contract.', "Regenerate this outfit's model.")
                problems[-1]['detail'] = '; '.join(verdict['errors'])
        meta = read_meta(source)
        if choice['reference'] == 'front':
            try:
                raw = photo_path(character, signature, meta).read_bytes()
                image = flatten_photo(raw)
                if _snapshot is not None:
                    _snapshot['image'] = image
                    _snapshot['rgba'] = raw
            except (OSError, ValueError, Image.DecompressionBombError):
                problem('no_photo', 'No usable reference photo.', 'No T-pose render for this outfit. Render it, then regenerate the model so photo and mesh match.')
            else:
                expected = meta.get('source_image_sha256')
                if expected and expected != hashlib.sha256(raw).hexdigest():
                    problem('photo_changed', 'The reference photo has changed.', 'The T-pose was re-rendered after this mesh was made, so photo and mesh no longer match. Regenerate the model.')
                elif not expected:
                    warnings.append({'code': 'photo_unverified', 'message': 'Older model — the photo cannot be verified against the mesh.'})
    if read_meta(root / f'{signature}.glb').get('face_retexture', {}).get('status') == 'applied':
        warnings.append({'code': 'applied', 'message': 'Already corrected — a new run starts again from the original mesh.'})
    return {'ok': not problems, 'problems': problems, 'warnings': warnings,
            **{k: choice[k] for k in ('reference', 'face_available', 'face_problem')}}


def _primary_backend(character: str, backend_glob: str = '', *, probe: bool = False):
    """Resolve the face-retexture backend for ``character``.

    Read paths leave ``probe=False`` and read the maintained availability
    status; only a real run passes ``probe=True``."""
    from app.imagegen.service import get_image_service
    from app.imagegen.routing import NoRouteError, resolve_image_route, resolve_spec
    service = get_image_service()
    if backend_glob:
        _, backend = resolve_spec('face_retexture', backend_glob, character=character, pool=service.pool)
        if backend is None:
            raise NoRouteError('face_retexture', [])
        return backend
    return resolve_image_route('face_retexture', character=character, probe=probe, pool=service.pool).backend


def photo_controls_supported(character: str, backend_glob: str = '', *, probe: bool = False) -> bool:
    """Whether the selected face route can apply all photo controls on the hub.

    Read paths leave ``probe=False`` and read the maintained availability
    status; only a real run passes ``probe=True``."""
    from app.imagegen.routing import NoRouteError
    try:
        backend = _primary_backend(character, backend_glob, probe=probe)
    except NoRouteError:
        return False
    supports = getattr(backend, 'photo_controls_supported', None)
    return bool(callable(supports) and supports())


def skin_recolor_supported(character: str, backend_glob: str = '', *, probe: bool = False) -> bool:
    """Whether the selected face route supports hub skin recoloring.

    Read paths leave ``probe=False`` and read the maintained availability
    status; only a real run passes ``probe=True``."""
    from app.imagegen.routing import NoRouteError
    try:
        backend = _primary_backend(character, backend_glob, probe=probe)
    except NoRouteError:
        return False
    supports = getattr(backend, 'skin_recolor_supported', None)
    return bool(callable(supports) and supports())


def runnable(character: str, backend_glob: str = '', *, probe: bool = False) -> dict:
    """Keep temporary routing/availability separate from asset eligibility.

    Read paths leave ``probe=False`` and read the maintained availability
    status; only a real run passes ``probe=True``."""
    from app.imagegen.service import get_image_service
    from app.imagegen.routing import NoRouteError, chain_candidates
    service = get_image_service()
    problems = []
    try:
        _primary_backend(character, backend_glob, probe=probe)
    except NoRouteError:
        problems.append({'code': 'no_backend', 'message': 'No face retexture backend is available.',
                         'fix': 'Configure a face_retexture backend in /admin/settings → Media Generation.'})
    if not chain_candidates('rig_humanoid', pool=service.pool):
        problems.append({'code': 'no_rigger', 'message': 'No humanoid rig route is configured.',
                         'fix': 'Configure rig_humanoid in /admin/settings → Media Generation → Routing.'})
    return {'ok': not problems, 'problems': problems}


def snapshot_info(root: Path, signature: str) -> dict:
    """Verify a complete, contained rollback manifest before advertising revert."""
    from app.core.model3d import _signature_files, MODEL_EXTS
    safe_signature(signature)
    snapshot = root / 'rollback' / signature
    try:
        if snapshot.is_symlink() or not snapshot.resolve().is_relative_to(root.resolve()):
            raise ValueError('Invalid rollback path')
        manifest = json.loads((snapshot / 'manifest.json').read_text(encoding='utf-8'))
        entries = manifest['files']
        if not isinstance(entries, list) or not entries or not manifest.get('created_at'):
            raise ValueError('Incomplete rollback manifest')
        expected = set()
        allowed = _signature_files(snapshot, signature)
        for entry in entries:
            relative = Path(entry['path'])
            if relative.is_absolute() or '..' in relative.parts or relative not in allowed or relative in expected:
                raise ValueError('Invalid rollback file path')
            path = snapshot / relative
            if path.is_symlink() or not path.resolve().is_relative_to(snapshot.resolve()):
                raise ValueError('Invalid rollback file path')
            raw = path.read_bytes()
            if len(raw) != entry['size'] or hashlib.sha256(raw).hexdigest() != entry['sha256']:
                raise ValueError('Rollback file checksum mismatch')
            expected.add(relative)
        actual = {p.relative_to(snapshot) for p in snapshot.rglob('*') if p.is_file() and p != snapshot / 'manifest.json'}
        if expected != actual or not any(Path(f'{signature}{ext}') in expected for ext in MODEL_EXTS) or Path(f'{signature}.json') not in expected:
            raise ValueError('Incomplete rollback manifest')
        return {'ok': True, 'created_at': manifest['created_at'], 'files': entries}
    except (OSError, ValueError, KeyError, TypeError):
        return {'ok': False, 'error': 'Rollback snapshot is missing or damaged; revert refused.'}


def prepare_snapshot(stage: Path, signature: str) -> None:
    """Copy the before-state outside the staged signature publication set."""
    import shutil
    from app.core.model3d import _signature_files
    from app.core.timeutils import utc_now_iso
    snapshot = stage / '.face-snapshot'
    snapshot.mkdir()
    entries = []
    for relative, source in _signature_files(stage, signature).items():
        target = snapshot / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(source, target)
        raw = target.read_bytes()
        entries.append({'path': relative.as_posix(), 'size': len(raw), 'sha256': hashlib.sha256(raw).hexdigest()})
    (snapshot / 'manifest.json').write_text(json.dumps({'created_at': utc_now_iso(), 'files': entries}, indent=2), encoding='utf-8')


def validated_params(params=None) -> dict:
    """Validate the four public controls also for non-UI callers."""
    import math
    defaults = {'strength': 1, 'feather': 0.18, 'render_resolution': 768, 'yaw': 0}
    bounds = {'strength': (0, 1), 'feather': (0, 0.5), 'render_resolution': (256, 2048), 'yaw': (-180, 180)}
    if params is not None and (not isinstance(params, dict) or set(params) - set(defaults)):
        raise ValueError('Unsupported face retexture parameters')
    result = {**defaults, **(params or {})}
    for key, value in result.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or not bounds[key][0] <= value <= bounds[key][1]:
            raise ValueError(f'Invalid face retexture parameter: {key}')
    if int(result['render_resolution']) != result['render_resolution']:
        raise ValueError('render_resolution must be an integer')
    result['render_resolution'] = int(result['render_resolution'])
    return result


def _primitive_basecolor(parsed: dict, primitive: dict):
    """Resolve the used material's embedded image, rather than image zero."""
    from app.core.model_validate import texture_image_index
    gltf = parsed['gltf']
    material = gltf['materials'][primitive['material']]
    texture = gltf['textures'][material['pbrMetallicRoughness']['baseColorTexture']['index']]
    image = gltf['images'][texture_image_index(gltf, texture)]
    view = gltf['bufferViews'][image['bufferView']]
    start = int(view.get('byteOffset', 0))
    if view.get('buffer', 0) != 0 or start < 0 or start + view['byteLength'] > len(parsed['bin']):
        raise ValueError('Basecolor bufferView is invalid')
    return image, parsed['bin'][start:start + view['byteLength']]


def _body_primitives(parsed: dict) -> list:
    """Exclude procedural part nodes, material-marked patch primitives and the hidden body under the clothing
    (``glb_mesh.BODY_UNDER``, a mesh no node uses)."""
    from app.core.glb_mesh import is_body_under
    gltf = parsed['gltf']
    excluded = {node['mesh'] for node in gltf.get('nodes', [])
                if 'mesh' in node and 'attached_part' in (node.get('extras') or {})}
    materials = gltf.get('materials', [])
    return [primitive for i, mesh in enumerate(gltf.get('meshes', []))
            if i not in excluded and not is_body_under(mesh) for primitive in mesh.get('primitives', [])
            if 'material' not in primitive
            or 'attached_part' not in (materials[primitive['material']].get('extras') or {})]


def bake_face_texture(source_glb: bytes, hub_glb: bytes, *, dilate_px: int = 4,
                      replacement_masks: list | None = None) -> tuple[bytes, dict]:
    """Bake the projected face into the original mesh's basecolor and layout."""
    import struct
    import numpy as np
    from PIL import ImageDraw, ImageFilter
    from app.core.glb_mesh import accessor_array
    from app.core.model_validate import parse_glb, texture_image_index
    from app.core.mesh_source import validate_face_source, validate_source

    if not isinstance(dilate_px, int) or isinstance(dilate_px, bool) or dilate_px < 0:
        raise ValueError('Face dilation must be a nonnegative integer')
    for raw, original in ((source_glb, True), (hub_glb, False)):
        verdict = validate_face_source(raw, original=original)
        if not verdict['ok']:
            raise ValueError('Invalid face bake mesh: ' + '; '.join(verdict['errors']))
    source, hub = parse_glb(source_glb), parse_glb(hub_glb)
    primitive = _body_primitives(source)[0]
    primitives = _body_primitives(hub)
    try:
        positions = accessor_array(source, primitive['attributes']['POSITION'])
        uvs = accessor_array(source, primitive['attributes']['TEXCOORD_0'])
        triangles = accessor_array(source, primitive['indices']).reshape(-1, 3)
        hub_triangles = []
        for face in primitives:
            for name, expected in (('POSITION', positions), ('TEXCOORD_0', uvs)):
                actual = accessor_array(hub, face['attributes'][name])
                if not np.array_equal(expected, actual):
                    raise ValueError(f'Face retexture changed {name} geometry')
            indices = accessor_array(hub, face['indices']).reshape(-1, 3)
            if np.any(indices >= len(positions)):
                raise ValueError('Face triangle index exceeds POSITION accessor')
            hub_triangles.append(indices)
        def triangle_set(values):
            # Lexicographically choose a cyclic rotation; preserve winding and multiplicity.
            values = values.astype(np.int64)
            rotations = np.stack([values, np.roll(values, -1, axis=1),
                                  np.roll(values, -2, axis=1)], axis=1)
            order = np.lexsort((rotations[..., 2], rotations[..., 1], rotations[..., 0]), axis=1)
            canonical = rotations[np.arange(len(values)), order[:, 0]]
            return canonical[np.lexsort((canonical[:, 2], canonical[:, 1], canonical[:, 0]))]
        if not np.array_equal(triangle_set(triangles), triangle_set(np.concatenate(hub_triangles))):
            raise ValueError('Face retexture changed the triangle set')
        def check_coordinates(parsed, p):
            info = parsed['gltf']['materials'][p['material']]['pbrMetallicRoughness']['baseColorTexture']
            if info.get('texCoord', 0) != 0:
                raise ValueError('Face bake requires baseColorTexture texCoord = 0')
            if 'KHR_texture_transform' in info.get('extensions', {}):
                raise ValueError('Face bake does not support baseColorTexture KHR_texture_transform')
        check_coordinates(source, primitive)
        _, base_raw = _primitive_basecolor(source, primitive)
        counts = [len(t) for t in hub_triangles]
        largest = max(counts)
        if counts.count(largest) != 1 or len(primitives) < 2:
            raise ValueError('Face bake requires exactly one body primitive with the most triangles')
        body_index = counts.index(largest)
        body = primitives[body_index]
        check_coordinates(hub, body)
        body_raw = _primitive_basecolor(hub, body)[1]
        faces = [(p, indices, _primitive_basecolor(hub, p)[1])
                 for i, (p, indices) in enumerate(zip(primitives, hub_triangles))
                 if i != body_index]
        if any(raw == body_raw for _, _, raw in faces):
            raise ValueError('The hub result contains no face texture distinct from the body')
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError(f'Invalid face bake geometry or basecolor reference: {exc}') from exc
    if not faces:
        raise ValueError('The hub result contains no face texture')
    for face, indices, _ in faces:
        check_coordinates(hub, face)
        face_uvs = uvs[indices]
        if (not np.all(np.isfinite(face_uvs)) or np.any(face_uvs < -1e-6)
                or np.any(face_uvs > 1 + 1e-6)):
            raise ValueError('Face triangle UVs are outside [0, 1]')
    base = Image.open(io.BytesIO(base_raw)).convert('RGBA')
    width, height = base.size
    body_recolored = body_raw != base_raw
    composite = np.asarray(base).copy()
    body_texels_recolored = 0
    if body_recolored:
        body_atlas = Image.open(io.BytesIO(body_raw)).convert('RGBA')
        if body_atlas.size != base.size:
            body_atlas = body_atlas.resize(base.size, Image.Resampling.LANCZOS)
        body_pixels = np.asarray(body_atlas)
        body_texels_recolored = int(np.count_nonzero(np.any(body_pixels != composite, axis=2)))
        composite = body_pixels.copy()
    replaced = np.zeros((height, width), dtype=bool)
    def coverage(indices):
        mask = Image.new('L', base.size, 0)
        draw = ImageDraw.Draw(mask)
        for triangle in indices:
            draw.polygon([(float(uvs[i, 0]) * width, float(uvs[i, 1]) * height)
                          for i in triangle], fill=255)
        return mask
    all_face_covered = np.zeros((height, width), dtype=bool)
    for _, indices, _ in faces:
        all_face_covered |= np.asarray(coverage(indices)) > 0
    body_covered = np.zeros((height, width), dtype=bool)
    for p, indices in zip(primitives, hub_triangles):
        if not any(p is face for face, _, _ in faces):
            # Body coverage protects body texels from the dilation ring; a
            # wrapped (REPEAT) UV outside [0, 1] would rasterize off the atlas
            # and leave the texels it really samples unprotected.
            body_uvs = uvs[indices]
            if (not np.all(np.isfinite(body_uvs)) or np.any(body_uvs < -1e-6)
                    or np.any(body_uvs > 1 + 1e-6)):
                raise ValueError('Body triangle UVs are outside [0, 1]')
            body_covered |= np.asarray(coverage(indices)) > 0
    for face, indices, raw in faces:
        atlas = Image.open(io.BytesIO(raw)).convert('RGBA')
        if atlas.size != base.size:
            atlas = atlas.resize(base.size, Image.Resampling.LANCZOS)
        mask = coverage(indices)
        face_covered = np.asarray(mask) > 0
        if dilate_px:
            mask = mask.filter(ImageFilter.MaxFilter(2 * dilate_px + 1))
        allowed = face_covered | ((np.asarray(mask) > 0) & (~body_covered | all_face_covered))
        pixels = np.asarray(atlas)
        selected = allowed & (pixels[..., 3] > 0)
        composite[selected, :3] = pixels[selected, :3]
        replaced |= selected
    if not replaced.any():
        raise ValueError('The hub result contains no usable face texture')
    out = io.BytesIO()
    Image.fromarray(composite).save(out, 'PNG')
    png = out.getvalue()
    gltf = source['gltf']
    texture_info = gltf['materials'][primitive['material']]['pbrMetallicRoughness']['baseColorTexture']
    texture_index = texture_info['index']
    original_texture = gltf['textures'][texture_index]
    image_index = texture_image_index(gltf, original_texture)
    image = gltf['images'][image_index]
    image_view = image['bufferView']

    def other_reference(value):
        # Ignore only the exact basecolor slot being replaced. Extension texture
        # slots use the same index convention; unknown references are conservative.
        if value is texture_info:
            return False
        if isinstance(value, dict):
            if value.get('index') == texture_index:
                return True
            return any(other_reference(v) for v in value.values())
        if isinstance(value, list):
            return any(other_reference(v) for v in value)
        return False

    def extension_image_reference(value):
        if isinstance(value, dict):
            return any((k in ('source', 'image', 'imageIndex') and v == image_index)
                       or extension_image_reference(v) for k, v in value.items())
        if isinstance(value, list):
            return any(extension_image_reference(v) for v in value)
        return False

    # PNG bytes would contradict the WebP texture extension; the MR map still
    # needs the declared extension and its original WebP image.
    shared = ('EXT_texture_webp' in original_texture.get('extensions', {})
              or other_reference(gltf['materials'])
              # A PNG fallback of another WebP texture is a user of the image too.
              or any(i != texture_index and image_index in (t.get('source'), texture_image_index(gltf, t))
                     for i, t in enumerate(gltf['textures']))
              or any(i != image_index and img.get('bufferView') == image_view
                     for i, img in enumerate(gltf['images'])))
    safe_extensions = {
        'KHR_materials_unlit', 'KHR_materials_clearcoat', 'KHR_materials_transmission',
        'KHR_materials_volume', 'KHR_materials_ior', 'KHR_materials_specular',
        'KHR_materials_sheen', 'KHR_materials_emissive_strength',
        'KHR_materials_iridescence', 'KHR_materials_anisotropy',
        'KHR_materials_pbrSpecularGlossiness', 'KHR_materials_dispersion',
        # Names only an image index; the repack rewrites bufferView offsets in
        # place and never renumbers images (an opaque-alpha export keeps its
        # WebP MR map beside a plain PNG basecolor).
        'EXT_texture_webp',
    }
    extensions = []

    def collect_extensions(value):
        if isinstance(value, dict):
            for name, extension in value.get('extensions', {}).items():
                extensions.append((name, extension))
            for v in value.values():
                collect_extensions(v)
        elif isinstance(value, list):
            for v in value:
                collect_extensions(v)
    collect_extensions(gltf)
    shared |= any(other_reference(ext) or extension_image_reference(ext)
                  for _, ext in extensions)
    if shared:
        binary = bytearray(source['bin'])
        binary.extend(b'\0' * (-len(binary) % 4))
        gltf['bufferViews'].append({'buffer': 0, 'byteOffset': len(binary), 'byteLength': len(png)})
        binary.extend(png)
        gltf['images'].append({'bufferView': len(gltf['bufferViews']) - 1, 'mimeType': 'image/png'})
        texture = {'source': len(gltf['images']) - 1}
        if 'sampler' in original_texture:
            texture['sampler'] = original_texture['sampler']
        gltf['textures'].append(texture)
        texture_info['index'] = len(gltf['textures']) - 1
    else:
        def buffer_reference(value):
            if isinstance(value, dict):
                return any(k in ('buffer', 'bufferView', 'bufferViews', 'byteOffset', 'byteLength')
                           or buffer_reference(v) for k, v in value.items())
            if isinstance(value, list):
                return any(buffer_reference(v) for v in value)
            return False
        for name in set(gltf.get('extensionsUsed', [])) | set(gltf.get('extensionsRequired', [])):
            if name not in safe_extensions:
                raise ValueError(f'Cannot repack face bake BIN with unsupported extension: {name}')
        for name, extension in extensions:
            if name not in safe_extensions or buffer_reference(extension):
                raise ValueError(f'Cannot repack face bake BIN with buffer references or unsupported extension: {name}')
        binary = bytearray()
        for i, view in enumerate(gltf['bufferViews']):
            if view.get('buffer', 0) != 0:
                raise ValueError('Cannot repack face bake bufferView outside BIN buffer')
            offset, length = int(view.get('byteOffset', 0)), int(view['byteLength'])
            if offset < 0 or length < 0 or offset + length > len(source['bin']):
                raise ValueError('Cannot repack invalid face bake bufferView')
            raw = png if i == image_view else source['bin'][offset:offset + length]
            binary.extend(b'\0' * (-len(binary) % 4))
            view['byteOffset'] = len(binary)
            view['byteLength'] = len(raw)
            binary.extend(raw)
        image.pop('uri', None)
        image['mimeType'] = 'image/png'
    binary.extend(b'\0' * (-len(binary) % 4))
    gltf['buffers'][0]['byteLength'] = len(binary)
    document = json.dumps(gltf, separators=(',', ':')).encode()
    document += b' ' * (-len(document) % 4)
    baked = (struct.pack('<III', 0x46546c67, 2, 28 + len(document) + len(binary))
             + struct.pack('<I4s', len(document), b'JSON') + document
             + struct.pack('<I4s', len(binary), b'BIN\0') + bytes(binary))
    verdict = validate_source(baked)
    if not verdict['ok']:
        raise ValueError('Invalid baked source: ' + '; '.join(verdict['errors']))
    if len(baked) > MAX_BYTES:
        raise ValueError('Baked mesh exceeds the 64 MB rig upload limit')
    if replacement_masks is not None:
        replacement_masks.append(replaced)
    import base64
    import zlib
    # The FACE-only mask is retained for later re-rigs (diffing against the
    # old atlas would include every recoloured body texel) — so it is kept
    # for every bake.
    recolor_meta = {'face_mask': base64.b64encode(zlib.compress(np.packbits(replaced).tobytes())).decode('ascii')}
    if body_recolored:
        recolor_meta.update(body_recolored=True, body_texels_recolored=body_texels_recolored)
    dark = int(np.count_nonzero(_near_black(composite[..., :3])[all_face_covered]))
    covered_texels = int(all_face_covered.sum())
    return baked, {**recolor_meta, 'face_primitives': len(faces), 'face_triangles': sum(len(t) for _, t, _ in faces),
                   'texels_replaced': int(replaced.sum()), 'dilate_px': dilate_px,
                   'face_coverage_texels': covered_texels,
                   'dark_share': round(dark / covered_texels, 6) if covered_texels else 0.0}


# --- The "black eye" gate -----------------------------------------------------
#
# A face projection that leaves texels of the mesh's own eye cavity (black in
# a UniForge albedo) shows as a black eye. Measured on the baked atlas inside
# the face triangles' coverage (no dilation ring): the share of near-black
# texels (Rec. 709 luma < DARK_LUMA = 15 % of 255), minus the same share in the
# reference photo (its subject: not near-white after the flatten onto white,
# eroded by 3 px to drop the cut-out edge). The photo term keeps a darker skin
# tone or dark brows from failing the gate.
#
# Calibrated on Kira's two base runs (2026-11-09, same face view, same params
# strength 1 / feather 0.18 / res 768 / yaw 0, read-only):
#   good  base5c5f3624  1524 face triangles, 22 201 coverage texels, dark 1.12 %
#   bad   base233fdd2a  1454 face triangles, 23 405 coverage texels, dark 2.87 %
#                       (one eye socket left black)
#   face_view.png       subject dark share 0.36 % (photo_dark_share of the
#                       flattened photo)
# -> excess 0.76 vs 2.51 percentage points; DARK_EXCESS_MAX 1.5 pp sits
# between them (about the geometric mean, 1.38). The coverage here was
# rebuilt from the stored face mask (triangles whose UV centroid lies in
# it), the hub's face primitive itself is not retained. The texel mask of the stored
# face_mask instead (dilation ring included) gave 4.85 % vs 6.39 % — too
# close, the ring catches black atlas padding — so the gate uses the
# coverage.
DARK_LUMA = 0.15 * 255
DARK_EXCESS_MAX = 0.015
# The retry turns the projection camera by this many degrees (once).
DARK_RETRY_YAW = 3.0


def _near_black(rgb):
    """Bool array: Rec. 709 luma of an (…, 3) uint8 array below ``DARK_LUMA``."""
    import numpy as np
    rgb = np.asarray(rgb, dtype=np.float32)
    return (0.2126 * rgb[..., 0] + 0.7152 * rgb[..., 1] + 0.0722 * rgb[..., 2]) < DARK_LUMA


def photo_dark_share(image: bytes) -> float:
    """Near-black share (``_near_black``) of the reference photo's subject:
    the pixels not near-white (any channel < 245 after the flatten onto
    white), eroded by 3 px. 0 for an empty subject."""
    import numpy as np
    from PIL import ImageFilter
    with Image.open(io.BytesIO(image)) as decoded:
        rgb = decoded.convert('RGB')
    px = np.asarray(rgb)
    subject = Image.fromarray(((px < 245).any(axis=2) * 255).astype('uint8'))
    subject = np.asarray(subject.filter(ImageFilter.MinFilter(7))) > 0
    if not subject.any():
        return 0.0
    return float(_near_black(px)[subject].mean())


def dark_face_gate(baked: dict, photo: bytes) -> dict:
    """``{ok, dark_share, photo_dark_share, excess, limit}`` of one bake
    (``bake_face_texture``'s meta) against its reference photo: fails when
    the face coverage is ``DARK_EXCESS_MAX`` darker than the photo. A bake
    without the measurement (older record) passes."""
    share = baked.get('dark_share')
    if share is None:
        return {'ok': True, 'skipped': 'not measured'}
    try:
        reference = photo_dark_share(photo)
    except (OSError, ValueError, Image.DecompressionBombError):
        reference = 0.0
    excess = float(share) - reference
    return {'ok': excess <= DARK_EXCESS_MAX, 'dark_share': round(float(share), 6),
            'photo_dark_share': round(reference, 6), 'excess': round(excess, 6), 'limit': DARK_EXCESS_MAX}


def face_mask_array(bake_meta: dict, width: int, height: int):
    """The stored face mask (``face_mask`` of a bake) as an (height, width)
    bool array, or None when there is none or it does not have that size."""
    import base64
    import zlib
    import numpy as np
    raw = (bake_meta or {}).get('face_mask')
    if not raw:
        return None
    try:
        size = (width * height + 7) // 8
        packed = zlib.decompressobj().decompress(base64.b64decode(raw, validate=True), size + 1)
    except (ValueError, zlib.error):
        return None
    if len(packed) != size:
        return None
    return np.unpackbits(np.frombuffer(packed, dtype=np.uint8))[:width * height].reshape(height, width).astype(bool)


def face_texture_preserved(baked_glb: bytes, rigged_glb: bytes, *,
                           replacement_mask=None, original_glb: bytes | None = None, bake_meta: dict | None = None) -> bool:
    """Compare RGB only inside the face mask using bounded integer row tiles.

    Later re-rigs reconstruct the effective changed texels from retained textures;
    unchanged replacement texels cannot lose a correction and need no comparison.
    """
    import numpy as np
    import zlib
    from app.core.model_validate import parse_glb, texture_image_index
    try:
        def decode(parsed, primitive):
            return Image.open(io.BytesIO(_primitive_basecolor(parsed, primitive)[1])).convert('RGB')
        baked, rigged = parse_glb(baked_glb), parse_glb(rigged_glb)
        primitive = _body_primitives(baked)[0]
        base = decode(baked, primitive)
        base_pixels = np.asarray(base)
        if replacement_mask is None and (bake_meta or {}).get('body_recolored'):
            import base64
            packed = zlib.decompressobj().decompress(
                base64.b64decode(bake_meta['face_mask'], validate=True), (base.width * base.height + 7) // 8 + 1)
            if len(packed) != (base.width * base.height + 7) // 8:
                return False
            replacement_mask = np.unpackbits(np.frombuffer(packed, dtype=np.uint8))[:base.width * base.height].reshape(base.height, base.width).astype(bool)
        if replacement_mask is None and original_glb is not None:
            original = parse_glb(original_glb)
            original_image = decode(original, _body_primitives(original)[0])
            if original_image.size != base.size:
                return False
            original_pixels = np.asarray(original_image)
            replacement_mask = np.zeros(base_pixels.shape[:2], dtype=bool)
            for row in range(0, base.height, 256):
                replacement_mask[row:row+256] = np.any(
                    base_pixels[row:row+256] != original_pixels[row:row+256], axis=2)
            del original_pixels, original_image
        if replacement_mask is not None and replacement_mask.shape != base_pixels.shape[:2]:
            return False
        primitives = _body_primitives(rigged)
        if not primitives:
            return False
        decoded = {}
        for primitive in primitives:
            material = rigged['gltf']['materials'][primitive['material']]
            texture = rigged['gltf']['textures'][material['pbrMetallicRoughness']['baseColorTexture']['index']]
            image_index = texture_image_index(rigged['gltf'], texture)
            if image_index in decoded:
                continue
            decoded[image_index] = True
            image = decode(rigged, primitive)
            if image.size != base.size:
                image = image.resize(base.size, Image.Resampling.LANCZOS)
            pixels = np.asarray(image)
            total, count = 0, 0
            for row in range(0, base.height, 256):
                diff = np.abs(base_pixels[row:row+256].astype(np.int16)
                              - pixels[row:row+256].astype(np.int16))
                if replacement_mask is not None:
                    diff = diff[replacement_mask[row:row+256]]
                total += int(diff.sum(dtype=np.int64))
                count += diff.size
            if count and total > 2 * count:
                return False
        return True
    except (ValueError, OSError, KeyError, IndexError, TypeError, zlib.error):
        return False
