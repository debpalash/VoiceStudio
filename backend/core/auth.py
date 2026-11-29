"""Canonical authentication identity for HTTP and WebSocket connections.

Transport parsing belongs here; authorization remains in FastAPI dependencies.
Each ASGI scope receives exactly one secret-free :class:`AuthPrincipal` so
middleware and route guards cannot disagree about credential precedence.
"""

from __future__ import annotations

import ipaddress
import importlib
import os
import secrets
from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum

from services.admin_sessions import (
    AdminSessionStore,
)


_AUTH_STATE_KEY = "auth_principal"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "::1", "localhost"})

# Remote MCP callers must not borrow a separate HTTP backend's socket peer.
# This marker only removes implicit network consumption, never grants trust.
DELEGATED_CONSUMER_HEADER = "x-omnivoice-delegated-consumer"

CONSUME_CAPABILITIES = frozenset({"consume"})
ADMIN_CAPABILITIES = frozenset({"consume", "admin"})
LOOPBACK_CAPABILITIES = frozenset({"consume", "admin", "native"})


class PrincipalKind(str, Enum):
    ANONYMOUS = "anonymous"
    LOOPBACK = "loopback"
    TRUSTED_NETWORK = "trusted_network"
    PIN = "pin"
    API_KEY = "api_key"
    ADMIN_SESSION = "admin_session"


class CredentialTransport(str, Enum):
    NONE = "none"
    HEADER = "header"
    QUERY = "query"
    COOKIE = "cookie"
    LEGACY_COOKIE = "legacy_cookie"
    WS_TICKET = "ws_ticket"


@dataclass(frozen=True)
class AuthPrincipal:
    kind: PrincipalKind
    capabilities: frozenset[str]
    credential_id: str | None = None
    transport: CredentialTransport = CredentialTransport.NONE

    def allows(self, capability: str) -> bool:
        return capability in self.capabilities


@dataclass(frozen=True)
class _CredentialCandidate:
    value: str = field(repr=False)
    transport: CredentialTransport
    allow_master: bool = False
    allow_session: bool = False
    allow_ticket: bool = False


def remote_api_key() -> str | None:
    """Normalized remote operator key, read dynamically for rotation support."""
    return os.environ.get("OMNIVOICE_API_KEY", "").strip() or None


def credential_matches(supplied: str | None, configured: str | None) -> bool:
    """Constant-time credential comparison that accepts the full Unicode range."""
    if not supplied or not configured:
        return False
    return secrets.compare_digest(
        supplied.encode("utf-8", errors="surrogatepass"),
        configured.encode("utf-8", errors="surrogatepass"),
    )


def _active_admin_session_store() -> AdminSessionStore:
    """Resolve mutable process state at call time so app reloads cannot split it."""
    module = importlib.import_module("services.admin_sessions")
    return module.admin_session_store


def _trusted_networks() -> tuple[ipaddress.IPv4Network | ipaddress.IPv6Network, ...]:
    networks = []
    for value in os.environ.get("OMNIVOICE_TRUSTED_NETWORKS", "").split(","):
        value = value.strip()
        if not value:
            continue
        try:
            networks.append(ipaddress.ip_network(value, strict=False))
        except ValueError:
            # Invalid configuration never makes the gate fail open or wedge the
            # backend. It simply contributes no trusted range.
            continue
    return tuple(networks)


def is_loopback(host: str | None) -> bool:
    return host in _LOOPBACK_HOSTS


# Docker opt-in (#3003): the host's own browser reaches a published port
# through Docker's proxy, so it arrives from the container's default gateway
# (the bridge gateway, e.g. 172.17.0.1), never from 127.0.0.1. With this set,
# requests from exactly that address skip the share PIN, and nothing more.
TRUST_HOST_LOOPBACK_ENV = "OMNIVOICE_TRUST_HOST_LOOPBACK"
_TRUTHY = frozenset({"1", "true", "yes", "on"})
_PROC_ROUTE_V4 = "/proc/net/route"
_PROC_ROUTE_V6 = "/proc/net/ipv6_route"


def _env_truthy(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in _TRUTHY


def _default_gateways() -> frozenset[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    """The kernel's default-route gateways, read from /proc (Linux only).

    Read on every call so a container moved to another network is never
    matched against a stale address. Any read or parse failure yields no
    gateway, so the opt-in fails closed.
    """
    gateways: set[ipaddress.IPv4Address | ipaddress.IPv6Address] = set()
    try:
        with open(_PROC_ROUTE_V4, encoding="ascii") as handle:
            next(handle, None)  # header
            for line in handle:
                fields = line.split()
                if len(fields) < 4 or fields[1] != "00000000":
                    continue
                if not int(fields[3], 16) & 0x2:  # RTF_GATEWAY
                    continue
                packed = int(fields[2], 16).to_bytes(4, "little")
                address = ipaddress.IPv4Address(packed)
                if not address.is_unspecified:
                    gateways.add(address)
    except (OSError, ValueError):
        pass
    try:
        with open(_PROC_ROUTE_V6, encoding="ascii") as handle:
            for line in handle:
                fields = line.split()
                if len(fields) < 10 or fields[0] != "0" * 32 or fields[1] != "00":
                    continue
                address = ipaddress.IPv6Address(int(fields[4], 16))
                if not address.is_unspecified:
                    gateways.add(address)
    except (OSError, ValueError):
        pass
    return frozenset(gateways)


def _arrived_on_share_listener(connection) -> bool:
    """Whether the request came in on the LAN-share listener, not the main port."""
    scope = getattr(connection, "scope", None)
    server = scope.get("server") if isinstance(scope, dict) else None
    if not server or len(server) < 2:
        return False
    app = getattr(connection, "app", None)
    if app is None and isinstance(scope, dict):
        app = scope.get("app")
    state = getattr(app, "state", None) if app is not None else None
    share = getattr(state, "network_share", None) if state is not None else None
    share_port = getattr(share, "share_port", None) if share is not None else None
    return share_port is not None and server[1] == share_port


def is_trusted_host_loopback(connection) -> bool:
    """Whether a request is the Docker host's own traffic and may skip the PIN.

    Off unless both the Docker image's ``OMNIVOICE_SERVER_MODE`` and the
    explicit ``OMNIVOICE_TRUST_HOST_LOOPBACK`` opt-in are set. The client must
    then be exactly the container's default gateway as seen on the socket
    (``scope["client"]``); forwarded headers are never read here, and Uvicorn
    only rewrites the client from them for peers in ``FORWARDED_ALLOW_IPS``.
    Requests on the LAN-share listener never qualify, because Docker Desktop
    presents every published-port client from the same gateway address.
    """
    if not (_env_truthy("OMNIVOICE_SERVER_MODE") and _env_truthy(TRUST_HOST_LOOPBACK_ENV)):
        return False
    host = _client_host(connection)
    try:
        address = ipaddress.ip_address(host)
    except (TypeError, ValueError):
        return False
    if getattr(address, "ipv4_mapped", None):
        address = address.ipv4_mapped
    if address not in _default_gateways():
        return False
    return not _arrived_on_share_listener(connection)


def is_local_host(host: str | None) -> bool:
    if is_loopback(host):
        return True
    try:
        address = ipaddress.ip_address(host)
    except (TypeError, ValueError):
        return False
    if getattr(address, "ipv4_mapped", None):
        address = address.ipv4_mapped
    return any(address in network for network in _trusted_networks())


def _mapping_get(mapping: Mapping[str, str] | object, name: str) -> str:
    if not mapping:
        return ""
    getter = getattr(mapping, "get", None)
    if callable(getter):
        value = getter(name, "")
        if value:
            return str(value)
    # Real Starlette Headers are case-insensitive. This small fallback keeps
    # minimal request stubs and non-Starlette callers correct too.
    items = getattr(mapping, "items", None)
    if callable(items):
        for key, value in items():
            if str(key).lower() == name.lower():
                return str(value or "")
    return ""


def _scope_type(connection) -> str:
    scope = getattr(connection, "scope", None)
    return str(scope.get("type", "http")) if isinstance(scope, dict) else "http"


def _path(connection) -> str:
    scope = getattr(connection, "scope", None)
    if isinstance(scope, dict):
        return str(scope.get("path", ""))
    return str(getattr(connection, "url", "") or "")


def _canonical_websocket_path(connection) -> str:
    """Remove only the ASGI-configured deployment prefix from a WS path."""
    path = _path(connection)
    scope = getattr(connection, "scope", None)
    if not isinstance(scope, dict):
        return path
    root_path = str(scope.get("root_path", "") or "").rstrip("/")
    if not root_path or root_path == "/":
        return path
    root_path = "/" + root_path.lstrip("/")
    if path.startswith(root_path + "/"):
        return path[len(root_path) :]
    return path


def _client_host(connection) -> str | None:
    client = getattr(connection, "client", None)
    if client is not None:
        return getattr(client, "host", None)
    scope = getattr(connection, "scope", None)
    if isinstance(scope, dict) and scope.get("client"):
        return scope["client"][0]
    return None


def _credential_candidate(connection) -> _CredentialCandidate | None:
    query = getattr(connection, "query_params", None) or {}
    cookies = getattr(connection, "cookies", None) or {}

    raw_authorization = authorization_header(connection)
    authorization = raw_authorization.strip()
    if raw_authorization.lower().startswith("bearer "):
        value = raw_authorization[7:].strip()
        if value:
            return _CredentialCandidate(
                value=value,
                transport=CredentialTransport.HEADER,
                allow_master=True,
                allow_session=True,
            )
        # Preserve the legacy normalization contract: ``Bearer`` followed
        # only by whitespace is equivalent to an empty credential channel.
    elif authorization:
        # Any non-empty explicit Authorization value is authoritative, even
        # when its scheme is unsupported or its Bearer payload is missing.
        # It must never fall through to a stale ambient cookie.
        return _CredentialCandidate(
            value=authorization,
            transport=CredentialTransport.HEADER,
        )

    xi_key = elevenlabs_key_header(connection)
    if xi_key:
        # ElevenLabs SDKs send the key as ``xi-api-key``. An explicit header
        # like Bearer (no cookie, so no CSRF exposure), honoured only on the
        # ElevenLabs-compatible routes.
        return _CredentialCandidate(
            value=xi_key,
            transport=CredentialTransport.HEADER,
            allow_master=True,
            allow_session=True,
        )

    if _scope_type(connection) == "websocket":
        ticket = _mapping_get(query, "ws_ticket").strip()
        if ticket:
            return _CredentialCandidate(
                value=ticket,
                transport=CredentialTransport.WS_TICKET,
                allow_ticket=True,
            )

    query_key = _mapping_get(query, "api_key").strip()
    if query_key:
        return _CredentialCandidate(
            value=query_key,
            transport=CredentialTransport.QUERY,
            allow_master=True,
        )

    session = _mapping_get(cookies, "ov_session").strip()
    if session:
        return _CredentialCandidate(
            value=session,
            transport=CredentialTransport.COOKIE,
            allow_session=True,
        )

    legacy_key = _mapping_get(cookies, "ov_key").strip()
    if legacy_key:
        return _CredentialCandidate(
            value=legacy_key,
            transport=CredentialTransport.LEGACY_COOKIE,
            allow_master=True,
        )
    return None


def presented_api_key(connection) -> str:
    """Compatibility extractor for the durable API-key transports only."""
    candidate = _credential_candidate(connection)
    if candidate is None or not candidate.allow_master:
        return ""
    return candidate.value


#: Routes where ``xi-api-key`` counts as a credential (api.routers.elevenlabs_compat).
ELEVENLABS_PATH_PREFIX = "/elevenlabs/"


def elevenlabs_key_header(connection) -> str:
    """The ``xi-api-key`` value on an ElevenLabs-compatible route, else ``""``."""
    if not _path(connection).startswith(ELEVENLABS_PATH_PREFIX):
        return ""
    headers = getattr(connection, "headers", None) or {}
    return _mapping_get(headers, "xi-api-key").strip()


def authorization_header(connection) -> str:
    headers = getattr(connection, "headers", None) or {}
    return _mapping_get(headers, "authorization")


def authorization_credential_present(connection) -> bool:
    """Whether Authorization contains an authoritative credential channel.

    This deliberately mirrors :func:`_credential_candidate`: whitespace and
    ``Bearer`` followed only by spaces are empty channels that may fall back to
    legacy migration state. Unsupported schemes and ``Bearer`` without the
    required separating space remain explicit invalid credentials.
    """
    authorization = authorization_header(connection)
    if authorization.lower().startswith("bearer ") and not authorization[7:].strip():
        return False
    return bool(authorization.strip())


def bearer_header_value(connection) -> str:
    authorization = authorization_header(connection)
    if not authorization.lower().startswith("bearer "):
        return ""
    return authorization[7:].strip()


def legacy_master_cookie_valid(connection) -> bool:
    configured = remote_api_key()
    cookies = getattr(connection, "cookies", None) or {}
    supplied = _mapping_get(cookies, "ov_key").strip()
    return credential_matches(supplied, configured)


def master_header_valid(connection) -> bool:
    configured = remote_api_key()
    supplied = bearer_header_value(connection)
    return credential_matches(supplied, configured)


def _configured_pin(connection) -> str | None:
    app = getattr(connection, "app", None)
    state = getattr(app, "state", None) if app is not None else None
    network_share = getattr(state, "network_share", None) if state is not None else None
    pin = getattr(network_share, "pin", None) if network_share is not None else None
    return str(pin) if pin else None


def _valid_pin(connection) -> bool:
    configured = _configured_pin(connection)
    if not configured:
        return False
    headers = getattr(connection, "headers", None) or {}
    query = getattr(connection, "query_params", None) or {}
    cookies = getattr(connection, "cookies", None) or {}
    supplied = (
        _mapping_get(headers, "x-omnivoice-pin").strip()
        or _mapping_get(query, "pin").strip()
        or _mapping_get(cookies, "ov_pin").strip()
    )
    return credential_matches(supplied, configured)


def _attached_principal(connection) -> AuthPrincipal | None:
    scope = getattr(connection, "scope", None)
    if not isinstance(scope, dict):
        return None
    state = scope.get("state")
    if isinstance(state, dict):
        principal = state.get(_AUTH_STATE_KEY)
        return principal if isinstance(principal, AuthPrincipal) else None
    return None


def _attach_principal(connection, principal: AuthPrincipal) -> AuthPrincipal:
    scope = getattr(connection, "scope", None)
    if isinstance(scope, dict):
        state = scope.setdefault("state", {})
        if isinstance(state, dict):
            state[_AUTH_STATE_KEY] = principal
    return principal


def _candidate_principal(
    connection,
    candidate: _CredentialCandidate,
    configured_key: str | None,
    store: AdminSessionStore,
) -> AuthPrincipal | None:
    """The principal a presented credential proves, or None if it is invalid.

    A WebSocket ticket is single-use: validating one consumes it.
    """
    principal: AuthPrincipal | None = None
    if (
        candidate.allow_master
        and credential_matches(candidate.value, configured_key)
    ):
        principal = AuthPrincipal(
            PrincipalKind.API_KEY,
            ADMIN_CAPABILITIES,
            credential_id="api-key",
            transport=candidate.transport,
        )
    elif candidate.allow_session:
        session = store.resolve(candidate.value, configured_key)
        if session is not None:
            principal = AuthPrincipal(
                PrincipalKind.ADMIN_SESSION,
                session.capabilities,
                credential_id=session.credential_id,
                transport=candidate.transport,
            )
    elif candidate.allow_ticket:
        session = store.consume_ws_ticket(
            candidate.value,
            _canonical_websocket_path(connection),
            configured_key,
        )
        if session is not None:
            principal = AuthPrincipal(
                PrincipalKind.ADMIN_SESSION,
                session.capabilities,
                credential_id=session.credential_id,
                transport=candidate.transport,
            )
    return principal


def is_delegated_consumer(connection) -> bool:
    """Whether network trust belongs to an MCP bridge, not its caller."""
    headers = getattr(connection, "headers", None) or {}
    return _mapping_get(headers, DELEGATED_CONSUMER_HEADER).strip().lower() in _TRUTHY


def resolve_principal(
    connection,
    *,
    store: AdminSessionStore | None = None,
) -> AuthPrincipal:
    """Resolve and attach the single authentication decision for one scope."""
    attached = _attached_principal(connection)
    if attached is not None:
        return attached
    if store is None:
        store = _active_admin_session_store()

    host = _client_host(connection)
    delegated_consumer = is_delegated_consumer(connection)
    if is_loopback(host) and not delegated_consumer:
        return _attach_principal(
            connection,
            AuthPrincipal(PrincipalKind.LOOPBACK, LOOPBACK_CAPABILITIES),
        )

    candidate = _credential_candidate(connection)
    configured_key = remote_api_key()
    if candidate is not None:
        principal = _candidate_principal(connection, candidate, configured_key, store)
        if principal is not None:
            return _attach_principal(connection, principal)
        # An explicit, non-empty credential is authoritative. Do not silently
        # fall back to network or PIN trust after an invalid higher-priority
        # credential was presented.
        return _attach_principal(
            connection,
            AuthPrincipal(
                PrincipalKind.ANONYMOUS,
                frozenset(),
                transport=candidate.transport,
            ),
        )

    if is_local_host(host) and not delegated_consumer:
        return _attach_principal(
            connection,
            AuthPrincipal(PrincipalKind.TRUSTED_NETWORK, CONSUME_CAPABILITIES),
        )
    if _valid_pin(connection) or (
        not delegated_consumer
        and _configured_pin(connection) and is_trusted_host_loopback(connection)
    ):
        # The host opt-in stands in for the PIN only: it grants the PIN's
        # consumption rights, never the API-key or admin tier.
        return _attach_principal(
            connection,
            AuthPrincipal(
                PrincipalKind.PIN,
                CONSUME_CAPABILITIES,
                transport=CredentialTransport.HEADER,
            ),
        )
    return _attach_principal(
        connection,
        AuthPrincipal(PrincipalKind.ANONYMOUS, frozenset()),
    )


def credential_principal(
    connection,
    *,
    store: AdminSessionStore | None = None,
) -> AuthPrincipal | None:
    """Validate the selected credential independently of peer/attached trust.

    Delegated loopback callers need both credential capability and transport
    (for cookie CSRF checks), without inheriting a LOOPBACK principal. This
    preserves canonical precedence and query-master-only semantics. A WebSocket
    ticket is consumed here, so call at most once per handshake.
    """
    if store is None:
        store = _active_admin_session_store()
    candidate = _credential_candidate(connection)
    if candidate is not None:
        return _candidate_principal(connection, candidate, remote_api_key(), store)
    return None


def presents_valid_credential(connection, *, store: AdminSessionStore | None = None) -> bool:
    """Whether an explicit API key/session/ticket proves authority, not a PIN.

    Independent of network position. Callers authorizing cookie-authenticated
    mutations must also check CSRF; credential_principal exposes the selected
    transport without changing or reusing an attached loopback principal.
    """
    return credential_principal(connection, store=store) is not None


def principal_for(
    connection,
    *,
    store: AdminSessionStore | None = None,
) -> AuthPrincipal:
    return _attached_principal(connection) or resolve_principal(connection, store=store)


def describe_principal(principal: AuthPrincipal) -> dict[str, object]:
    """A content-free description of one resolved principal.

    Reports the tier a caller already holds -- kind, capabilities, how the
    credential arrived and (for an admin session) the store's opaque
    credential id. It never carries a token, a PIN or an API key, so it is
    safe to answer any tier, including anonymous.
    """
    described: dict[str, object] = {
        "kind": principal.kind.value,
        "capabilities": sorted(principal.capabilities),
        "transport": principal.transport.value,
    }
    if principal.credential_id:
        described["credential_id"] = principal.credential_id
    return described
