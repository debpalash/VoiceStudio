"""Hugging Face downloads through the computer's proxy when nothing else works.

Python reads a proxy from the environment, the Windows registry or macOS's fixed
settings, but not from an automatic (PAC) script or a Linux desktop's settings.
The desktop app resolves those and names the proxy in ``OMNIVOICE_SYSTEM_PROXY``.

It is only a candidate: ``endpoint_race`` tries it after Hugging Face and its
mirror both fail directly, and uses it only when they answer through it. Only
Hugging Face requests of this process and engine processes started while it is in
use go through it. A proxy the user configured always wins.
"""
from __future__ import annotations

import logging
import os
import threading
import urllib.request
from collections.abc import MutableMapping
from contextlib import contextmanager
from typing import Iterator, Optional
from urllib.parse import urlsplit

logger = logging.getLogger("omnivoice.hub_proxy")

PROXY_ENV = "OMNIVOICE_SYSTEM_PROXY"
_SCHEMES = {"http", "https", "socks5", "socks5h"}  # what the hub client speaks

_active = False
_choices = 0  # how often the user chose a proxy or download server
_trial = threading.local()  # one probe's route, without touching other requests
_install_lock = threading.Lock()
_installed = False


def _user_proxy() -> bool:
    """The user set a proxy, or said Hugging Face must not go through one."""
    try:
        found = urllib.request.getproxies()
        no_proxy = os.environ.get("no_proxy") or os.environ.get("NO_PROXY") or ""
        if urllib.request.proxy_bypass_environment("huggingface.co", {"no": no_proxy}):
            return True
    except Exception:  # noqa: BLE001 -- unreadable settings: leave them in charge
        return True
    return any(found.get(kind) for kind in ("https", "http", "all"))


def candidate() -> Optional[str]:
    """The computer's proxy, when Python cannot see one itself. Never raises."""
    address = (os.environ.get(PROXY_ENV) or "").strip()
    if not address or _user_proxy():
        return None
    try:
        parts = urlsplit(address)
        valid = parts.scheme in _SCHEMES and bool(parts.hostname) and (parts.port or 1) > 0
    except ValueError:
        return None
    return address if valid else None


def in_use() -> bool:
    return _active and candidate() is not None


def choices() -> int:
    return _choices


def use(active: bool, *, asked_at: Optional[int] = None) -> None:
    """Send this process's Hugging Face requests through the proxy, or stop.

    ``asked_at`` is ``choices()`` from before the check that decided this; a
    choice the user made meanwhile wins.
    """
    global _active
    if active == _active or (active and asked_at not in (None, _choices)):
        return
    if active and not _install():
        return
    _active = active
    logger.info("Hugging Face requests %s the computer's proxy", "use" if active else "no longer use")


@contextmanager
def trial(through_proxy: bool) -> Iterator[None]:
    """Route this thread's requests one way, for a probe."""
    before = getattr(_trial, "route", None)
    _trial.route = through_proxy and _install()
    try:
        yield
    finally:
        _trial.route = before


def user_choice_changed() -> None:
    """The user set a proxy or a download server: stop, until a check needs it again."""
    global _choices
    _choices += 1
    use(False)
    if _installed:
        # The next request builds a client that reads the user's proxy, if any.
        from huggingface_hub.utils import close_session

        close_session()


def child_env(env: MutableMapping[str, str]) -> bool:
    """Give an engine process the proxy while it is in use here; True if it got it."""
    address = candidate() if _active else None
    if not address:
        return False
    # Lower case too: Python prefers it, even when it is inherited and empty.
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "http_proxy", "https_proxy"):
        env[name] = address
    local = [h.strip() for h in (env.get("NO_PROXY") or env.get("no_proxy") or "").split(",") if h.strip()]
    env["NO_PROXY"] = env["no_proxy"] = ",".join(dict.fromkeys([*local, "localhost", "127.0.0.1", "::1"]))
    return True


def _through_proxy() -> bool:
    route = getattr(_trial, "route", None)
    return _active if route is None else route


def _install() -> bool:
    """Teach the hub client both routes once; switching later closes nothing."""
    global _installed
    with _install_lock:
        if _installed:
            return True
        if candidate() is None:
            return False
        try:
            import httpx2
            from huggingface_hub import set_client_factory
            from huggingface_hub.utils._http import default_client_factory, hf_request_event_hook

            class Router(httpx2.BaseTransport):
                def __init__(self, address: str) -> None:
                    self._direct = httpx2.HTTPTransport()
                    self._proxied = httpx2.HTTPTransport(proxy=address)

                def handle_request(self, request):
                    route = self._proxied if _through_proxy() else self._direct
                    return route.handle_request(request)

                def close(self) -> None:
                    self._direct.close()
                    self._proxied.close()

            def factory():
                address = candidate()
                if address is None:  # the user has set a proxy since
                    return default_client_factory()
                return httpx2.Client(
                    transport=Router(address),
                    event_hooks={"request": [hf_request_event_hook]},
                    follow_redirects=True,
                    timeout=None,
                )

            factory().close()  # an unusable address must not replace a working client
            set_client_factory(factory)
        except Exception as exc:  # noqa: BLE001 -- without it, downloads work as before
            logger.warning("The computer's proxy cannot be used for Hugging Face (%s)", type(exc).__name__)
            return False
        _installed = True
        return True
