"""Client features a package switches on (capability ``client.features``).

Some client behaviour exists in the core client code but is offered only when
an add-on package asks for it. The core keeps a closed catalogue of such
feature words (``KNOWN``) and names no package: a package contributes with
``hooks.register_provider("client.features", fn, owner=..., multiple=True)``,
called as ``fn()`` and answering an iterable of feature words.

``enabled()`` is the sorted, de-duplicated list of catalogue words some
contributor named. A contributor that raises counts as nothing (logged); a word
outside the catalogue is ignored with one warning per word. Packages load at
server start, so the answer only changes with a restart.
"""
from typing import List, Set

from app.core.log import get_logger

logger = get_logger("client_features")

CAPABILITY = "client.features"

# The closed catalogue. A new word needs client code that reads it.
#   section_view — the native client's section view window (key X).
KNOWN = frozenset({"section_view"})

_warned_unknown: Set[str] = set()


def enabled() -> List[str]:
    """Every catalogue word a contributor named, sorted and de-duplicated."""
    from app.core.hooks import get_providers
    out: Set[str] = set()
    for fn in get_providers(CAPABILITY) or []:
        try:
            words = list(fn() or [])
        except Exception as e:  # noqa: BLE001 — one broken package never disables another's feature
            logger.warning("client feature provider %s failed: %s",
                           getattr(fn, "__qualname__", fn), e)
            continue
        for word in words:
            if isinstance(word, str) and word in KNOWN:
                out.add(word)
                continue
            key = repr(word)
            if key not in _warned_unknown:
                _warned_unknown.add(key)
                logger.warning("client feature provider %s named an unknown feature %s — ignored",
                               getattr(fn, "__qualname__", fn), key)
    return sorted(out)
