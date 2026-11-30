"""Chat HTTP routes — thin adapter for chat image uploads and character libraries.

Prompt assembly, state/marker extraction, and vision helpers live in
``app.core.chat_prompt`` so ``app.core`` never imports from ``app.routes``.
Attribute reads/writes on this module transparently delegate to
``app.core.chat_prompt`` for backwards compatibility with existing callers
and ``unittest.mock.patch("app.routes.chat.*")`` test seams.
"""
import sys
import types
from typing import Any, Dict

from fastapi import APIRouter, Request
from fastapi.responses import Response

from app.core import chat_prompt as _chat_prompt

router = APIRouter(prefix="/chat", tags=["chat"])


@router.post("/{user_id}/upload-image")
async def upload_chat_image(request: Request) -> Dict[str, Any]:
    """Upload an image for use in chat. Returns a temporary image ID."""
    from app.core.chat_ops import save_chat_upload
    return await save_chat_upload(request)


@router.get("/{user_id}/upload-image/{image_id}")
def get_chat_upload(image_id: str) -> Response:
    """Serve an uploaded chat image."""
    from app.core.chat_ops import resolve_chat_upload_path
    path = resolve_chat_upload_path(image_id)
    ext = path.suffix.lower()
    mime = {
        "png": "image/png",
        "jpg": "image/jpeg",
        "jpeg": "image/jpeg",
        "webp": "image/webp",
        "gif": "image/gif",
    }.get(ext.lstrip("."), "image/png")
    return Response(content=path.read_bytes(), media_type=mime)


@router.get("/{user_id}/image-library")
def chat_image_library(character: str = None) -> Dict[str, Any]:
    """List images from character libraries for linking in chat."""
    from app.core.chat_ops import build_chat_image_library
    return build_chat_image_library(character)


_OWN_ATTRS = frozenset({
    "router",
    "upload_chat_image",
    "get_chat_upload",
    "chat_image_library",
    "_chat_prompt",
    "_OWN_ATTRS",
    "_ChatRouteModule",
})


class _ChatRouteModule(types.ModuleType):
    """Forwards legacy prompt/marker attribute access and patches to ``chat_prompt``."""

    def __getattr__(self, name: str) -> Any:
        return getattr(_chat_prompt, name)

    def __setattr__(self, name: str, value: Any) -> None:
        super().__setattr__(name, value)
        if not name.startswith("__") and name not in _OWN_ATTRS:
            setattr(_chat_prompt, name, value)

    def __delattr__(self, name: str) -> None:
        super().__delattr__(name)
        if not name.startswith("__") and name not in _OWN_ATTRS and hasattr(_chat_prompt, name):
            delattr(_chat_prompt, name)


_self = sys.modules[__name__]
_self.__class__ = _ChatRouteModule
for _k, _v in _chat_prompt.__dict__.items():
    if not _k.startswith("__") and _k not in _OWN_ATTRS:
        object.__setattr__(_self, _k, _v)
