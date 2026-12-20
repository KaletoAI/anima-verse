"""Authenticated AI-Hub material-estimation alias over native async generations/jobs."""
import base64
import hashlib
import os
from urllib.parse import quote, urljoin

import requests

from app.core.log import get_logger
from app.imagegen.base import (
    GatewayInputMismatchError,
    GatewayOutputError,
    GatewayRejectedError,
    ImageBackend,
)
from app.imagegen.backends._gateway_job import (
    download_result,
    poll_job,
    stage_cancel,
    stage_kwargs,
    submit_job,
)

logger = get_logger('image_backends')

EXPECTED_MAP_COUNT = 5


class OpenAIMaterialBackend(ImageBackend):
    """Single PNG in, 5 PBR map images out (basecolor, normal, height, roughness, ao)."""
    DEFAULT_REF_SLOT_COUNT = 1
    MEDIA_TYPE = 'image'

    def __init__(self, name, api_url, cost, env_prefix, *,
                 normal_convention=None, material_resolution=None):
        super().__init__(name, api_url, cost, 'openai_material', env_prefix)
        self.category = 'img2material'
        self.model = os.environ.get(f'{env_prefix}MODEL', '').strip()
        self.api_key = os.environ.get(f'{env_prefix}API_KEY', '').strip()
        raw_conv = (normal_convention if normal_convention is not None
                    else os.environ.get(f'{env_prefix}NORMAL_CONVENTION', ''))
        conv = str(raw_conv or 'directx').strip().lower()
        self.normal_convention = conv if conv in ('directx', 'opengl') else 'directx'
        raw_res = (material_resolution if material_resolution is not None
                   else os.environ.get(f'{env_prefix}MATERIAL_RESOLUTION', ''))
        try:
            res = int(raw_res or 1024)
        except (TypeError, ValueError):
            res = 1024
        self.material_resolution = 2048 if res >= 2048 else 1024
        self.timeout = int(os.environ.get(f'{env_prefix}TIMEOUT', '') or 120)
        self.max_wait = int(os.environ.get(f'{env_prefix}MAX_WAIT', '') or 900)
        self.max_queue_wait = int(os.environ.get(f'{env_prefix}MAX_QUEUE_WAIT', '') or self.max_wait * 4)
        self.poll_interval = float(os.environ.get(f'{env_prefix}POLL_INTERVAL', '') or 5)
        self._schema = (False, '', frozenset())

    def _headers(self):
        return {'Authorization': f'Bearer {self.api_key}'} if self.api_key else {}

    def check_availability(self):
        if not self.api_key:
            logger.info('%s: no API key — not probed, unavailable', self.name)
            self._schema = (False, '', frozenset())
            self._mark_unavailable()
            return False
        try:
            response = requests.get(
                f'{self.api_url}/v1/generations/{quote(self.model, safe="")}/schema',
                headers=self._headers(),
                timeout=10,
            )
            response.raise_for_status()
            schema = response.json()
            images = schema.get('images') or []
            slots = (list(images) if isinstance(images, dict)
                     else [v.get('name', '') if isinstance(v, dict) else v for v in images])
            if len(slots) != 1 or not isinstance(slots[0], str) or not slots[0]:
                raise ValueError('Material alias must declare one required image slot')
            declaration = images.get(slots[0], {}) if isinstance(images, dict) else images[0]
            if isinstance(declaration, dict) and declaration.get('required') is False:
                raise ValueError('Material image slot must be required')
            params = schema.get('params') or []
            names = (frozenset(params) if isinstance(params, dict)
                     else frozenset(v.get('name', '') if isinstance(v, dict) else v for v in params))
            schema_state = (True, slots[0], names)
        except Exception:
            self._schema = (False, '', frozenset())
            self._mark_unavailable()
            return False
        self._schema = schema_state
        self._mark_available()
        return True

    def _generate(self, prompt, negative_prompt, params):
        verified, image_slot, param_names = self._schema
        if not verified:
            raise GatewayRejectedError('Material alias schema is unavailable')
        raw = params['image_bytes']
        digest = hashlib.sha256(raw).hexdigest()
        values = {
            'input_resolution': self.material_resolution,
            'input_seamless': bool(params.get('input_seamless', params.get('seamless', True))),
        }
        seed = params.get('input_seed', params.get('seed'))
        if seed is not None:
            values['input_seed'] = int(seed)
        payload = {
            'model': self.model,
            'mode': 'async',
            'images': {image_slot: 'data:image/png;base64,' + base64.b64encode(raw).decode('ascii')},
            'params': {k: v for k, v in values.items() if k in param_names},
        }
        job = submit_job(self, f'{self.api_url}/v1/generations', payload, 'Material',
                         **stage_kwargs(params, {'digest': digest}))
        if not job:
            return []
        return self._collect(job, digest, should_cancel=stage_cancel(params))

    def _collect(self, job, digest, *, since=None, should_cancel=None):
        """Poll + download half — shared by a fresh run and ``attach``."""
        return poll_job(
            self, job,
            max_wait=self.max_wait,
            max_queue_wait=self.max_queue_wait,
            poll_interval=self.poll_interval,
            on_done=lambda status, seconds: self._download_material(status, job, digest),
            should_cancel=should_cancel,
            attach_since=since,
        )

    def attach(self, job_id, params, *, since, should_cancel=None):
        """Collect a material job submitted before a restart."""
        return self._collect(job_id, str((params or {}).get('digest') or ''),
                             since=since, should_cancel=should_cancel)

    def _download_material(self, status, job, digest):
        hashes = [str(entry.get('sha256') or '').lower()
                  for key in ('input_images', 'inputs', 'input_files')
                  for entry in (status.get(key) or []) if isinstance(entry, dict)]
        if digest and any(hashes) and digest not in hashes:
            raise GatewayInputMismatchError('Material input identity mismatch')
        results = status.get('results') or []
        if not isinstance(results, list) or len(results) != EXPECTED_MAP_COUNT:
            count = len(results) if isinstance(results, list) else 0
            raise GatewayOutputError(
                f'Material alias must deliver {EXPECTED_MAP_COUNT} images, got {count}')
        if any(not isinstance(r, dict) for r in results):
            raise GatewayOutputError('Material results must be objects')
        if any(r.get('n') is not None for r in results):
            try:
                indices = [int(r['n']) for r in results]
            except (KeyError, TypeError, ValueError) as exc:
                raise GatewayOutputError('Material result indices must cover 0..4') from exc
            if set(indices) != set(range(EXPECTED_MAP_COUNT)):
                raise GatewayOutputError('Material result indices must cover 0..4')
            ordered = [r for _, r in sorted(zip(indices, results), key=lambda pair: pair[0])]
        else:
            ordered = list(results)
        blobs = []
        for idx, item in enumerate(ordered):
            mime = item.get('mime')
            if mime is not None and not str(mime).lower().startswith('image/'):
                raise GatewayOutputError(f'Material result {idx} must be an image, got {mime!r}')
            url = item.get('url') or f'/v1/jobs/{job}/result/{idx}'
            response = download_result(self, urljoin(self.api_url + '/', url))
            response.raise_for_status()
            if not response.content:
                raise GatewayOutputError(f'Material result {idx} is empty')
            if (item.get('sha256')
                    and hashlib.sha256(response.content).hexdigest() != str(item['sha256']).lower()):
                raise GatewayOutputError(f'Material result {idx} checksum mismatch')
            blobs.append(response.content)
        return blobs
