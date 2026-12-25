"""Signature-keyed door and window assets and a single non-blocking Blender worker.

Retention and build timestamps use SYSTEM time, never the game clock.
"""
import hashlib
import json
import os
from pathlib import Path
import queue
import re
import tempfile
import threading

from app.blender import outcome as oc
from app.blender import retry_budget, runner
from app.core import paths, surface_textures, write_gate
from app.core.window_geometry import build_window
from app.core.window_styles import load_window_styles, validate_window_style
from app.core.door_geometry import build_door
from app.core.door_styles import load_door_styles, validate_door_style
from app.core.hull_util import tone, tone_to_linear
from app.core.log import get_logger
from app.core.media_cleanup import contained, remove_owned_dir
from app.core.timeutils import utc_now

logger = get_logger(__name__)
_run_blender = runner.run


def _failed_run(result, default):
    """The ``RunFailed`` of a failed Blender run, carrying its outcome (``app.blender.outcome``)."""
    return oc.RunFailed(result.get('error') or default, result.get('outcome') or oc.CRASHED,
                        result.get('log_tail') or '')


_lock = threading.RLock()
_queue = queue.Queue()
_pending = set()
_failed = set()


def _budget_key(key):
    """The ``retry_budget`` key of a build: a scene compose asks for its doors on every poll, so a build left due
    (timeout, interrupted, no Blender) comes back only on the budget's growing delays and is held after three."""
    return f"door:{key[0]}:{key[1]}"


def _held(key):
    """Whether ``ensure`` must not queue ``key``: failed for good, or left due and not yet allowed again."""
    return key in _failed or not retry_budget.may_try(_budget_key(key))


_worker = None
_generation = 0


def safe_signature(sig):
    """Accept only the cache's exact sixteen lowercase hex digits."""
    return sig if isinstance(sig, str) and re.fullmatch(r'[0-9a-f]{16}', sig) else ''


def _root():
    return paths.get_storage_dir() / 'door_models'


def _directory(root, sig):
    target = root / sig
    if not safe_signature(sig) or not contained(root, target) or target.is_symlink():
        raise ValueError('unsafe door cache path')
    return target


def _dimensions(width, height, thickness):
    return [round(float(value) + 0.0, 2) for value in (width, height, thickness)]


def door_signature(style, width, height, thickness, piece, outside, color):
    """Hash normalized style, centimetre dimensions and resolved file identities."""
    style = validate_door_style(style)
    identities = {}
    for role in ('leaf_material', 'frame_material'):
        kind = style[role]
        source = None if kind.startswith('#') else surface_textures.base_texture_file(kind)
        if source and source.is_file():
            stat = source.stat()
            identities[role] = [str(source.resolve()), stat.st_mtime_ns, stat.st_size,
                                surface_textures.texture_size_m(source)]
        else:
            identities[role] = None
    payload = [style, _dimensions(width, height, thickness), piece, outside,
               tone(color, '') or None, identities]
    return hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(',', ':')).encode()).hexdigest()[:16]


def model_path(sig):
    """Return an existing contained model, or None for unsafe/missing paths."""
    if not safe_signature(sig):
        return None
    root = _root()
    try:
        target = _directory(root, sig) / 'model.glb'
        return target if contained(root, target) and target.is_file() else None
    except (ValueError, OSError):
        return None


def stored_models():
    """The GLB of every door and window in the cache."""
    root = _root()
    names = sorted(entry.name for entry in root.iterdir()) if root.is_dir() else []
    return [path for path in map(model_path, names) if path is not None]


def being_built(sig):
    with _lock:
        return (_root(), sig) in _pending


def model_version(sig, tier='full'):
    """Door/window tiers all resolve to the same generated source."""
    from app.core.glb_delivery import source_version
    return source_version(model_path(sig))


def _cached(root, sig):
    try:
        directory = _directory(root, sig)
        meta = directory / 'meta.json'
        model = directory / 'model.glb'
        if not all(contained(root, p) and p.is_file() for p in (meta, model)):
            return None
        data = json.loads(meta.read_text(encoding='utf-8'))
        keys = ('sig', 'style_id', 'size_m', 'kind') if data.get('kind') == 'window' else ('sig', 'leaf_bbox', 'size_m')
        result = {key: data[key] for key in keys}
        if result['sig'] != sig:
            return None
        now = utc_now().timestamp()
        if now - meta.stat().st_mtime >= 86400:
            os.utime(meta, (now, now))
        return {**result, 'url': f'/assets/doors/{sig}/model'}
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _materials(style, color, directory):
    """Resolve physical texture scale, deterministic tint and linear colours."""
    from PIL import Image
    materials, inputs, sizes = [], {}, {}
    for name, role in (('door_leaf', 'leaf_material'), ('door_frame', 'frame_material')):
        value = style[role]
        source = None if value.startswith('#') else surface_textures.base_texture_file(value)
        texture = None
        base = tone_to_linear((color if name == 'door_leaf' and color else value)
                              if value.startswith('#') else '#ffffff')
        if source and source.is_file():
            sizes[name] = surface_textures.texture_size_m(source)
            tints = [style['leaf_tint'] or '#ffffff'] if name == 'door_leaf' else ['#ffffff']
            if name == 'door_leaf' and color:
                tints.append(color)
            factors = [1., 1., 1.]
            for tint in tints:
                for index, start in enumerate((1,3,5)):
                    factors[index] *= int(tint[start:start+2],16)/255
            with Image.open(source) as image:
                channels = image.convert('RGB').split()
                tinted = Image.merge('RGB', tuple(channel.point([
                    max(0,min(255,round(value*factor))) for value in range(256)])
                    for channel, factor in zip(channels,factors)))
                # A leaf is about 1 x 2 m: 512 px keeps the planks sharp and the GLB small.
                tinted.thumbnail((512, 512), Image.LANCZOS)
                target = directory / f'{name}.png'
                tinted.save(target, format='PNG')
            texture = f'texture_{name}'
            inputs[texture] = target
            base = [1.,1.,1.]
        materials.append(dict(name=name, texture=texture, color=base, alpha=1., roughness=.8))
    materials.extend([
        dict(name='glass',texture=None,color=tone_to_linear('#a9c4cf'),alpha=.35,roughness=.06),
        dict(name='hardware',texture=None,color=tone_to_linear(style['hardware_color']),alpha=1.,roughness=.3)])
    return materials, inputs, sizes


def _meshes(parts):
    merged = {}
    for part in parts:
        node, material = part['node'], part['material']
        primary = material == f'door_{node}' or (node, material) in (
            ('frame', 'window_frame'), ('glass', 'glass'))
        name = node if primary else f'{node}_{material}'
        mesh = merged.setdefault((node,material),dict(name=name,node=node,material=material,
                                                    vertices=[],faces=[],uvs=[],colors=[]))
        offset = len(mesh['vertices'])
        mesh['vertices'].extend([[x,-z,y] for x,y,z in part['vertices']])
        mesh['faces'].extend([[i+offset for i in face] for face in part['faces']])
        mesh['uvs'].extend(part['uvs']); mesh['colors'].extend(part['colors'])
    return [merged[key] for key in sorted(merged)]


def build_door_model(style_id, width, height, thickness, *, piece='single', outside=1,
                     color=None, mode='model', _style=None, _root_dir=None):
    """Synchronously build an asset; callers composing scenes use ensure instead."""
    style = validate_door_style(_style) if _style is not None else load_door_styles()[style_id]
    width,height,thickness = _dimensions(width,height,thickness)
    color = tone(color, '') or None
    sig = door_signature(style,width,height,thickness,piece,outside,color)
    root = Path(_root_dir) if _root_dir is not None else _root()
    target = _directory(root,sig)
    with tempfile.TemporaryDirectory(prefix='av-door-') as tmp:
        work = Path(tmp)
        materials, inputs, sizes = _materials(style,color,work)
        geometry = build_door(style,width,height,thickness,piece=piece,outside=outside,uv_sizes=sizes)
        job = dict(materials=materials,meshes=_meshes(geometry['parts']),mode=mode)
        job_path = work / 'job.json'
        job_path.write_text(json.dumps(job,sort_keys=True),encoding='utf-8')
        result = _run_blender('door_build',inputs={'job':job_path,**inputs},out_dir=work,timeout_s=120)
        if not result.get('ok'):
            raise _failed_run(result, 'door build failed')
        model = work / 'model.glb'
        if not model.is_file() or (mode == 'thumbnail' and not (work/'thumbnail.png').is_file()):
            raise RuntimeError('door build missing output')
        meta = dict(sig=sig,style_id=style_id,size_m=[round(v,4) for v in geometry['size_m']],
                    leaf_bbox={k:[round(v,4) for v in box] for k,box in geometry['leaf_bbox'].items()},
                    piece=piece,outside=outside,built_at=utc_now().isoformat())
        _publish(root, target, work, meta)
    return {**meta,'url':f'/assets/doors/{sig}/model'}


def generation():
    with _lock:
        return _generation


def bump_generation():
    """For who puts door files into place from outside (core.variant_refresh)."""
    global _generation
    with _lock:
        _generation += 1


def _work():
    global _generation
    while True:
        key, builder, style, dims, options = _queue.get()
        try:
            builder(style['id'],*dims,_style=style,_root_dir=key[0],**options)
            retry_budget.note(_budget_key(key), oc.OK)
        except Exception as e:
            ended = oc.of_exception(e) or oc.CRASHED
            retry_budget.note(_budget_key(key), ended)
            if oc.is_retryable(ended):
                # A timeout, an interrupted run or no Blender is no defect of the asset: left due on the budget.
                logger.warning('Model build for %s left due (%s): %s', key[1], ended, e)
                continue
            with _lock:
                _failed.add(key)
            logger.exception('Model build failed for %s; suppressed until restart',key[1])
        finally:
            with _lock:
                _pending.discard(key)
                _generation += 1
            _queue.task_done()


def ensure_door_model(style_id,width,height,thickness,*,piece='single',outside=1,color=None):
    """Return cached metadata or queue a build; never wait for Blender.

    Accept a style id or a validated style dict from a composition catalog,
    so composing many doors reads the shipped styles only once.
    """
    global _worker
    style = style_id if isinstance(style_id, dict) else load_door_styles().get(style_id)
    if style is None:
        return None
    dims = _dimensions(width,height,thickness)
    sig = door_signature(style,*dims,piece,outside,color)
    root = _root()
    with _lock:
        cached = _cached(root,sig)
        if cached:
            return cached
        key = (root,sig)
        if key not in _pending and not _held(key):
            _pending.add(key)
            _queue.put((key,build_door_model,style,dims,dict(piece=piece,outside=outside,color=color)))
            if _worker is None:
                _worker = threading.Thread(target=_work,name='door-models',daemon=True)
                _worker.start()
    return None


_thumbnail_lock = threading.Lock()


def style_thumbnail(style_id):
    """Cache one 256px Workbench preview at the prescribed 0.9 x 2.1 x 0.12 size."""
    style = load_door_styles()[style_id]
    sig = door_signature(style,.9,2.1,.12,'single',1,None)
    with _thumbnail_lock:
        target = _directory(_root(),sig)/'thumbnail.png'
        if not contained(_root(),target):
            raise ValueError('unsafe thumbnail')
        if not target.is_file():
            build_door_model(style_id,.9,2.1,.12,mode='thumbnail',_style=style)
        _cached(_root(),sig)
        return target


@write_gate.writing()
def sweep_cache():
    """Remove assets unused for seven SYSTEM days, refusing symlink escapes."""
    root = _root()
    cutoff = utc_now().timestamp()-7*86400
    removed = 0
    if not root.is_dir():
        return 0
    with _lock:
        for directory in root.iterdir():
            if not safe_signature(directory.name) or (root,directory.name) in _pending:
                continue
            meta = directory/'meta.json'
            try:
                if contained(root,meta) and meta.stat().st_mtime < cutoff:
                    removed += int(remove_owned_dir(root,directory.name))
            except OSError:
                continue
    return removed


@write_gate.writing()
def _publish(root, target, work, meta):
    """Publish model bytes first and metadata last using atomic replacements."""
    target.mkdir(parents=True,exist_ok=True)
    for name in ('model.glb','thumbnail.png'):
        source = work/name
        if source.is_file():
            if not contained(root,target/name) or (target/name).is_symlink():
                raise ValueError('unsafe door output')
            # Atomic publication, including when /tmp and storage use different devices.
            staging = target / f'.{name}.tmp'
            if staging.is_symlink():
                raise ValueError('unsafe door staging path')
            staging.write_bytes(source.read_bytes()); staging.replace(target/name)
    staged_meta = target / '.meta.json.tmp'
    if staged_meta.is_symlink() or (target/'meta.json').is_symlink():
        raise ValueError('unsafe door metadata')
    staged_meta.write_text(json.dumps(meta,sort_keys=True),encoding='utf-8')
    staged_meta.replace(target/'meta.json')


def window_signature(style, width, height, thickness, outside, bars, color, glass):
    """Separate window cache identities, including texture file identity."""
    style = validate_window_style(style)
    value = style['frame_material']
    source = None if value.startswith('#') else surface_textures.base_texture_file(value)
    identity = None
    if source and source.is_file():
        stat = source.stat()
        identity = [str(source.resolve()), stat.st_mtime_ns, stat.st_size,
                    surface_textures.texture_size_m(source)]
    payload = ['window', style, _dimensions(width,height,thickness), outside, bars,
               tone(color, '') or None, tone(glass, '') or None, identity]
    return hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(',', ':')).encode()).hexdigest()[:16]


def _window_materials(style, color, glass, directory):
    # Reuse the door texture tinting and physical UV scale for the frame.
    frame = color or style['frame_material']
    proxy = dict(leaf_material='#ffffff', frame_material=frame,
                 leaf_tint=None, hardware_color='#ffffff')
    materials, inputs, sizes = _materials(proxy, None, directory)
    material = {**materials[1], 'name':'window_frame'}
    tint = tone_to_linear(frame if frame.startswith('#') else '#ffffff')
    return [material,
            dict(name='glass',texture=None,color=tone_to_linear(glass or style['glass_tint']),
                 alpha=.35,roughness=.06),
            dict(name='trim',texture=None,color=tint,alpha=1.,roughness=.8)], {
                key: value for key,value in inputs.items() if key == 'texture_door_frame'
            }, {'window_frame': sizes['door_frame']} if 'door_frame' in sizes else {}


def build_window_model(style_id, width, height, thickness, *, outside=1, bars=True,
                       color=None, glass=None, mode='model', _style=None, _root_dir=None):
    """Build a window using the same Blender boundary and atomic door cache."""
    style = validate_window_style(_style) if _style is not None else load_window_styles()[style_id]
    width,height,thickness = _dimensions(width,height,thickness)
    color, glass = tone(color, '') or None, tone(glass, '') or None
    sig = window_signature(style,width,height,thickness,outside,bars,color,glass)
    root = Path(_root_dir) if _root_dir is not None else _root()
    target = _directory(root,sig)
    with tempfile.TemporaryDirectory(prefix='av-window-') as tmp:
        work = Path(tmp)
        materials, inputs, sizes = _window_materials(style,color,glass,work)
        geometry = build_window(style,width,height,thickness,outside=outside,bars=bars,uv_sizes=sizes)
        job = dict(materials=materials,meshes=_meshes(geometry['parts']),mode=mode)
        job_path = work/'job.json'
        job_path.write_text(json.dumps(job,sort_keys=True),encoding='utf-8')
        result = _run_blender('door_build',inputs={'job':job_path,**inputs},out_dir=work,timeout_s=120)
        if not result.get('ok'):
            raise _failed_run(result, 'window build failed')
        if not (work/'model.glb').is_file() or (mode == 'thumbnail' and not (work/'thumbnail.png').is_file()):
            raise RuntimeError('window build missing output')
        meta = dict(sig=sig,style_id=style_id,size_m=[round(v,4) for v in geometry['size_m']],
                    kind='window',built_at=utc_now().isoformat())
        _publish(root,target,work,meta)
    return {**meta,'url':f'/assets/doors/{sig}/model'}


def ensure_window_model(style_or_id, width, height, thickness, *, outside=1, bars=True,
                        color=None, glass=None):
    """Return cached metadata or enqueue once on the shared nonblocking worker."""
    global _worker
    style = style_or_id if isinstance(style_or_id,dict) else load_window_styles().get(style_or_id)
    if style is None:
        return None
    style = validate_window_style(style)
    dims = _dimensions(width,height,thickness)
    sig = window_signature(style,*dims,outside,bars,color,glass)
    root = _root()
    with _lock:
        cached = _cached(root,sig)
        if cached:
            return cached
        key = (root,sig)
        if key not in _pending and not _held(key):
            _pending.add(key)
            _queue.put((key,build_window_model,style,dims,
                        dict(outside=outside,bars=bars,color=color,glass=glass)))
            if _worker is None:
                _worker = threading.Thread(target=_work,name='door-models',daemon=True)
                _worker.start()
    return None


def window_style_thumbnail(style_id):
    """Cache the prescribed 1.2 x 1.4 x .07 window preview."""
    style = load_window_styles()[style_id]
    sig = window_signature(style,1.2,1.4,.07,1,True,None,None)
    with _thumbnail_lock:
        target = _directory(_root(),sig)/'thumbnail.png'
        if not contained(_root(),target):
            raise ValueError('unsafe thumbnail')
        if not target.is_file():
            build_window_model(style_id,1.2,1.4,.07,mode='thumbnail',_style=style)
        _cached(_root(),sig)
        return target
