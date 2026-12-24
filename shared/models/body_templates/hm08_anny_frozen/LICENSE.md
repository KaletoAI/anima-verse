# License — `hm08_anny_frozen` Body Template

SPDX-License-Identifier: `CC0-1.0`

This body-template package (`template.npz` and `template.json`) contains pure static mesh, UV, skeleton, joint-regressor, and skinning-weight data released under the **[CC0 1.0 Universal (CC0-1.0)](https://creativecommons.org/publicdomain/zero/1.0/)** public-domain dedication. Exported character assets derived from this template carry no attribution or license-bundling obligation.

## Upstream Asset Provenance

1. **MakeHuman `hm08` Base Mesh and Default Skeleton (`base.obj`, `default.mhskel`)**
   - License: **CC0 1.0 Universal** (explicitly dedicated to the public domain in September 2020; MakeHuman bundled graphical assets are CC0 1.0, distinct from MakeHuman's application source code).
   - Copyright holders at the point of release to CC0:
     - Copyright (C) 2020 Data Collection AB (`https://www.datacollection.se`)
     - Copyright (C) 2020 Joel Palmius
     - Copyright (C) 2020 Jonas Hauquier
   - Project homepage: `http://www.makehumancommunity.org` (adapted via MPFB2: `https://github.com/makehumancommunity/mpfb2/`).

   - `faces/` and `bodies/` (ready-made skins): MakeHuman's asset packs "MakeHuman system assets", "Skins 01" and "Skins 02", all CC0 1.0 (`https://static.makehumancommunity.org/assets/assetpacks.html`), resampled into the template's atlas by `scripts/export_skins.py`.

2. **Anny Skinning Weights and MPFB2 Asset Adaptation (`weights.default.json`)**
   - License: **CC0 1.0 Universal**
   - Copyright (C) 2025 NAVER Corp. (`https://github.com/naver/anny`, `src/anny/data/mpfb2/`).
   - Symmetrized, island-free default skinning weights mapped onto the 52-bone `mixamorig:` hierarchy.
