"""Create a world variant: a new world from the build export of another one, which it follows from then on (core.variant_sync).

Spec: docs/superpowers/specs/2026-12-23-world-variants-design.md § 3. Only the export is read; whoever wants the newest state writes one first.

The world is built in ``<target>.creating`` beside the target and gets its name with one rename, so there is a whole world or none. No
play state, no user, no character: the first start makes an admin. variant.json is there from the start, for the filling reads it, and so
what a killed process leaves can never run as an ordinary world.

The storage folder is chosen per process: :func:`create` belongs in one of its own (scripts/create_variant.py, :func:`create_apart`), :func:`check` does not.
"""
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Tuple, Union

from app.core import paths, variant, variant_sync
from app.core.build_names import Refusal
from app.core.build_state import sync_dir, write_json
from app.core.db import get_connection, init_schema
from app.core.log import get_logger
from app.core.timeutils import utc_now_iso
from app.core.world_partition import BUILD, side_of_entry

logger = get_logger("variant_create")

REPO = Path(__file__).resolve().parents[2]
#: What a server looks for in its working folder. ``logs`` is its own.
_SHARED_FOLDERS = ("static", "models", "voices")
#: Ends the name of the folder beside the world for what is the server's own.
_RUN = "-run"
#: How long the process of :func:`create_apart` may take. A world of some gigabytes takes minutes.
CREATE_TIMEOUT_S = 3600.0

NOTES = (
    "The copy of the instance folder contains the API keys and passwords of this installation. Two servers cannot share one instance.",
    "The first start creates the user admin and logs the password once (BOOTSTRAP ADMIN).",
    "A browser keeps one login per host name, whatever the port: two worlds under one name log each other out. A second host name or a "
    "second browser profile helps.",
    "While a variant is being created its folder is called <target>.creating. Nobody may start a server on that folder; one that is tried refuses to start.",
)


class TookTooLong(Refusal):
    """The creation was stopped."""


def _instance() -> Path:
    return Path(os.environ.get("INSTANCE_DIR", "").strip() or REPO / "instance").resolve()


def check(base: Union[str, Path], target: Union[str, Path], name: str, port: int) -> Tuple[Path, Path, variant_sync.Export]:
    """The two folders as they really are, and the export; a Refusal says why there can be no such variant. Changes nothing."""
    for path in (base, target):
        if not Path(path).is_absolute():
            raise Refusal("{path} is no absolute path.", path=str(path))
    if not name.strip():
        raise Refusal("The variant needs a name.")
    if not 0 < port < 65536:
        raise Refusal("{port} is no port.", port=port)
    base, target = Path(base).resolve(), Path(target).resolve()
    if os.path.lexists(base / variant.VARIANT_FILE):
        raise Refusal("The world at {path} is a variant itself. A variant needs a base that is none.", path=str(base))
    if target == base or base in target.parents or target in base.parents:
        raise Refusal("The base and the variant cannot lie in each other.")
    if target == REPO or REPO in target.parents and target.parent != REPO / "worlds":      # there start.sh --world and Docker keep them
        raise Refusal("The variant cannot lie in the program folder {path}, except directly in worlds/. Parts of that folder are open to everybody, "
                      "without a login.", path=str(REPO))
    if target == _instance() or _instance() in target.parents:
        raise Refusal("The variant cannot lie in the instance folder {path}.", path=str(_instance()))
    for folder in target.parents:       # a world IN the target is refused below: then it is not empty
        if os.path.lexists(folder / "world.db"):
            raise Refusal("{path} is a world already. The variant cannot lie in it.", path=str(folder))
    if target.name.endswith(variant.CREATING):
        raise Refusal("The name of a world cannot end with {ending}.", ending=variant.CREATING)
    if target.exists() and (not target.is_dir() or any(target.iterdir())):
        raise Refusal("{path} is there already and is not empty.", path=str(target))
    if not _instance().is_dir():
        raise Refusal("The instance folder {path} is not there. The server of the new world needs a copy of it.", path=str(_instance()))
    run = target.with_name(target.name + _RUN)
    if os.path.lexists(run):        # the copy of the instance would end up inside the one that is there
        raise Refusal("{path} is there already. The server of the new world needs this folder: move it away, or choose another target.", path=str(run))
    return base, target, variant_sync.read_export(base)


def create(base: Union[str, Path], target: Union[str, Path], name: str, port: int = 8001) -> Dict[str, Any]:
    """Build the variant and say how to start it: ``{path, files, bytes, seconds, commands, notes}``. A Refusal, or whatever went wrong,
    leaves nothing behind."""
    begun = time.monotonic()
    base, target, export = check(base, target, name, port)
    work = target.with_name(target.name + variant.CREATING)
    above = [folder for folder in work.parents if not folder.exists()]      # from the inside out
    try:
        work.parent.mkdir(parents=True, exist_ok=True)
        try:
            work.mkdir()
        except FileExistsError:
            raise Refusal("{path} is there already: this variant is being created right now, or an attempt was broken off. In that case delete "
                          "the folder.", path=str(work)) from None
    except BaseException:
        _remove_empty(above)
        raise
    try:
        _build(work, base, export.world_id, name.strip())
        os.rename(work, target)     # onto an empty folder as well, and onto nothing else
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)
        _remove_empty(above)
        raise
    try:
        sync_dir(target.parent)
    except OSError as e:        # the world is there: only a power cut in the next seconds could still take its name away
        logger.warning("%s is created, but its folder could not be flushed to the disk: %s", target, e)
    paths.init(target)
    return _made(target, port, begun)


def _made(target: Path, port: int, begun: float) -> Dict[str, Any]:
    files = [p.stat().st_size for p in target.rglob("*") if p.is_file() and side_of_entry(p.relative_to(target).parts[0]) == BUILD]
    return {"path": str(target), "files": len(files), "bytes": sum(files), "seconds": round(time.monotonic() - begun, 3),
            "commands": start_commands(target, port), "notes": list(NOTES)}


def create_apart(base: Union[str, Path], target: Union[str, Path], name: str, port: int) -> Dict[str, Any]:
    """:func:`create` in a process of its own, for a server that has its own world open. Raises what that raises: a Refusal, else an OSError or
    RuntimeError with its text."""
    from app.core.build_export import write_export
    try:
        check(base, target, name, port)
    except (variant_sync.BaseUnreachable, variant_sync.EngineDiffers):
        pass        # the export that is written next is a good one; everything else is asked before anything is written
    write_export()
    target = check(base, target, name, port)[1]
    work = target.with_name(target.name + variant.CREATING)
    above, foreign = [folder for folder in work.parents if not folder.exists()], os.path.lexists(work)
    env = {**os.environ, "PYTHONPATH": str(REPO), "INSTANCE_DIR": str(paths.get_instance_dir())}
    env.pop("STORAGE_DIR", None)
    begun = time.monotonic()
    try:
        done = subprocess.run([sys.executable, "-c", "from app.core.variant_create import _answer; _answer()", json.dumps([str(base), str(target), name, port])],
                              cwd=REPO, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=CREATE_TIMEOUT_S)
    except subprocess.TimeoutExpired as e:
        if not foreign and os.path.lexists(target / variant.VARIANT_FILE):      # it has its name, so all of it is there
            logger.warning("Creating the variant %s took longer than %.0f s, but it is complete", target, CREATE_TIMEOUT_S)
            return _made(target, port, begun)
        logger.error("Creating the variant %s was stopped after %.0f s", target, CREATE_TIMEOUT_S)
        if not foreign:         # it was killed and could not clean up behind itself
            shutil.rmtree(work, ignore_errors=True)
            _remove_empty(above)
        raise TookTooLong("Creating the variant took longer than {minutes} minutes and was stopped. Look at the disk of the target folder and try again.",
                          minutes=round(CREATE_TIMEOUT_S / 60)) from e
    line = next((text for text in reversed(done.stdout.splitlines()) if text.startswith(_ANSWER)), "")
    if not line:
        logger.error("Creating the variant %s ended with %s:\n%s", target, done.returncode, done.stderr[-4000:])
        raise RuntimeError(f"the process that creates the variant ended with {done.returncode}")
    said = json.loads(line[len(_ANSWER):])
    if "refused" in said:
        raise Refusal(said["refused"], **said["params"])
    if "error" in said:
        logger.error("Creating the variant %s failed:\n%s", target, done.stderr[-4000:])
        raise OSError(said["errno"], said["error"]) if said["errno"] else RuntimeError(said["error"])
    return said


#: Before the one line of :func:`_answer` that counts.
_ANSWER = "=> "


def _answer() -> None:
    """The other side of :func:`create_apart`."""
    try:
        said = create(*json.loads(sys.argv[1]))
    except Refusal as e:
        said = {"refused": e.template, "params": e.params}
    except Exception as e:  # noqa: BLE001 — the server says it
        logger.exception("The variant could not be created")
        said = {"error": (e.strerror if isinstance(e, OSError) else "") or str(e) or type(e).__name__, "errno": e.errno if isinstance(e, OSError) else None}
    print(_ANSWER + json.dumps(said, default=str), flush=True)


def _remove_empty(folders: List[Path]) -> None:
    """The folders this creation made above its own, unless somebody has put something there."""
    for folder in folders:
        try:
            folder.rmdir()
        except OSError:
            pass


def _build(root: Path, base: Path, base_id: str, name: str) -> None:
    paths.init(root)
    write_json(root / variant.VARIANT_FILE, {"base": str(base), "base_id": base_id, "name": name, "created_at": utc_now_iso()})
    init_schema()
    try:
        result = variant_sync.fill()
        if result.get("unfinished") or result.get("kept_files"):
            raise OSError(result["unfinished"] or f"files could not be put into place: {', '.join(result['kept_files'][:5])}")
    finally:
        conn = get_connection()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")     # all of it in world.db before the folder gets its name
        conn.close()


def start_commands(target: Path, port: int) -> List[str]:
    """What an admin types, once, and the last one for every start. One folder beside the world takes what is the server's own.
    ``--app-dir`` stands before the application: start.sh takes any process with "uvicorn app.server:app" for the server it may stop."""
    run = target.with_name(target.name + _RUN)

    def line(*words: Any) -> str:
        return shlex.join(map(str, words))

    links = [REPO / folder for folder in _SHARED_FOLDERS if (REPO / folder).exists()]
    server = line(sys.executable, "-m", "uvicorn", "--app-dir", REPO, "app.server:app", "--host", "0.0.0.0", "--port", port)
    return [line("mkdir", "-p", run / "logs"),
            line("cp", "-a", _instance(), run / "instance"),
            line("ln", "-s", *links, f"{run}/"),
            f"cd {shlex.quote(str(run))} && STORAGE_DIR={shlex.quote(str(target))} INSTANCE_DIR={shlex.quote(str(run / 'instance'))} {server}"]
