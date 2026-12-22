"""Obtencion del HTML de Idealista.

Idealista protege sus paginas con DataDome/Cloudflare. Segun desde donde se
ejecute el scraper conviene un fetcher distinto:

* ``direct``    : httpx con cabeceras de navegador. Rapido; funciona a veces
                  desde IPs residenciales espanolas.
* ``playwright``: navegador real **con ventana** (Edge/Chrome/Brave instalado o
                  Chromium de Playwright) con perfil persistente y, opcional,
                  proxy. Es la opcion recomendada: DataDome bloquea el modo
                  headless, pero deja pasar el navegador con ventana.
                  (``--headless`` existe pero suele recibir 403.)
* ``microlink`` : servicio externo que renderiza la pagina desde su propia IP.
                  Funciona aunque Idealista bloquee tu IP; plan gratuito con
                  limite diario (unas 50 peticiones), clave opcional en
                  MICROLINK_API_KEY.

``auto`` prueba direct -> playwright (si esta instalado) -> microlink.
"""

from __future__ import annotations

import os
import random
import sys
import time
from pathlib import Path

import httpx


class FetchError(RuntimeError):
    pass


def _get_with_retry(client: httpx.Client, url: str, *, params=None, headers=None, attempts: int = 3) -> httpx.Response:
    """GET con reintentos ante fallos de red transitorios (DNS, timeout, reset)."""
    last: Exception | None = None
    for attempt in range(attempts):
        try:
            return client.get(url, params=params, headers=headers)
        except httpx.TransportError as exc:
            last = exc
            if attempt < attempts - 1:
                time.sleep(1.5 * (attempt + 1))
    assert last is not None
    raise last


class BlockedError(FetchError):
    """Idealista ha respondido con un muro anti-bot."""


BLOCK_MARKERS = (
    "acceso denegado",
    "just a moment",
    "captcha-delivery.com",
    "tu acceso ha sido bloqueado",
)

UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)


def looks_like_results(html: str) -> bool:
    low = html.lower()
    return "article class=\"item" in low or "item-link" in low


def looks_like_detail(html: str) -> bool:
    """Ficha de un inmueble (/inmueble/<id>/)."""
    return "header-map-list" in html or "main-info__title-main" in html


def looks_blocked(html: str) -> bool:
    if looks_like_results(html) or looks_like_detail(html):
        return False
    low = html.lower()
    return any(m in low for m in BLOCK_MARKERS)


# --------------------------------------------------------------------------- #
# Fetchers
# --------------------------------------------------------------------------- #
class DirectFetcher:
    name = "direct"

    def __init__(self, timeout: float = 30.0, proxy: str | None = None) -> None:
        self.timeout = timeout
        self.proxy = proxy

    def fetch(self, url: str, expect=None) -> str:
        expect = expect or looks_like_results
        headers = {
            "User-Agent": UA,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
            "Upgrade-Insecure-Requests": "1",
            "Sec-Fetch-Dest": "document",
            "Sec-Fetch-Mode": "navigate",
            "Sec-Fetch-Site": "none",
        }
        try:
            with httpx.Client(
                headers=headers, timeout=self.timeout, follow_redirects=True, proxy=self.proxy
            ) as client:
                resp = _get_with_retry(client, url)
        except httpx.HTTPError as exc:  # red, DNS, timeout...
            raise FetchError(f"direct: error de red en {url}: {exc}") from exc
        if resp.status_code == 403 or resp.status_code == 429:
            raise BlockedError(f"direct: HTTP {resp.status_code} en {url}")
        if resp.status_code >= 400:
            raise FetchError(f"direct: HTTP {resp.status_code} en {url}")
        html = resp.text
        if expect(html):
            return html
        if looks_blocked(html):
            raise BlockedError(f"direct: muro anti-bot en {url}")
        raise FetchError(f"direct: la pagina no tiene el contenido esperado ({url})")


class MicrolinkFetcher:
    """Renderiza la pagina a traves de la API de Microlink."""

    name = "microlink"
    endpoint = "https://api.microlink.io/"

    def __init__(self, timeout: float = 90.0, wait_until: str = "domcontentloaded") -> None:
        self.timeout = timeout
        self.wait_until = wait_until

    def fetch(self, url: str, expect=None) -> str:
        expect = expect or looks_like_results
        params = {
            "url": url,
            "meta": "false",
            "waitUntil": self.wait_until,
            "data.html.selector": "body",
            "data.html.attr": "outerHTML",
            "data.html.type": "html",
        }
        headers = {"Accept": "application/json"}
        api_key = os.environ.get("MICROLINK_API_KEY")
        if api_key:
            headers["x-api-key"] = api_key
        try:
            with httpx.Client(timeout=self.timeout, follow_redirects=True) as client:
                resp = _get_with_retry(client, self.endpoint, params=params, headers=headers)
        except httpx.HTTPError as exc:
            raise FetchError(f"microlink: error de red en {url}: {exc}") from exc
        if resp.status_code == 429:
            raise BlockedError("microlink: limite diario alcanzado (define MICROLINK_API_KEY)")
        if resp.status_code >= 400:
            raise FetchError(f"microlink: HTTP {resp.status_code} en {url}: {resp.text[:200]}")
        payload = resp.json()
        if payload.get("status") != "success":
            raise FetchError(f"microlink: {payload.get('message') or payload.get('code')}")
        html = (payload.get("data") or {}).get("html") or ""
        if not html:
            raise FetchError("microlink: respuesta sin HTML")
        if expect(html):
            return html
        if looks_blocked(html):
            raise BlockedError(f"microlink: Idealista devolvio muro anti-bot para {url}")
        raise FetchError(f"microlink: la pagina no tiene el contenido esperado ({url})")


class PlaywrightFetcher:
    """Navegador real con perfil persistente (recomendado en local)."""

    name = "playwright"

    def __init__(
        self,
        headless: bool = False,
        slow_mo: int = 0,
        user_data_dir: str | None = None,
        channel: str | None = None,
        proxy: str | None = None,
        challenge_timeout: float = 35.0,
    ) -> None:
        self.headless = headless
        self.slow_mo = slow_mo
        self.user_data_dir = user_data_dir or os.path.join(
            os.path.expanduser("~"), ".idealista-scraper-browser"
        )
        self.channel = channel
        self.proxy = proxy
        self.challenge_timeout = challenge_timeout
        self._pw = None
        self._ctx = None
        self._page = None
        self._cookies_done = False

    def _start(self) -> None:
        try:
            from playwright.sync_api import sync_playwright
        except ImportError as exc:  # pragma: no cover
            raise FetchError(
                "playwright no esta instalado: ejecuta 'uv sync --extra browser' "
                "y 'uv run playwright install chromium'"
            ) from exc
        self._pw = sync_playwright().start()
        kwargs = {
            "user_data_dir": self.user_data_dir,
            "headless": self.headless,
            "slow_mo": self.slow_mo,
            "locale": "es-ES",
            "timezone_id": "Europe/Madrid",
            "viewport": {"width": 1366, "height": 900},
            "args": ["--disable-blink-features=AutomationControlled"],
        }
        if self.channel:
            kwargs["channel"] = self.channel
        if self.proxy:
            kwargs["proxy"] = {"server": self.proxy}
        self._ctx = self._pw.chromium.launch_persistent_context(**kwargs)
        self._ctx.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined});"
        )
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        # Solo se necesita el HTML: no cargar imagenes, video, fuentes ni CSS (~35% menos por pagina).
        self._page.route("**/*", self._skip_heavy)

    BLOCKED_RESOURCES = frozenset({"image", "media", "font", "stylesheet"})

    def _skip_heavy(self, route) -> None:
        try:
            if route.request.resource_type in self.BLOCKED_RESOURCES:
                route.abort()
            else:
                route.continue_()
        except Exception:  # noqa: BLE001 - la pagina puede cerrarse mientras tanto
            pass

    def _ensure(self) -> None:
        if self._page is None:
            self._start()

    def _safe_content(self) -> str:
        """page.content() falla si la pagina esta navegando (challenge JS)."""
        try:
            return self._page.content()
        except Exception:  # noqa: BLE001
            return ""

    def _dismiss_cookies(self) -> None:
        """Acepta el banner de cookies una sola vez (queda guardado en el perfil)."""
        if self._cookies_done:
            return
        for selector in ("#didomi-notice-agree-button", "button:has-text('Aceptar')", "button:has-text('Acepto')"):
            try:
                btn = self._page.locator(selector).first
                if btn.count() and btn.is_visible(timeout=500):
                    btn.click(timeout=1500)
                    break
            except Exception:  # noqa: BLE001
                continue
        self._cookies_done = True

    def _wait_for_results(self, url: str, expect) -> str:
        deadline = time.monotonic() + self.challenge_timeout
        while time.monotonic() < deadline:
            html = self._safe_content()
            if expect(html):
                return html
            time.sleep(0.75)
        html = self._safe_content()
        if looks_blocked(html):
            raise BlockedError(f"playwright: muro anti-bot en {url}")
        raise FetchError(f"playwright: la pagina no tiene el contenido esperado ({url})")

    def fetch(self, url: str, expect=None, attempts: int = 2) -> str:
        expect = expect or looks_like_results
        self._ensure()
        assert self._page is not None
        last: Exception | None = None
        for attempt in range(attempts):
            try:
                self._page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            except Exception as exc:  # noqa: BLE001 - playwright lanza errores propios
                last = FetchError(f"playwright: fallo al navegar a {url}: {exc}")
                time.sleep(2.0)
                continue
            try:
                self._dismiss_cookies()
                return self._wait_for_results(url, expect)
            except FetchError as exc:
                # Un reload suele resolver el challenge si el perfil ya tiene cookies validas.
                last = exc
                if attempt < attempts - 1:
                    time.sleep(3.0)
        assert last is not None
        if self.headless:
            raise BlockedError(
                f"{last} (headless: DataDome suele bloquear el modo sin ventana; "
                "quita --headless o usa --fetcher microlink)"
            ) from last
        raise last

    def close(self) -> None:
        try:
            if self._ctx is not None:
                self._ctx.close()
            if self._pw is not None:
                self._pw.stop()
        finally:
            self._pw = self._ctx = self._page = None
            self._cookies_done = False


# --------------------------------------------------------------------------- #
# Seleccion de fetcher
# --------------------------------------------------------------------------- #
def playwright_available() -> bool:
    try:
        import playwright.sync_api  # noqa: F401
    except ImportError:
        return False
    return True


def detect_channel() -> str | None:
    """Navegador ya instalado en el equipo (evita descargar Chromium)."""
    import sys

    candidates = ["msedge", "chrome", "brave"]
    if sys.platform == "win32":
        paths = {
            "msedge": Path(os.environ.get("ProgramFiles(x86)", r"C:\Program Files (x86)")) / "Microsoft/Edge/Application/msedge.exe",
            "chrome": Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "Google/Chrome/Application/chrome.exe",
            "brave": Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "BraveSoftware/Brave-Browser/Application/brave.exe",
        }
    elif sys.platform == "darwin":
        paths = {
            "chrome": Path("/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            "brave": Path("/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
            "msedge": Path("/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
        }
    else:
        import shutil

        for name in candidates:
            if shutil.which(name):
                return name
        for name in ("google-chrome", "chromium", "chromium-browser"):
            if shutil.which(name):
                return name
        return None
    for name in candidates:
        if paths[name].exists():
            return name
    return None


def build_fetcher(kind: str, *, proxy: str | None = None, headless: bool = False,
                  channel: str | None = None, user_data_dir: str | None = None):
    kind = (kind or "auto").lower()
    if kind == "direct":
        return DirectFetcher(proxy=proxy)
    if kind == "microlink":
        return MicrolinkFetcher()
    if kind == "playwright":
        return PlaywrightFetcher(headless=headless, proxy=proxy, channel=channel or detect_channel(),
                                 user_data_dir=user_data_dir)
    if kind == "auto":
        return AutoFetcher(proxy=proxy, headless=headless, channel=channel or detect_channel(),
                           user_data_dir=user_data_dir)
    raise ValueError(f"fetcher desconocido: {kind!r} (usa direct|playwright|microlink|auto)")


class AutoFetcher:
    """Prueba direct -> playwright -> microlink y recuerda el que funciona."""

    name = "auto"

    def __init__(self, **kwargs) -> None:
        self.candidates = [DirectFetcher(proxy=kwargs.get("proxy"))]
        if playwright_available():
            self.candidates.append(PlaywrightFetcher(**kwargs))
        self.candidates.append(MicrolinkFetcher())
        self.active = None

    def fetch(self, url: str, expect=None) -> str:
        # Primero el que ya funciono; si cae (bloqueo a mitad de rastreo), rota al resto.
        order = ([self.active] if self.active is not None else []) + [
            f for f in self.candidates if f is not self.active
        ]
        errors = []
        for fetcher in order:
            try:
                html = fetcher.fetch(url, expect=expect)
            except FetchError as exc:
                errors.append(f"{fetcher.name}: {exc}")
                print(f"[auto] {fetcher.name} ha fallado -> {exc}", file=sys.stderr)
                if fetcher is self.active:
                    self.active = None
                continue
            self.active = fetcher
            return html
        raise FetchError("auto: ningun fetcher ha funcionado -> " + " | ".join(errors))

    def close(self) -> None:
        for fetcher in self.candidates:
            if hasattr(fetcher, "close"):
                fetcher.close()


def polite_sleep(min_seconds: float = 2.0, max_seconds: float = 4.5) -> None:
    time.sleep(random.uniform(min_seconds, max_seconds))
