"""Template-based humanoid body fitting and 4096^2 Mixamo GLB baking (P2+P3 of Template-Fit)."""

from app.core.template_fit.api import (
    FitResult,
    fit_body,
    load_fit_artifact,
    save_fit_artifact,
)
from app.core.template_fit.bake import (
    TemplateBakeError,
    bake_body,
    build_template_rig_reference_glb,
)

__all__ = [
    "FitResult",
    "TemplateBakeError",
    "bake_body",
    "build_template_rig_reference_glb",
    "fit_body",
    "load_fit_artifact",
    "save_fit_artifact",
]
