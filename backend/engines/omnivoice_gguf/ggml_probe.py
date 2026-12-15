"""Ask the shipped GGML module for its Vulkan devices without loading any weights."""
from __future__ import annotations

import logging
import subprocess
import sys

from .runtime_log import vulkan_devices
from .vulkan_types import _vendor

logger = logging.getLogger("omnivoice.gguf.vulkan")

# Keep native driver initialization out of the server. GGML prints each device
# to stderr. Check its return count too, so a partial log cannot shift indices.
_ENUMERATE = (
    "import ctypes, sys; "
    "print(ctypes.CDLL(sys.argv[1]).ggml_backend_vk_get_device_count())"
)


def bundled_devices() -> list[dict]:
    """Only use a checksum-verified bundle. A missing or broken probe is inconclusive."""
    from . import backend

    if sys.platform not in ("win32", "linux"):
        return []
    name = "ggml-vulkan.dll" if sys.platform == "win32" else "libggml-vulkan.so"
    module = backend._bin_dir() / name
    try:
        if not module.is_file() or name not in backend._load_checksum_manifest():
            return []
        if not backend._make_backend_class()._binary_status()[0]:
            return []
        result = subprocess.run(  # nosec B603 - fixed code, absolute verified library
            [sys.executable, "-I", "-S", "-c", _ENUMERATE, str(module)],
            capture_output=True, text=True, encoding="utf-8", errors="replace",
            timeout=4, check=False, env=backend._spawn_env(),
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        if result.returncode:
            return []
        devices = vulkan_devices(result.stderr.splitlines())
        if not devices or len(devices) != int(result.stdout):
            return []
        rows = []
        for index in range(len(devices)):
            gpu, shared = devices.get(index, ("", None))
            if shared is None or _vendor(None, gpu) == "other":
                return []
            rows.append({
                "vk_index": index, "name": gpu,
                "type": "INTEGRATED_GPU" if shared else "DISCRETE_GPU",
            })
        return rows
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        logger.debug("Bundled Vulkan enumeration unavailable", exc_info=True)
        return []
