"""Per-synthesis OmniVoice diagnostics."""
from __future__ import annotations

import re

from .vulkan_parse import vulkan_devices

_LM_BACKEND = re.compile(r"\[Load\] LM backend: Vulkan([0-9]{1,6})(?: \(CPU threads: [0-9]+\))?")
_CPU_FALLBACK = re.compile(r"using CPU backend|fall(?:ing )?back to CPU", re.IGNORECASE)
# Remove absolute directory paths, including spaces, leaving the filenames.
_DIR = re.compile(r"(?:\b[A-Za-z]:|~|(?<![\w/\\]))[\\/][^\r\n'\"|<>]*[\\/]")


def _logged_vulkan_device(lines: list[str]) -> str | None:
    """Only the LM load line proves which enumerated GPU the process opened."""
    from .backend import _spawn_env

    loads = [line for line in lines if line.startswith("[Load] LM backend:")]
    if len(loads) != 1 or not (match := _LM_BACKEND.fullmatch(loads[0])):
        return None
    if any(_CPU_FALLBACK.search(line) for line in lines):
        return None
    index = int(match[1])
    devices = vulkan_devices(lines)
    if index not in devices:
        return None
    try:
        # The effective pin includes the session CPU retry after a GPU crash.
        pin = _spawn_env().get("GGML_BACKEND", "").strip()
    except Exception:  # noqa: BLE001 - optional metadata cannot fail the self-test
        return None
    if pin and pin.casefold() != f"vulkan{index}":
        return None
    return f"Vulkan {index}: {devices[index][0]}"


def selftest_runtime(raw_log: str) -> tuple[str | None, str | None]:
    """Scrub device and log details from this CLI run or resident process."""
    from core.scrub import scrub_text

    lines = [line.strip() for line in raw_log.splitlines()]
    device = _logged_vulkan_device(lines)
    details = [line for line in lines if any(word in line.lower() for word in ("vulkan", "device", "backend"))]
    # A long CPU library scan can bury the actual device below the preview limit.
    details.sort(key=lambda line: not line.startswith("[Load] LM backend:"))
    text = _DIR.sub("", scrub_text("\n".join(details[:12])))
    return (_DIR.sub("", scrub_text(device)) if device else None), text[:2400] or None
