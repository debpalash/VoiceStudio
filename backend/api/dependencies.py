"""
Shared FastAPI dependencies.

These are intentionally tiny — one concern per dependency — so they can be
composed at the route or router level without surprises.

Currently exposed:
- `require_loopback`: 403 unless the request came from a loopback origin
  (read-only bootstrap is allowed in explicit server mode; mutations still
  require the admin API key — see `_server_mode`).
- `require_admin`: method-aware admin gate for privileged routers.
- `require_admin_action`: strict admin gate for side-effectful GET actions.
- `require_consumer_credential`: the consumption tier for surfaces that return
  stored user content.
- `require_generated_render_tier`: that same tier, for a generated render only —
  the ``/audio/{audio_id}.mp3|ogg|opus`` route also serves mount-owned longform
  and audiobook filenames, which stay reachable.
- `require_native_access`: true-loopback-only access to the host filesystem;
  unlike `require_loopback`, it is never bypassed by server mode.
- `ws_remote_authorized`: whether a WebSocket handshake from a non-loopback
  client carries the remote API key (Wave 2.3).
- `require_ws_access`: the shared WebSocket admission gate every WS endpoint
  awaits before `accept()` — cross-site origin rejection, then the
  loopback/trusted-network/remote-credential check.
"""

import os
import re

from fastapi import HTTPException, Request

from core.auth import (
    CredentialTransport,
    PrincipalKind,
    is_delegated_consumer,
    is_local_host,
    is_loopback,
    presents_valid_credential,
    principal_for,
    remote_api_key,
)
from core.browser_guard import reject_cross_site_get
from core.csrf import SAFE_HTTP_METHODS, cookie_csrf_allowed, origin_allowed

_TRUTHY = frozenset({"1", "true", "yes", "on"})

#: Header the MCP server stamps on the in-process requests it makes on behalf
#: of an HTTP MCP caller (``mcp_server.py``) without proven admin credentials.
#: The caller or a separate HTTP backend may itself use loopback; that address
#: alone must not make the delegated request an administrator. It only *reduces*
#: privilege — it makes this gate skip its loopback short-circuit — so a client
#: that sends it by hand gains nothing (#4128).
DELEGATED_CALLER_HEADER = "x-omnivoice-delegated"


def _is_delegated_caller(request) -> bool:
    """Whether the MCP server marked this request as a remote caller's errand.

    Read through ``headers`` so the gate keeps working with the minimal request
    stubs the tests use; a missing or blank header is the privileged default.
    """
    headers = getattr(request, "headers", None) or {}
    getter = getattr(headers, "get", None)
    if not callable(getter):
        return False
    value = getter(DELEGATED_CALLER_HEADER, "")
    return str(value or "").strip().lower() in _TRUTHY


def has_direct_desktop_authority(connection) -> bool:
    """Scope access to saved desktop personalization; never grants route access.

    Require a genuine loopback principal and a loopback destination, excluding
    delegated MCP requests and ordinary LAN/tunnel Host names on a proxy.
    Remote admin, PIN, and configured trusted networks do not confer this.
    """
    if connection is None or _is_delegated_caller(connection) or is_delegated_consumer(connection):
        return False
    try:
        return (is_loopback(connection.url.hostname)
                and principal_for(connection).kind == PrincipalKind.LOOPBACK)
    except (AttributeError, ValueError):
        return False


def _delegated_presents_admin_credential(request, *, side_effectful_get: bool = False) -> bool:
    """Credential check for a delegated request, ignoring its peer address.

    :func:`_request_presents_admin_credential` reads the canonical principal,
    which resolves a loopback peer to ``LOOPBACK`` before any credential is
    looked at — so it can never approve the MCP bridge's forged 127.0.0.1 peer.
    For a delegated request use the credential's own capability and transport,
    including cookie CSRF for mutations, rather than the forged peer's trust.
    """
    from core.auth import credential_principal

    principal = credential_principal(request)
    if principal is None:
        return False
    if (principal.transport in {CredentialTransport.COOKIE, CredentialTransport.LEGACY_COOKIE}
            and (side_effectful_get
                 or str(getattr(request, "method", "GET")).upper() not in SAFE_HTTP_METHODS)):
        return cookie_csrf_allowed(request, side_effectful_get=side_effectful_get)
    return True


def _server_mode() -> bool:
    """Whether this process is a headless server deployment (Docker image).

    In Docker the loopback gate is *unenforceable*: Docker's network NAT
    rewrites ``request.client.host`` to the bridge gateway (e.g. 172.17.0.1)
    even for a localhost-only ``-p 127.0.0.1:3900:3900`` mapping, so every
    request looks non-loopback and the gate 403s the operator out of the
    system/settings routes they need (issue #261 — incl. ``/system/info``,
    which blanks the version display).

    The Docker image sets ``OMNIVOICE_SERVER_MODE=1`` to opt out of the gate.
    Network exposure then rests on the operator's port mapping plus the
    optional share PIN (``NetworkAccessMiddleware`` still 401s unauthenticated
    non-loopback clients whenever a PIN is set). The desktop build never sets
    this, so its loopback boundary — including denying LAN share guests access
    to admin routes — is unchanged. Read at call time so it stays testable.
    """
    return os.environ.get("OMNIVOICE_SERVER_MODE", "").strip().lower() in _TRUTHY


def validate_server_admin_key() -> None:
    """Reject an explicitly blank key before a server-mode app starts."""
    raw_key = os.environ.get("OMNIVOICE_API_KEY")
    if _server_mode() and raw_key is not None and not raw_key.strip():
        raise RuntimeError(
            "OMNIVOICE_API_KEY is blank; configure a non-whitespace administrator key"
        )


def _configured_pin(request) -> str | None:
    """The active share PIN (``app.state.network_share.pin``) or None. Read via
    getattr so a bare Request stub (or a request that hit before lifespan set
    the state) never raises — a missing PIN just means 'no PIN gate'."""
    app = getattr(request, "app", None)
    state = getattr(app, "state", None) if app is not None else None
    ns = getattr(state, "network_share", None) if state is not None else None
    return getattr(ns, "pin", None) if ns is not None else None


def _admin_credential_configured(request) -> bool:
    """Whether an API key or share PIN is configured.

    The PIN cannot authorize admin access, but its presence means the operator
    opted out of bare-server discovery. Remote admin then remains closed until
    they configure and present the long API key.
    """
    if remote_api_key():
        return True
    return bool(_configured_pin(request))


def _request_presents_admin_credential(
    request,
    *,
    side_effectful_get: bool = False,
) -> bool:
    """Whether the canonical principal carries remote admin capability.

    API-key and short-lived session principals may unlock server-mode admin.
    PIN and trusted-network principals remain consumption-only.
    """
    principal = principal_for(request)
    if principal.kind not in {
        PrincipalKind.API_KEY,
        PrincipalKind.ADMIN_SESSION,
    }:
        return False
    if principal.transport not in {
        CredentialTransport.COOKIE,
        CredentialTransport.LEGACY_COOKIE,
    }:
        return True
    method = str(getattr(request, "method", "GET")).upper()
    if side_effectful_get or method not in SAFE_HTTP_METHODS:
        return cookie_csrf_allowed(
            request,
            side_effectful_get=side_effectful_get,
        )
    return True


def _require_consumer(request: Request, *, allow_bare_server: bool) -> None:
    principal = principal_for(request)
    if not principal.allows("consume"):
        # Explicit bare-server deployments delegate consumption to their port
        # mapping. Preserve browser export history without granting admin/native.
        if (allow_bare_server and _server_mode() and not _admin_credential_configured(request)
                and principal.transport == CredentialTransport.NONE):
            return
        raise HTTPException(status_code=403, detail="authenticated consumer required")
    if principal.transport in {CredentialTransport.COOKIE, CredentialTransport.LEGACY_COOKIE}:
        if request.method.upper() not in SAFE_HTTP_METHODS and not cookie_csrf_allowed(request):
            raise HTTPException(status_code=403, detail="CSRF validation failed")


def require_consumer(request: Request) -> None:
    """Allow metadata access to local clients and authenticated remote consumers."""
    _require_consumer(request, allow_bare_server=True)


async def require_consumer_credential(request: Request) -> None:
    """The consumption tier for surfaces that return stored user content.

    Same tiers as `require_consumer` — loopback, admin session, API key, share
    PIN, trusted network — minus the credential-free server-mode exemption. That
    exemption exists so the operator's own browser behind Docker's NAT is not
    refused, and it cannot tell that browser from an anonymous LAN peer: in a
    bare `docker run` (server mode, no API key, no PIN) every request looks
    anonymous. Reads that hand back recorded audio, transcripts or stored job
    rows therefore require a real tier, which a Docker deployment satisfies
    with the API key its compose file already requires, or with a share PIN.

    ``async`` on purpose, like `require_admin`: the check is pure in-memory work,
    and a sync dependency is dispatched through the shared worker pool, where the
    blocking sync dub reads on these same routers can queue it behind them
    (#2594 class).
    """
    _require_consumer(request, allow_bare_server=False)


def holds_consumer_credential(scope) -> bool:
    """Whether the caller holds `require_consumer_credential`'s tier.

    For ASGI middleware that must know, before a route answers, whether this
    caller could later read stored content back (a retained transcription).
    """
    try:
        _require_consumer(Request(scope), allow_bare_server=False)
    except HTTPException:
        return False
    return True


#: A generated render's id, as ``services/generation_audio.py`` writes it into
#: ``OUTPUTS_DIR`` (and as the encoded-audio routes validate it). Longform and
#: audiobook files live in the same directory under names like ``story_<job>.mp3``
#: and are served by the ``/audio`` mount instead, so their names never match.
_GENERATED_RENDER_ID = re.compile(r"[0-9a-f]{8}")


async def require_generated_render_tier(request: Request) -> None:
    """The consumption tier, for a generated render and only for one.

    ``/audio/{audio_id}.mp3|ogg|opus`` also serves longform and audiobook files
    whose names are not generated ids; those belong to the ``/audio`` mount, and
    a bare-server client that could still render one must still be able to fetch
    it. The generated-render branch is this route's to authorize.
    """
    path_params = getattr(request, "path_params", None)
    audio_id = path_params.get("audio_id", "") if isinstance(path_params, dict) else ""
    # fullmatch, not search: a longform/audiobook file's name is
    # ``<job_type>_<job_id>``, and a job id can itself contain an 8-hex run. Only
    # a name that IS a generated render id takes the tier.
    if _GENERATED_RENDER_ID.fullmatch(str(audio_id)):
        await require_consumer_credential(request)


def require_loopback(request: Request) -> None:
    """Reject any request whose `client.host` is not a loopback address.

    Use as a router-level dependency to protect every route on the router
    in one place:

        router = APIRouter(dependencies=[Depends(require_loopback)])

    Or as a per-route dependency for narrower scope:

        @router.post("/foo", dependencies=[Depends(require_loopback)])

    Returns None on success (FastAPI dependency convention). Raises 403
    on rejection — the response body is `{"detail": "loopback origin required"}`
    so existing tests for `/system/set-env` keep passing without modification.

    In server mode (Docker, see `_server_mode`) the loopback origin is
    unenforceable, so the gate can't require true loopback. It then applies the
    admin-credential rule instead:

    - No credential configured (no API key, no PIN) → read-only requests are
      open, matching the #261 Docker bootstrap flow. State-changing requests
      fail closed even if a route accidentally kept this legacy dependency.
    - A credential IS configured → the request must present the **API key**.
      This keeps the two-tier privilege model intact under server mode:
      ``OMNIVOICE_TRUSTED_NETWORKS`` is a *consumption* exemption
      (``is_local_host``) that bypasses the PIN / API-key middleware, and it must
      NEVER by itself unlock the admin surface (``/system/set-env`` — RCE-class —
      and ``/api/settings/*``). The 6-digit share PIN is a consumption credential
      too and does not gate admin, so a PIN-only deployment keeps admin
      loopback-only; remote admin requires the long API key. See
      docs/api-auth.md (#1213).
    """
    host = request.client.host if request.client else None
    # A loopback peer can be the in-process MCP bridge re-entering with its
    # original HTTP peer preserved (#4128). `check_admin` never grants admin
    # rights to such a caller on the strength of that address, and neither may
    # these guards.
    delegated = _is_delegated_caller(request)
    if is_loopback(host) and not delegated:
        return
    if _server_mode():
        method = str(getattr(request, "method", "GET")).upper()
        if method not in SAFE_HTTP_METHODS:
            # Defense in depth. Privileged routers should declare
            # ``require_admin`` directly, but a missed migration must not turn
            # into an unauthenticated Docker write primitive.
            check_admin(request)
            return
        if not _admin_credential_configured(request):
            return
        if (
            _delegated_presents_admin_credential(request)
            if delegated
            else _request_presents_admin_credential(request)
        ):
            return
    raise HTTPException(status_code=403, detail="loopback origin required")


def _admin_gate_403() -> None:
    """Raise the admin-gate 403 with a detail that states what would ACTUALLY
    satisfy the gate. The bundled UI routes any 403 whose detail mentions
    "admin api key" to the API-key login form (frontend ``client.ts``; the
    literal contract is locked by ``tests/test_auth_gate_detail_lockstep.py``),
    so the wording must not name a key where presenting one cannot help.

    The detail names the key only when the gate would accept one: server mode
    WITH an API key configured. Every other rejection — desktop mode (the
    credential checks in the callers only run under server mode) and a
    server-mode deployment with only a share PIN or nothing configured — keeps
    the plain loopback detail, because only loopback can use admin there.
    Naming the key in those cases would trap a LAN-share guest in a login
    form that can never succeed (#1213, #1525; PR #1569 review).
    """
    raise HTTPException(
        status_code=403,
        detail=(
            "loopback origin or admin API key required"
            if _server_mode() and remote_api_key()
            else "loopback origin required"
        ),
    )


async def require_admin(request: Request) -> None:
    """FastAPI dependency form of :func:`check_admin`.

    ``async`` on purpose: the check is pure in-memory work, and a sync
    dependency is dispatched through the shared worker pool, so every request
    on every admin router (including the one-per-second status polls) queued
    behind whatever blocked sync route had filled it (#2594 class).
    """
    check_admin(request)


_CONSUMER_GENERATION_ATTR = "_vs_consumer_generation"


def consumer_generation(endpoint):
    """Mark a mutating route as "run a generation", open to consumers.

    Routers guarded by :func:`require_consumer_reads_admin_writes` keep editing
    and deleting stored content admin-only. Routes that merely run a job
    (translate, dub, batch submit, convert, capture, ...) are what PIN-paired
    phones and consumer clients call, so they opt in individually here instead
    of weakening the router guard. Apply below the ``@router.<verb>`` line.
    """
    setattr(endpoint, _CONSUMER_GENERATION_ATTR, True)
    return endpoint


async def require_consumer_reads_admin_writes(request: Request) -> None:
    """Keep shared content readable and generation runnable; edits are admin.

    PIN-paired phones need metadata, saved audio and the ability to start
    generations on desktop too. Mutations of stored content (edit/delete/
    import) require admin unless the route is marked
    :func:`consumer_generation`. Lazy GET synthesis has its own media-action
    gate because it also writes state.
    """
    route = request.scope.get("route")
    endpoint = getattr(route, "endpoint", None)
    if request.method.upper() in SAFE_HTTP_METHODS or getattr(
        endpoint, _CONSUMER_GENERATION_ATTR, False
    ):
        require_consumer(request)
    else:
        check_admin(request)


def check_admin(request: Request) -> None:
    """Gate RCE/filesystem-capable admin routers.

    Desktop callers keep the loopback-only contract. Docker cannot reliably
    observe the host operator as loopback, so authenticated remote admin stays
    available there, but every state-changing request must present the long API
    key. An unconfigured server must never expose executable-path or filesystem
    settings to every client that can reach its published port.

    Read-only requests retain the bare-Docker bootstrap behaviour until an API
    key is configured. Share PINs and trusted CIDRs are consumption credentials;
    neither authorizes this gate.

    MCP re-entry preserves the original HTTP peer in-process, but HTTP callers
    or a separate HTTP backend can themselves use loopback. Requests without
    proven administrator credentials carry :data:`DELEGATED_CALLER_HEADER`
    so that address cannot confer implicit administrator rights (#4128).
    """
    host = request.client.host if request.client else None
    delegated = _is_delegated_caller(request)
    if is_loopback(host) and not delegated:
        return
    if _server_mode():
        method = str(getattr(request, "method", "GET")).upper()
        read_only = method in SAFE_HTTP_METHODS
        if read_only and not _admin_credential_configured(request):
            return
        if (
            _delegated_presents_admin_credential(request)
            if delegated
            else _request_presents_admin_credential(request)
        ):
            return
    _admin_gate_403()


def require_admin_action(request: Request) -> None:
    """Gate an administrative action even when its HTTP method is read-only.

    A small number of legacy GET endpoints have real side effects. For example,
    an engine health check may spawn a sidecar process. Such routes cannot use
    :func:`require_admin`'s bare-server discovery exception, and another
    website must not be able to trigger them with a link or an image.
    """
    reject_cross_site_get(request)
    host = request.client.host if request.client else None
    # A loopback peer can be the in-process MCP bridge re-entering with its
    # original HTTP peer preserved (#4128). `check_admin` never grants admin
    # rights to such a caller on the strength of that address, and neither may
    # these guards.
    delegated = _is_delegated_caller(request)
    if is_loopback(host) and not delegated:
        return
    if _server_mode() and (
        _delegated_presents_admin_credential(request, side_effectful_get=True)
        if delegated
        else _request_presents_admin_credential(request, side_effectful_get=True)
    ):
        return
    _admin_gate_403()


def require_admin_media_action(request: Request) -> None:
    """Admin gate for a side-effectful GET that a browser media element triggers.

    ``<audio>``/``<video>`` requests cannot carry the CSRF marker header, so
    :func:`require_admin_action` would refuse even a same-origin
    cookie-authenticated admin. This variant keeps the cross-site GET
    rejection and still requires a real admin credential from remote callers —
    a bare-server anonymous GET is refused exactly as before — while letting
    header API keys and same-origin admin sessions through.
    """
    reject_cross_site_get(request)
    host = request.client.host if request.client else None
    # A loopback peer can be the in-process MCP bridge re-entering with its
    # original HTTP peer preserved (#4128). `check_admin` never grants admin
    # rights to such a caller on the strength of that address, and neither may
    # these guards.
    delegated = _is_delegated_caller(request)
    if is_loopback(host) and not delegated:
        return
    if _server_mode() and presents_valid_credential(request):
        return
    _admin_gate_403()


async def require_admin_diagnostics(request: Request) -> None:
    """Admin gate for the runtime-log and crash-diagnostic family.

    :func:`check_admin` deliberately keeps *read-only* requests open in server
    mode while no credential is configured, so an operator can finish the bare
    Docker bootstrap. That exemption is about discovery, not about the runtime
    log: these routes return host paths, log contents, recent errors and crash
    records, and ``docs/install/docker.md`` already tells users that
    diagnostics require the administrator API key. This gate therefore keeps no
    bare-server read exemption.

    Shaped like :func:`require_admin_media_action` on purpose:
    ``/system/logs/stream`` is consumed by an ``EventSource``, which cannot
    attach the CSRF marker header, so genuine loopback passes and every other
    peer must present a valid credential (API key or admin session). A share PIN
    is a consumption credential and does not satisfy this.

    ``async`` for the same reason as :func:`require_admin`: the work is pure
    in-memory checks, and a sync dependency would be dispatched through the
    shared worker pool, where a saturated pool delays the log stream behind
    whatever blocked sync route filled it (#2594 class).
    """
    reject_cross_site_get(request)
    host = request.client.host if request.client else None
    # A loopback peer can be the in-process MCP bridge re-entering with its
    # original HTTP peer preserved (#4128). `check_admin` never grants admin
    # rights to such a caller on the strength of that address, and neither may
    # these guards.
    delegated = _is_delegated_caller(request)
    if is_loopback(host) and not delegated:
        return
    if _server_mode() and presents_valid_credential(request):
        return
    _admin_gate_403()


def require_desktop(request: Request) -> None:
    """Gate capabilities that may select or execute host filesystem paths.

    An API key authorizes remote administration, not access to the desktop
    shell's native file-picker boundary.  These capabilities therefore remain
    strictly loopback-only even when server mode is enabled.
    """
    host = request.client.host if request.client else None
    if _is_delegated_caller(request) or not is_loopback(host):
        raise HTTPException(status_code=403, detail="desktop origin required")


def require_local(request: Request) -> None:
    """Reject any request whose client.host is not loopback OR on a configured
    trusted network. The consumption-tier companion to :func:`require_loopback`:
    use on routes a trusted-network client (LAN/proxy) should reach without a PIN
    or API key — e.g. the dictation model/prefs endpoints that pair with the
    dictation WebSocket. Admin routes stay on :func:`require_admin`.

    In server mode this consumption gate is a no-op. Admin dependencies remain
    method-aware and independent from this exemption."""
    host = request.client.host if request.client else None
    if is_local_host(host):
        return
    if _server_mode():
        return
    raise HTTPException(status_code=403, detail="loopback origin required")


def require_native_access(request: Request) -> None:
    """Protect capabilities that read or write operator-chosen host paths.

    Docker server mode deliberately relaxes the ordinary admin gate because a
    bridge makes even local traffic appear remote. That exception is unsafe for
    native file pickers: a remote API caller must never probe or overwrite an
    arbitrary path on the backend host, even with the server API key.
    """
    host = request.client.host if request.client else None
    # The delegated marker only ever removes implicit trust, so a loopback peer
    # that is really the MCP bridge cannot borrow the desktop's filesystem access.
    if _is_delegated_caller(request) or not is_loopback(host):
        raise HTTPException(status_code=403, detail="native filesystem access requires loopback origin")


def ws_remote_authorized(websocket) -> bool:
    """Whether the canonical WS principal has a remote admin credential."""
    return principal_for(websocket).kind in {
        PrincipalKind.API_KEY,
        PrincipalKind.ADMIN_SESSION,
    }


async def require_ws_access(websocket) -> bool:
    """The shared admission check every WebSocket endpoint awaits before accept().

    Returns True when the handshake may be accepted; on refusal the socket is
    already closed with code 1008 (policy violation) and the caller returns.

    The share PIN never covers WebSockets (its gate is HTTP-only) and the API-key
    middleware is inert without ``OMNIVOICE_API_KEY``, so this protocol-level
    guard is what actually protects a stream — a browser on any page can reach
    loopback regardless of that page's own origin.

    Order matters, and neither step may be reordered:

    1. Cross-site rejection. If the handshake carries an ``Origin`` it must be
       this backend's own origin, the desktop renderer, or an entry in
       ``OMNIVOICE_ALLOWED_ORIGINS``. Native clients (no ``Origin``) and
       configured/same-origin browser UIs keep working (``core.csrf``).
    2. Loopback/trusted/credential check. Refuse anything not from
       127.0.0.1/::1/localhost or a configured trusted network, unless the
       handshake proves a remote credential. Wave 2.3 (remote backend): a
       non-loopback client presenting ``OMNIVOICE_API_KEY`` (bearer, session, or
       legacy query/cookie) is the thin-client dictation case — the mic lives on
       the user's machine, the GPU here — and is allowed through.

    Deliberately a plain function, not a ``Depends(...)``: FastAPI's WebSocket
    dependency injection differs across versions, and the check must run before
    ``accept()`` so a refusal is a close frame rather than an accepted socket.
    """
    origin = websocket.headers.get("origin")
    if origin and not origin_allowed(websocket):
        await websocket.close(code=1008, reason="browser origin not allowed")
        return False
    host = websocket.client.host if websocket.client else None
    if not is_local_host(host) and not ws_remote_authorized(websocket):
        await websocket.close(code=1008, reason="loopback origin required")
        return False
    return True
