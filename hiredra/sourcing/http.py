"""Shared HTTP layer for the sourcing providers -- port of career-ops _http.mjs.

One client, held on the FetchContext, that every provider calls. It owns the
reliability machinery so providers stay tiny:

* retry + exponential-jitter backoff on transient failure (timeout, connection
  error, 500 / 502 / 504);
* cooldown-and-skip on a block (429 / 403 / 406 / 503, or a bot-challenge page):
  the offending host is parked for a while and every later request to it raises
  ``Blocked`` immediately -- never a retry storm (docs/sourcing.md sec. 5);
* a proxy knob, wired but OFF by default (docs/decisions.md #20).

A block is always an exception, never an empty result, so the caller can tell
"blocked" from "no jobs today" (docs/sourcing.md sec. 5).

Synchronous by design: parallelism across providers, if ever needed, is the
orchestrator's concern (sub-slice 8), not this layer's.
"""

from __future__ import annotations

import datetime as _dt
import ipaddress
import logging
import re
import socket
import threading
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from email.utils import parsedate_to_datetime
from typing import Any
from urllib.parse import urljoin, urlsplit

import httpcore
import httpx
from tenacity import (
    Retrying,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential_jitter,
)

log = logging.getLogger("hiredra.sourcing.http")

#: Who we are, so a site owner can see it and reach us (D4.2). The repository is private, so the link is the owner's.
_DEFAULT_UA = "Hiredra/0.1 (+https://github.com/brindeshwar)"
#: The browser string every request sent before D4.2. Kept only for the hosts a trial run found refusing our own name
#: (owner, 2026-11-01: "try our best to get accepted via our name"); each is in ``BROWSER_UA_HOSTS`` with its evidence.
BROWSER_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"
)
#: Host suffixes that refused ``_DEFAULT_UA`` in a trial run and answered ``BROWSER_UA`` in earlier runs.
BROWSER_UA_HOSTS: frozenset[str] = frozenset()

# "The board is blocking us" -- cool the host down, never retry.
_BLOCK_STATUSES = frozenset({403, 406, 429, 503})
# Transient server errors -- safe to retry a few times.
_TRANSIENT_STATUSES = frozenset({500, 502, 504})


@dataclass(frozen=True, slots=True)
class HttpConfig:
    """Tuning knobs. Defaults are starting points, tuned by experiment (sec. 4)."""

    timeout: float = 15.0  # per-request seconds
    attempts: int = 3  # total tries (1 + 2 retries) on transient failure
    backoff_base: float = 1.0  # exponential-with-jitter: ~1s, 2s, 4s
    backoff_max: float = 30.0
    cooldown_seconds: float = 900.0  # host cooldown after a block (15 min)
    max_cooldown: float = 3600.0  # clamp for a hostile Retry-After
    user_agent: str = _DEFAULT_UA  # identifiable (D4.2), not anti-bot evasion (decisions.md #21)
    browser_ua_hosts: frozenset[str] = BROWSER_UA_HOSTS  # these hosts get BROWSER_UA instead
    proxy: str | None = None  # OFF by default (decisions.md #20)
    follow_redirects: bool = False  # SSRF-safe default; providers opt in per-request
    sniff_challenges: bool = True  # narrow body-pattern bot-challenge detection
    per_host: int = 2  # requests in flight to one host at once, across all workers (D4.2)
    host_limits: Mapping[str, int] = field(default_factory=dict, hash=False)  # per-host overrides of per_host


# ── exceptions ──────────────────────────────────────────────────────────────
class FetchError(Exception):
    """Base for anything this layer raises. Orchestrator contract: log and skip."""

    def __init__(self, message: str, *, url: str | None = None) -> None:
        super().__init__(message)
        self.url = url


class HTTPError(FetchError):
    """A non-retryable HTTP response: 4xx, or a redirect we will not follow (``location``: where it points)."""

    def __init__(self, message: str, *, status: int, url: str | None = None, location: str | None = None) -> None:
        super().__init__(message, url=url)
        self.status = status
        self.location = location


class TransientError(FetchError):
    """Timeout / connection error / 5xx that survived every retry attempt."""


class Blocked(FetchError):
    """The board is blocking us (status code or challenge page).

    Also raised -- with no network call -- for a request to a host that is
    still in cooldown from an earlier block.
    """

    def __init__(
        self,
        message: str,
        *,
        cooldown_key: str,
        until: float,
        retry_after: float | None = None,
        url: str | None = None,
        challenge: bool = False,
    ) -> None:
        super().__init__(message, url=url)
        self.cooldown_key = cooldown_key
        self.until = until
        self.retry_after = retry_after
        #: The refusal is a bot challenge (Cloudflare's ``cf-mitigated: challenge``, or a challenge page), aimed at
        #: our client rather than at one host's rate: a provider whose tenants share one edge parks them all.
        self.challenge = challenge


# ── challenge detection ─────────────────────────────────────────────────────
# Deliberately narrow. Every pattern is HTML markup or a JS-loader string that
# CANNOT occur in a well-formed JSON / XML API response, and _looks_like_challenge
# additionally refuses to sniff anything whose content-type isn't HTML/plain.
# A working ATS API can therefore never trip this. A missed challenge is cheaper
# than a false "blocked" on a live board (ATS APIs don't serve challenge pages).
_CHALLENGE_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"<title>\s*just a moment\.\.\.\s*</title>", re.I),  # Cloudflare
    re.compile(r"attention required!\s*\|\s*cloudflare", re.I),
    re.compile(r"cf-browser-verification|_cf_chl_opt|/cdn-cgi/challenge-platform/", re.I),
    re.compile(r"checking your browser before accessing", re.I),
    re.compile(r"<title>\s*you are being rate limited\s*</title>", re.I),
    re.compile(r"geo\.captcha-delivery\.com|captcha-delivery\.com/captcha", re.I),  # DataDome
    re.compile(r"<title>[^<]*(?:access denied|bot verification)[^<]*</title>", re.I),
    re.compile(r'<script[^>]+src="[^"]*hcaptcha\.com/(?:1/)?api\.js', re.I),
    re.compile(r'<div[^>]+class="g-recaptcha"', re.I),
)
_SNIFF_BYTES = 8192


def _looks_like_challenge(resp: httpx.Response) -> bool:
    ctype = resp.headers.get("content-type", "").lower()
    if "json" in ctype or "xml" in ctype:
        return False  # structured API responses are NEVER sniffed
    if ctype and not ctype.startswith(("text/html", "text/plain", "application/xhtml")):
        return False
    body = resp.text[:_SNIFF_BYTES]
    return any(p.search(body) for p in _CHALLENGE_PATTERNS)


def _parse_retry_after(value: str | None) -> float | None:
    """Retry-After header -> seconds from now, or None. Never negative."""
    if not value:
        return None
    value = value.strip()
    if value.isdigit():
        return float(value)
    try:
        when = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        return None
    if when is None:
        return None
    if when.tzinfo is None:
        when = when.replace(tzinfo=_dt.timezone.utc)
    delta = (when - _dt.datetime.now(_dt.timezone.utc)).total_seconds()
    return max(0.0, delta)


# ── cooldown registry ──────────────────────────────────────────────────────
class CooldownRegistry:
    """Tracks ``{cooldown_key: until}``. Thread-safe.

    Clock is **wall-clock epoch seconds** (``time.time``), not monotonic:
    ``until`` is persisted across processes (the ``cooldowns`` table), and
    monotonic time is meaningless across a restart. Injectable for tests.

    ``on_trip`` (default ``None``) is a ``(key, until, reason) -> None`` callback
    fired after each ``trip`` (outside the lock) — the orchestrator wires it to
    write the cooldown through to the database so a crash doesn't lose it.
    """

    def __init__(self, now: Callable[[], float] | None = None) -> None:
        self._now = now if now is not None else time.time
        self._until: dict[str, float] = {}
        self._lock = threading.Lock()
        self.on_trip: Callable[[str, float, str | None], None] | None = None

    def check(self, key: str, *, url: str | None = None) -> None:
        with self._lock:
            until = self._until.get(key)
            if until is None:
                return
            remaining = until - self._now()
            if remaining <= 0:
                del self._until[key]
                return
        raise Blocked(
            f"{key} is in cooldown for another {remaining:.0f}s",
            cooldown_key=key,
            until=until,
            url=url,
        )

    def now(self) -> float:
        """The registry's clock (wall-clock epoch seconds unless injected)."""
        return self._now()

    def trip(self, key: str, seconds: float, *, reason: str | None = None) -> float:
        """Park ``key``. Extends an existing cooldown, never shortens it."""
        with self._lock:
            until = max(self._now() + seconds, self._until.get(key, 0.0))
            self._until[key] = until
        if self.on_trip is not None:
            self.on_trip(key, until, reason)  # outside the lock — may do I/O
        return until

    def load(self, entries: Mapping[str, float]) -> None:
        """Merge persisted cooldowns in (non-expired only). Never shortens."""
        with self._lock:
            now = self._now()
            for key, until in entries.items():
                if until > now:
                    self._until[key] = max(until, self._until.get(key, 0.0))

    def clear(self, key: str | None = None) -> None:
        with self._lock:
            if key is None:
                self._until.clear()
            else:
                self._until.pop(key, None)

    def active(self) -> dict[str, float]:
        with self._lock:
            now = self._now()
            return {k: v for k, v in self._until.items() if v > now}


# ── the client ─────────────────────────────────────────────────────────────
# ── SSRF guard (decisions D4.4) ────────────────────────────────────────────
# Every connection is checked AFTER DNS resolution, at connect time, and goes to the checked address: a
# public hostname that resolves to a private one is refused, and there is no gap for a second (rebinding)
# lookup to slip through. Ported from freehire's platform/safehttp GuardedDialer (MIT). Matters once URLs
# come from job data (company-hosted apply forms, posting pages), not only from the three ATS APIs.
class NonPublicAddress(FetchError):
    """The host resolves to a loopback, private, link-local, reserved or otherwise non-public address."""


def _public(ip: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    # is_global already excludes CGNAT, TEST-NETs, 198.18/15, 240/4 and IPv4-mapped IPv6; not multicast
    return ip.is_global and not ip.is_multicast


class _PublicOnlyBackend(httpcore.NetworkBackend):
    def __init__(self) -> None:
        self._inner = httpcore.SyncBackend()

    def connect_tcp(self, host, port, timeout=None, local_address=None, socket_options=None):  # noqa: ANN001
        try:
            infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
        except socket.gaierror as err:
            raise httpcore.ConnectError(str(err)) from err
        ips = [ipaddress.ip_address(info[4][0].split("%")[0]) for info in infos]
        if not ips or not all(_public(ip) for ip in ips):
            raise NonPublicAddress(f"{host} resolves to a non-public address ({', '.join(map(str, ips))})")
        last: Exception | None = None
        for ip in dict.fromkeys(ips):  # every checked address in turn, as a plain connect would
            try:
                return self._inner.connect_tcp(str(ip), port, timeout, local_address, socket_options)
            except (httpcore.ConnectError, httpcore.ConnectTimeout) as err:
                last = err
        raise last  # type: ignore[misc]

    def connect_unix_socket(self, path, timeout=None, socket_options=None):  # noqa: ANN001
        raise NonPublicAddress("unix sockets are not fetched")

    def sleep(self, seconds: float) -> None:
        self._inner.sleep(seconds)


def _public_only_transport() -> httpx.HTTPTransport:
    transport = httpx.HTTPTransport()
    transport._pool._network_backend = _PublicOnlyBackend()  # httpx has no public hook; a test pins this
    return transport


class HttpClient:
    """The shared client. ``ctx.http.get_json(url)`` etc. from every provider."""

    def __init__(
        self,
        config: HttpConfig | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], Any] | None = None,
        now: Callable[[], float] | None = None,
    ) -> None:
        self.config = config or HttpConfig()
        self._sleep = sleep if sleep is not None else time.sleep
        self.cooldowns = CooldownRegistry(now)  # None → time.time (wall-clock epoch)
        self._slots: dict[str, threading.BoundedSemaphore] = {}
        self._slots_lock = threading.Lock()

        kwargs: dict[str, Any] = {
            "timeout": self.config.timeout,
            # gzip/deflate only: httpx 0.28 offers zstd whenever zstandard is installed (langsmith pulls it in), and
            # its decoder fails on zstandard 0.25 -- every Amazon search page was a DecodingError (2026-11-02).
            "headers": {"User-Agent": self.config.user_agent, "Accept-Encoding": "gzip, deflate"},
            "follow_redirects": False,  # per-request opt-in only
        }
        if transport is not None:
            kwargs["transport"] = transport
        elif self.config.proxy:
            kwargs["proxy"] = self.config.proxy  # the guard is not applied through a proxy (OFF by default)
        else:
            kwargs["transport"] = _public_only_transport()
        self._client = httpx.Client(**kwargs)

    # context manager ------------------------------------------------------
    def __enter__(self) -> HttpClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    # public -------------------------------------------------------------
    def request(
        self,
        method: str,
        url: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        json: Any = None,
        cooldown_key: str | None = None,
        follow_redirects: bool | None = None,
        timeout: float | None = None,
    ) -> httpx.Response:
        """Guarded + retried request. Raises a ``FetchError`` subclass on failure.

        ``timeout`` overrides ``HttpConfig.timeout`` for this one request (Ashby
        needs a longer one). Left ``None``, the config default applies.
        """
        key = cooldown_key or urlsplit(url).netloc or url
        follow = self.config.follow_redirects if follow_redirects is None else follow_redirects

        self.cooldowns.check(key, url=url)

        host = (urlsplit(url).hostname or "").lower()
        if any(host == h or host.endswith("." + h) for h in self.config.browser_ua_hosts):
            headers = {"User-Agent": BROWSER_UA, **(headers or {})}

        req_kwargs: dict[str, Any] = {
            "params": params,
            "headers": headers,
            "json": json,
            "follow_redirects": follow,
        }
        if timeout is not None:
            req_kwargs["timeout"] = timeout

        def _attempt() -> httpx.Response:
            try:
                with self._slot(host):  # held for the request only, never across a retry's wait
                    resp = self._client.request(method, url, **req_kwargs)
            except httpx.TransportError as err:
                raise TransientError(f"{method} {url}: {type(err).__name__}", url=url) from err
            except httpx.RequestError as err:
                raise FetchError(f"{method} {url}: {type(err).__name__}", url=url) from err
            return self._guard(resp, key=key, url=url, follow=follow)

        retrying = Retrying(
            stop=stop_after_attempt(self.config.attempts),
            wait=wait_exponential_jitter(initial=self.config.backoff_base, max=self.config.backoff_max),
            retry=retry_if_exception_type(TransientError),
            sleep=self._sleep,
            reraise=True,
        )
        return retrying(_attempt)

    def get_json(self, url: str, **kw: Any) -> Any:
        return self._as_json(self.request("GET", url, **kw), url)

    def get_text(self, url: str, **kw: Any) -> str:
        return self.request("GET", url, **kw).text

    # internals ---------------------------------------------------------
    def _slot(self, host: str) -> threading.BoundedSemaphore:
        """The host's request slots (D4.2): ``per_host`` at once, or its ``host_limits`` entry, shared by every
        thread using this client, so a pool of workers never puts more than that on one host. An entry for a parent
        domain (``eightfold.ai``) is ONE set of slots for every host under it: a platform that rate-limits an IP
        across all its tenants (measured 2026-11-03: Eightfold answered 429/503 to 14 of 30 tenants read 8 at once)
        is paced as one site."""
        key = self.slot_key(host)
        with self._slots_lock:
            slot = self._slots.get(key)
            if slot is None:
                slot = threading.BoundedSemaphore(self.slot_cap(key))
                self._slots[key] = slot
            return slot

    def slot_key(self, host: str) -> str:
        """The key of the slots a request to ``host`` takes: a ``host_limits`` parent domain it falls under, else the
        host itself. The belt reads it so it never hands a worker a task whose host is full."""
        host = (host or "").lower()
        return next((d for d in self.config.host_limits if host == d or host.endswith("." + d)), host)

    def slot_cap(self, key: str) -> int:
        """How many requests the slots under ``key`` (from ``slot_key``) allow at once."""
        return max(1, self.config.host_limits.get(key, self.config.per_host))

    @staticmethod
    def _as_json(resp: httpx.Response, url: str) -> Any:
        try:
            return resp.json()
        except ValueError as err:
            raise FetchError(f"{url}: response is not valid JSON", url=url) from err

    def _cooldown_len(self, retry_after: float | None) -> float:
        if retry_after is not None:
            return max(
                self.config.backoff_base,
                min(retry_after, self.config.max_cooldown),
            )
        return self.config.cooldown_seconds

    def _guard(self, resp: httpx.Response, *, key: str, url: str, follow: bool) -> httpx.Response:
        status = resp.status_code

        if status in _BLOCK_STATUSES:
            retry_after = _parse_retry_after(resp.headers.get("retry-after"))
            seconds = self._cooldown_len(retry_after)
            challenge = resp.headers.get("cf-mitigated", "").lower() == "challenge"  # Cloudflare names it so
            until = self.cooldowns.trip(key, seconds, reason=f"HTTP {status}" + (" challenge" if challenge else ""))
            log.warning("http: %s blocked (HTTP %d%s) -- cooling down %.0fs", key, status,
                        ", a bot challenge" if challenge else "", seconds)  # fmt: skip
            raise Blocked(
                f"{url}: HTTP {status} (blocked{', a bot challenge' if challenge else ''})",
                cooldown_key=key,
                until=until,
                retry_after=retry_after,
                url=url,
                challenge=challenge,
            )

        if not follow and 300 <= status < 400:
            loc = resp.headers.get("location")
            raise HTTPError(
                f"{url}: unexpected redirect (HTTP {status}) to {loc or '?'}",
                status=status,
                url=url,
                location=urljoin(url, loc) if loc else None,
            )

        if status in _TRANSIENT_STATUSES:
            raise TransientError(f"{url}: HTTP {status} (transient)", url=url)

        if status >= 400:
            raise HTTPError(f"{url}: HTTP {status}", status=status, url=url)

        if self.config.sniff_challenges and _looks_like_challenge(resp):
            seconds = self._cooldown_len(None)
            until = self.cooldowns.trip(key, seconds, reason="challenge page")
            log.warning("http: %s served a challenge page -- cooling down %.0fs", key, seconds)
            raise Blocked(
                f"{url}: challenge page (HTTP {status})",
                cooldown_key=key,
                until=until,
                url=url,
                challenge=True,
            )

        return resp
