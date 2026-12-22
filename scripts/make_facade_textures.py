"""Write the procedural facade textures of the high-rise style (Paket 5).

Usage: ./.venv/bin/python scripts/make_facade_textures.py

Three seamless kinds with their PBR maps go into shared/surface_textures/:
grimy_concrete (3 m tile, 1.5 m panels), facade_tiles (2 m tile, 10 cm tiles)
and corrugated_steel (2 m tile, 8 ribs, near white so a colour can tint it).
Deterministic: a second run writes the same pixels. Normals are OpenGL (Y+),
ORM = occlusion, roughness, metalness (docs/surface-materials.md).
"""
import json
from pathlib import Path

import numpy as np
from PIL import Image

N = 1024
ROOT = Path(__file__).resolve().parents[1] / "shared" / "surface_textures"
STAMP = 1798000000
Y, X = np.mgrid[0:N, 0:N] / N


def noise(seed, beta=1.0, stretch=1.0):
    """Tiling fractal noise 0…1; stretch > 1 draws it out vertically."""
    rng = np.random.default_rng(seed)
    fy, fx = np.meshgrid(np.fft.fftfreq(N) * N, np.fft.fftfreq(N) * N, indexing="ij")
    radius = np.maximum(np.hypot(fx, fy * stretch), 1)
    field = np.fft.ifft2(np.fft.fft2(rng.standard_normal((N, N))) / radius ** beta).real
    low, high = np.percentile(field, (1, 99))
    return np.clip((field - low) / (high - low), 0, 1)


def grid(cells, width):
    """1 on the joints of a cells × cells raster, soft over ``width`` of a cell."""
    d = np.minimum(*(np.minimum(v * cells % 1, 1 - v * cells % 1) for v in (X, Y)))
    return np.clip(1 - d / width, 0, 1)


def save(kind, name, text, size_m, color, height, rough, metal, strength, material=None):
    stem = f"{kind}_{STAMP}"
    folder = ROOT / "maps" / stem
    folder.mkdir(parents=True, exist_ok=True)
    rgb = Image.fromarray((np.clip(color, 0, 1) * 255 + .5).astype(np.uint8))
    rgb.save(ROOT / f"{stem}.jpg", quality=90)
    rgb.save(folder / "basecolor.png", optimize=True)
    dx = (np.roll(height, -1, 1) - np.roll(height, 1, 1)) * strength
    dy = (np.roll(height, -1, 0) - np.roll(height, 1, 0)) * strength
    normal = np.dstack([-dx, dy, np.ones_like(dx)])
    normal /= np.linalg.norm(normal, axis=2, keepdims=True)
    Image.fromarray(((normal * .5 + .5) * 255 + .5).astype(np.uint8)).save(folder / "normal.png", optimize=True)
    occlusion = np.clip(.75 + .25 * height / max(height.max(), 1e-6), 0, 1)
    orm = np.dstack([occlusion, np.clip(rough, 0, 1), np.full_like(rough, metal)])
    Image.fromarray((orm * 255 + .5).astype(np.uint8)).save(folder / "orm.png", optimize=True)
    Image.fromarray((np.clip(height, 0, 1) * 255 + .5).astype(np.uint8)).save(folder / "height.png", optimize=True)
    (ROOT / f"{stem}.json").write_text(json.dumps({
        "created_at": "2026-12-22T00:00:00+00:00", "source": "procedural", "backend": "make_facade_textures",
        "prompt": text, "size_m": size_m,
        "pbr": {"backend": "make_facade_textures", "created_at": "2026-12-22T00:00:00+00:00",
                "source_normal_convention": "opengl", "maps": ["basecolor", "normal", "orm", "height"]}},
        indent=2) + "\n", encoding="utf-8")
    kinds_file = ROOT / "kinds.json"
    kinds = json.loads(kinds_file.read_text(encoding="utf-8"))
    kinds[kind] = {**({"material": material} if material else {}), "name": name, "description": text}
    kinds_file.write_text(json.dumps(kinds, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def lerp(a, b, t):
    return np.asarray(a) * (1 - t[..., None]) + np.asarray(b) * t[..., None]


def concrete():
    joint = grid(2, .012)
    grain, blotch, streak = noise(1, .7), noise(2, 1.7), noise(3, 1.1, stretch=.06)
    # Dirt runs down from every joint and fades towards the next one.
    run = (1 - Y * 2 % 1) ** 1.5 * np.clip(streak * 1.8 - .7, 0, 1)
    tone = .47 + .1 * (grain - .5) + .16 * (blotch - .5)
    color = lerp([1.0, .985, .95], [.62, .6, .55], np.clip(run * 1.1, 0, 1)) * tone[..., None]
    rust = np.clip(noise(4, 1.5) - .88, 0, 1) * 3
    color = lerp(color, [.30, .24, .19], np.clip(rust, 0, .3))
    color *= (1 - .55 * joint)[..., None]
    holes = np.hypot((X * 4 % 1) - .5, (Y * 4 % 1) - .5) < .022
    color[holes] *= .55
    height = .75 - .6 * joint + .1 * (grain - .5) - .3 * holes
    save("grimy_concrete", "Grimy Concrete", "stained grey precast concrete facade panels with dark joints and "
         "water streaks, seen straight on", 3.0, color, height, .82 + .12 * grain - .15 * run, 0.0, 9)


def tiles():
    cells = 20
    joint = grid(cells, .07)
    rng = np.random.default_rng(7)
    column, row = (X * cells).astype(int), (Y * cells).astype(int)
    tone = (rng.uniform(.82, 1.0, (cells, cells)))[row, column]
    missing = (rng.random((cells, cells)) < .02)[row, column]
    dirt = np.clip(noise(8, 1.4) * .6 + noise(9, 1.1, stretch=.08) * .6 - .45, 0, 1)
    color = lerp([.42, .5, .47], [.2, .19, .16], dirt) * tone[..., None]
    color = np.where(missing[..., None], [.3, .29, .27], color)
    color = lerp(color, [.17, .165, .155], np.clip(joint * 1.4, 0, 1))
    height = np.where(missing, .2, .8) * (1 - joint) + .1 * joint
    save("facade_tiles", "Facade Tiles", "small dull green ceramic facade tiles with dirty dark grout, seen straight on",
         2.0, color, height, np.clip(.25 + .5 * dirt + .5 * joint + .5 * missing, 0, 1), 0.0, 7)


def corrugated():
    wave = .5 + .5 * np.tanh(2.2 * np.sin(2 * np.pi * 8 * X))
    rust = np.clip(noise(12, 1.3) * .75 + noise(13, 1.0, stretch=.05) * .55 - .82, 0, 1) * 3
    color = lerp(np.full(3, .86) * np.ones((N, N, 1)), [.36, .2, .12], np.clip(rust, 0, .85))
    color *= (.86 + .14 * wave)[..., None] * (.93 + .1 * noise(14, .8))[..., None]
    save("corrugated_steel", "Corrugated Steel", "light painted corrugated steel sheet with vertical ribs and rust "
         "spots, seen straight on", 2.0, color, wave, np.clip(.45 + .45 * rust, 0, 1), 0.0, 14)


if __name__ == "__main__":
    concrete()
    tiles()
    corrugated()
    print("written:", *sorted(p.name for p in ROOT.glob(f"*_{STAMP}.jpg")))
