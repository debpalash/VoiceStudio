"""Validate the separately pinned CT2 artifact before any package mutation."""
import re
from pathlib import PurePosixPath

_SOURCES = frozenset({
    "https://github.com/OpenNMT/CTranslate2/releases/download/v4.8.2/rocm-python-wheels-Windows.zip",
    # Built by .github/workflows/ct2-rocm-windows.yml from pinned upstream source.
    "https://github.com/VoiceStudio-Labs/VoiceStudio/releases/download/ct2-rocm-4.8.4-78b1e17/rocm-python-wheels-Windows.zip",
})
_PINS = ("archive_size", "archive_sha256", "wheel_sha256", "binary_sha256")


def ct2_pinned(config):
    """Whether the build is published and pinned; until then it is never downloaded."""
    return all(config.get(field) is not None for field in _PINS)


def validate_ct2_recipe(config, *, allow_unpinned=False):
    """Reject unapproved sources, unsafe members and incomplete integrity pins.

    ``allow_unpinned`` admits a build whose release is not published yet: every
    pin is then unset (never partially set), and callers treat it as absent.
    """
    if config.get("archive_url") not in _SOURCES:
        raise RuntimeError("Windows ROCm CT2 recipe has an unapproved source")
    member = config.get("wheel_member", "")
    path = PurePosixPath(member)
    expected = f"ctranslate2-{config['version']}-cp312-cp312-win_amd64.whl"
    if path.is_absolute() or ".." in path.parts or "\\" in member or path.name != expected:
        raise RuntimeError("Windows ROCm CT2 recipe has an unsafe wheel member")
    if allow_unpinned and all(config.get(field) is None for field in _PINS):
        return
    if type(config.get("archive_size")) is not int or not 0 < config["archive_size"] <= 512 * 1024**2:
        raise RuntimeError("Windows ROCm CT2 recipe has an invalid archive size")
    for field in ("archive_sha256", "wheel_sha256", "binary_sha256"):
        if not re.fullmatch(r"[0-9a-f]{64}", str(config.get(field, ""))):
            raise RuntimeError("Windows ROCm CT2 recipe has an invalid sha256 pin")
