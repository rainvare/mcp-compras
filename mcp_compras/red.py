"""Acceso a la web con buenos modales: respeta robots.txt, limita la frecuencia por tienda,
se identifica y no descarga páginas gigantes."""
from __future__ import annotations

import os
import time
import urllib.robotparser
from urllib.parse import urlparse

import httpx

AGENTE = os.environ.get("MCP_COMPRAS_AGENTE", "mcp-compras/0.1 (asistente de compras; respeta robots.txt)")
NAVEGADOR = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"
PAUSA = float(os.environ.get("MCP_COMPRAS_PAUSA", "0.8"))  # segundos entre pedidos a la misma tienda
MAX_BYTES = 4_000_000


class Bloqueado(Exception):
    """La tienda no permite el acceso automatizado a esa página (robots.txt o anti-bots)."""


class Red:
    def __init__(self, timeout: float = 15.0):
        self.cliente = httpx.Client(timeout=timeout, follow_redirects=True,
                                    headers={"User-Agent": NAVEGADOR, "Accept-Language": "es-AR,es;q=0.9,en;q=0.7",
                                             "X-Agente": AGENTE})
        self._robots: dict[str, urllib.robotparser.RobotFileParser | None] = {}
        self._ultimo: dict[str, float] = {}

    def _permitido(self, url: str) -> bool:
        p = urlparse(url)
        base = f"{p.scheme}://{p.netloc}"
        if base not in self._robots:
            rp = urllib.robotparser.RobotFileParser()
            try:
                r = self.cliente.get(base + "/robots.txt")
                rp.parse(r.text.splitlines() if r.status_code == 200 else [])
            except httpx.HTTPError:
                rp.parse([])
            self._robots[base] = rp
        rp = self._robots[base]
        return rp.can_fetch("*", url) if rp else True

    def _esperar(self, url: str):
        h = urlparse(url).netloc
        d = time.monotonic() - self._ultimo.get(h, 0)
        if d < PAUSA:
            time.sleep(PAUSA - d)
        self._ultimo[h] = time.monotonic()

    def sitemaps(self, base: str) -> list[str]:
        """Sitemaps declarados en robots.txt (o /sitemap.xml por defecto)."""
        try:
            r = self.cliente.get(base + "/robots.txt")
            sm = [l.split(":", 1)[1].strip() for l in r.text.splitlines() if l.lower().startswith("sitemap:")]
        except httpx.HTTPError:
            sm = []
        return sm or [base + "/sitemap.xml"]

    def get(self, url: str, *, json: bool = False, params: dict | None = None, revisar_robots: bool = True):
        if revisar_robots and not self._permitido(url):
            raise Bloqueado(f"robots.txt de {urlparse(url).netloc} no permite leer {urlparse(url).path}")
        self._esperar(url)
        r = self.cliente.get(url, params=params)
        if r.status_code in (403, 429) or "suspicious-traffic" in r.text[:3000]:
            raise Bloqueado(f"{urlparse(url).netloc} rechazó el acceso automatizado ({r.status_code})")
        r.raise_for_status()
        if len(r.content) > MAX_BYTES:
            raise ValueError("página demasiado grande")
        if json:
            return r.json()
        if r.content[:2] == b"\x1f\x8b":  # sitemap .gz
            import gzip
            return gzip.decompress(r.content).decode("utf-8", "ignore")
        return r.text

    def post(self, url: str, **kw):
        self._esperar(url)
        r = self.cliente.post(url, **kw)
        r.raise_for_status()
        return r


def dominio(url_o_dominio: str) -> str:
    u = url_o_dominio if "://" in url_o_dominio else "https://" + url_o_dominio
    p = urlparse(u)
    return f"{p.scheme}://{p.netloc}"
