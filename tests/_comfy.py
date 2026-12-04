"""The one import helper for tests that need a node module.

The pack is loaded as a stub package `llm_prompt_pack` whose `__path__` is this checkout's
root, so the pack's heavy `__init__.py` never runs and a worktree never imports another
checkout. Every such test imports through `load()`, so one process holds one copy of each
module (one `_RUNNER_LOCK`). `load()` raises `unittest.SkipTest` when ComfyUI is missing.

Same pattern as the inline loader in `test_studio_node.py` (phase 1).
"""
import atexit
import contextlib
import importlib
import io
import os
import shutil
import sys
import tempfile
import types
import unittest
import warnings
from pathlib import Path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMFY = r"E:\ComfyUI-Easy-Install\ComfyUI"
for _p in (ROOT, COMFY):
    if _p not in sys.path:
        sys.path.insert(0, _p)

# Third-party import noise, not this pack's: torch warns about pynvml, SWIG-built modules
# warn at import and at interpreter exit, and dill leaves os.devnull open until exit.
warnings.filterwarnings("ignore", message=r"builtin type (SwigPy|swigvarlink)", category=DeprecationWarning)
warnings.filterwarnings("ignore", message=r"unclosed file .*name='nul'", category=ResourceWarning)

try:
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        import comfy_api.latest  # noqa: F401
        import torch  # noqa: F401
    HAVE_COMFY = True
except Exception:  # pragma: no cover - plain python without ComfyUI
    HAVE_COMFY = False

PKG = "llm_prompt_pack"


# Files the pack's modules write beside themselves at run time (model checks and caches). The tests get their own
# copies in a temp folder: a test run once wrote a fake "routed" model into the checkout's real check file.
_RUNTIME_FILES = {"llm_prompt_api_node": ("_MODEL_CHECK_FILE",), "gemini_image_node": ("MODEL_CACHE_FILE",)}
_SCRATCH: list[str] = []


def _scratch() -> str:
    if not _SCRATCH:
        _SCRATCH.append(tempfile.mkdtemp(prefix="luna-llm-tools-tests-"))
        atexit.register(shutil.rmtree, _SCRATCH[0], True)
    return _SCRATCH[0]


def _redirect_runtime_files() -> None:
    for name, attrs in _RUNTIME_FILES.items():
        mod = sys.modules.get(f"{PKG}.{name}")
        for attr in attrs:
            path = getattr(mod, attr, None)
            if path is not None and os.path.normcase(str(Path(path).parent)) == os.path.normcase(ROOT):
                setattr(mod, attr, Path(_scratch()) / Path(path).name)


def load(name: str):
    """Import `<pack>.<name>` through the stub package; SkipTest without ComfyUI."""
    if not HAVE_COMFY:
        raise unittest.SkipTest("comfy_api not importable (run with the ComfyUI python)")
    if PKG not in sys.modules:
        pkg = types.ModuleType(PKG)
        pkg.__path__ = [ROOT]
        sys.modules[PKG] = pkg
    # The pack's modules print their key / model checks on import; keep the test output clean.
    with contextlib.redirect_stdout(io.StringIO()), warnings.catch_warnings():
        warnings.simplefilter("ignore")
        mod = importlib.import_module(f"{PKG}.{name}")
    _redirect_runtime_files()  # also for a module another one imported
    return mod
