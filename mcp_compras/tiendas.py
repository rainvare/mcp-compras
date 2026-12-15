"""Búsqueda de productos y datos propios de cada plataforma de tienda.

Estrategia, de la más precisa a la más general:
1. Shopify: buscador interno (/search/suggest.json) y ficha con variantes (/products/<handle>.js).
2. WooCommerce: Store API pública (/wp-json/wc/store/v1/products).
3. Tiendanube y cualquier otra: página de búsqueda de la tienda; si no hay, el sitemap.
Después, cada resultado se lee con su ficha schema.org para normalizarlo.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from urllib.parse import quote_plus, urljoin, urlparse

import httpx

from .ficha import Envio, Producto, Variante, detectar_plataforma, extraer
from .red import Bloqueado, Red, dominio

RUTAS_PRODUCTO = re.compile(r"/(products?|productos?|produto|p|item|articulo|shop)/[^/?#]+", re.I)


def _host(u: str) -> str:
    return urlparse(u).netloc.lower().removeprefix("www.")


def _palabras(q: str) -> list[str]:
    return [w for w in re.findall(r"\w+", q.lower()) if len(w) > 2]


def plataforma(red: Red, base: str) -> str:
    try:
        r = red.get(base + "/products.json?limit=1", json=True, revisar_robots=False)
        if isinstance(r, dict) and "products" in r:
            return "shopify"
    except Exception:
        pass
    try:
        r = red.get(base + "/wp-json/wc/store/v1/products?per_page=1", json=True, revisar_robots=False)
        if isinstance(r, list):
            return "woocommerce"
    except Exception:
        pass
    try:
        return detectar_plataforma(red.get(base))
    except Exception:
        return "genérica"


# ---------- Shopify ----------

def buscar_shopify(red: Red, base: str, q: str, n: int) -> list[str]:
    r = red.get(base + "/search/suggest.json", json=True, revisar_robots=False,
                params={"q": q, "resources[type]": "product", "resources[limit]": n})
    prods = r.get("resources", {}).get("results", {}).get("products", [])
    return [urljoin(base, p.get("url", "/products/" + p["handle"]).split("?")[0]) for p in prods]


def completar_shopify(red: Red, prod: Producto) -> Producto:
    """Agrega variantes con su id (necesario para el carrito), precio de lista y disponibilidad real."""
    base = dominio(prod.url)
    handle = urlparse(prod.url).path.rstrip("/").split("/")[-1]
    try:
        j = red.get(f"{base}/products/{handle}.js", json=True, revisar_robots=False)
    except Exception:
        return prod
    prod.plataforma = "shopify"
    vs = j.get("variants", [])
    prod.variantes = [Variante(id=str(v["id"]), nombre=v.get("public_title") or v.get("title") or "única",
                               precio=v["price"] / 100, disponible=v.get("available"), sku=v.get("sku")) for v in vs]
    if vs:
        prod.precio = min(v["price"] for v in vs) / 100
        cmp = [v.get("compare_at_price") for v in vs if v.get("compare_at_price")]
        prod.precio_lista = max(cmp) / 100 if cmp else None
        prod.disponibilidad = "en stock" if any(v.get("available") for v in vs) else "sin stock"
    if not prod.descripcion and j.get("description"):
        prod.descripcion = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", j["description"])).strip()
    imgs = ["https:" + i if i.startswith("//") else i for i in j.get("images", [])]
    for i in imgs:
        if len(prod.imagenes) >= 8:
            break
        if i.split("?")[0] not in {x.split("?")[0] for x in prod.imagenes}:
            prod.imagenes.append(i)
    prod.marca = prod.marca or j.get("vendor")
    return prod


def cotizar_envio_shopify(base: str, variante_id: str, cantidad: int, cp: str, pais: str, provincia: str | None = None) -> list[Envio]:
    """Cotización real de envío: arma un carrito temporal en una sesión aislada (sin datos personales
    ni pago) y consulta las tarifas para el código postal. No compra nada."""
    with httpx.Client(timeout=20, follow_redirects=True, headers={"User-Agent": "Mozilla/5.0"}) as c:
        c.post(base + "/cart/add.js", json={"items": [{"id": int(variante_id), "quantity": cantidad}]}).raise_for_status()
        params = {"shipping_address[zip]": cp, "shipping_address[country]": pais}
        if provincia:
            params["shipping_address[province]"] = provincia
        r = c.get(base + "/cart/shipping_rates.json", params=params)
        if r.status_code == 422:
            raise ValueError("la tienda no acepta ese destino; puede pedir provincia o estado, o no enviar a esa zona: " + r.text[:160])
        r.raise_for_status()
        out = []
        for t in r.json().get("shipping_rates", []):
            dr = t.get("delivery_range") or [None, None]
            out.append(Envio(destino=f"{cp}, {pais}", costo=float(t["price"]), moneda=t.get("currency"),
                             servicio=t.get("name") + (f" (entrega {dr[0]} a {dr[1]})" if dr and dr[0] else ""),
                             fuente="cotización de la tienda"))
        return out


def carrito_shopify(base: str, variante_id: str, cantidad: int) -> str:
    """Enlace permanente de Shopify que abre el checkout con el producto cargado."""
    return f"{base}/cart/{variante_id}:{cantidad}"


# ---------- WooCommerce ----------

def buscar_woocommerce(red: Red, base: str, q: str, n: int) -> list[str]:
    r = red.get(base + "/wp-json/wc/store/v1/products", json=True, revisar_robots=False, params={"search": q, "per_page": n})
    return [p["permalink"] for p in r if p.get("permalink")]


def completar_woocommerce(red: Red, prod: Producto) -> Producto:
    base = dominio(prod.url)
    slug = urlparse(prod.url).path.rstrip("/").split("/")[-1]
    try:
        r = red.get(base + "/wp-json/wc/store/v1/products", json=True, revisar_robots=False, params={"slug": slug})
    except Exception:
        return prod
    if not r:
        return prod
    p = r[0]
    prod.plataforma = "woocommerce"
    pr = p.get("prices", {})
    k = 10 ** int(pr.get("currency_minor_unit", 2))
    if pr.get("price"):
        prod.precio = int(pr["price"]) / k
        prod.moneda = pr.get("currency_code") or prod.moneda
    if pr.get("regular_price") and pr.get("regular_price") != pr.get("price"):
        prod.precio_lista = int(pr["regular_price"]) / k
    prod.disponibilidad = "en stock" if p.get("is_in_stock") else "sin stock"
    prod.variantes = prod.variantes or [Variante(id=str(p["id"]), nombre="única", precio=prod.precio, disponible=p.get("is_in_stock"))]
    prod.variantes[0].id = prod.variantes[0].id or str(p["id"])
    prod.sku = prod.sku or p.get("sku")
    return prod


def carrito_woocommerce(base: str, producto_id: str, cantidad: int) -> str:
    return f"{base}/?add-to-cart={producto_id}&quantity={cantidad}"


# ---------- Tiendanube y genéricas ----------

def buscar_html(red: Red, base: str, q: str, n: int) -> list[str]:
    urls: list[str] = []
    for ruta in (f"/search/?q={quote_plus(q)}", f"/buscar?q={quote_plus(q)}", f"/search?q={quote_plus(q)}", f"/?s={quote_plus(q)}&post_type=product"):
        try:
            h = red.get(base + ruta)
        except (Bloqueado, httpx.HTTPError, ValueError):
            continue
        urls = _enlaces_producto(h, base)
        if urls:
            break
    return urls[: n * 2]


def _enlaces_producto(h: str, base: str) -> list[str]:
    out = []
    for href in re.findall(r'href="([^"#]+)"', h):
        u = urljoin(base, href).split("?")[0]
        if _host(u) == _host(base) and RUTAS_PRODUCTO.search(urlparse(u).path) and u not in out:
            out.append(u)
    return out


def buscar_categorias(red: Red, base: str, q: str, n: int) -> list[str]:
    """Cuando el buscador está vedado (p. ej. Tiendanube prohíbe /search/ en robots.txt), entra por las
    categorías de la tienda cuyo nombre coincide con la búsqueda y toma los productos que listan."""
    pal = [w[:-1] if w.endswith("s") else w for w in _palabras(q)]
    try:
        home = red.get(base)
    except Exception:
        return []
    cats = []
    for href in re.findall(r'href="([^"#?]+)"', home):
        u = urljoin(base, href).rstrip("/") + "/"
        path = urlparse(u).path.lower()
        if _host(u) != _host(base) or RUTAS_PRODUCTO.search(path):
            continue
        k = sum(w in path for w in pal)
        if k and u not in [c for _, c in cats]:
            cats.append((k, u))
    cats.sort(key=lambda x: (-x[0], len(x[1])))
    urls: list[str] = []
    for _, c in cats[:3]:
        try:
            urls += [u for u in _enlaces_producto(red.get(c), base) if u not in urls]
        except Exception:
            continue
        if len(urls) >= n * 2:
            break
    return urls[: n * 2]


def buscar_sitemap(red: Red, base: str, q: str, n: int) -> list[str]:
    """Último recurso: recorre el sitemap y elige las URLs de producto cuyo nombre coincide con la búsqueda."""
    pal = _palabras(q)
    vistos, cola, cand = set(), red.sitemaps(base), []
    while cola and len(vistos) < 8:
        sm = cola.pop(0)
        if sm in vistos:
            continue
        vistos.add(sm)
        try:
            xml = red.get(sm)
            raiz = ET.fromstring(xml.encode("utf-8", "ignore"))
        except Exception:
            continue
        for loc in raiz.iter():
            if not loc.tag.endswith("loc") or not loc.text:
                continue
            u = loc.text.strip()
            if u.endswith((".xml", ".xml.gz")) or "sitemap" in u.split("/")[-1]:
                if "product" in u or "produc" in u or len(vistos) < 2:
                    cola.append(u)
            elif RUTAS_PRODUCTO.search(urlparse(u).path):
                slug = urlparse(u).path.lower()
                k = sum(w in slug for w in pal)
                if k:
                    cand.append((k, u))
    cand.sort(key=lambda x: -x[0])
    return [u for _, u in cand[: n * 2]]


def buscar_en_tienda(red: Red, tienda: str, q: str, n: int = 5) -> tuple[str, list[str]]:
    base = dominio(tienda)
    pf = plataforma(red, base)
    urls: list[str] = []
    try:
        if pf == "shopify":
            urls = buscar_shopify(red, base, q, n)
        elif pf == "woocommerce":
            urls = buscar_woocommerce(red, base, q, n)
    except Exception:
        urls = []
    if not urls:
        urls = buscar_html(red, base, q, n)
    if not urls:
        urls = buscar_categorias(red, base, q, n)
    if not urls:
        urls = buscar_sitemap(red, base, q, n)
    return pf, urls


def completar_tiendanube(h: str, prod: Producto) -> Producto:
    """Tiendanube publica las variantes (talle, color, stock, precio, cuotas) en el atributo data-variants
    del formulario del producto. Se toma el del producto principal (LS.product.id)."""
    import html as _h
    import json as _j
    m = re.search(r"LS\.product\s*=\s*\{\s*id\s*:\s*(\d+)", h)
    pid = int(m.group(1)) if m else None
    bloques = []
    for raw in re.findall(r'data-variants="([^"]+)"', h):
        try:
            bloques.append(_j.loads(_h.unescape(raw)))
        except ValueError:
            continue
    vs = next((b for b in bloques if b and b[0].get("product_id") == pid), bloques[0] if bloques and pid is None else None)
    if not vs:
        return prod
    prod.plataforma = "tiendanube"
    prod.variantes = [Variante(id=str(v["id"]), nombre=" / ".join(str(v[k]) for k in ("option0", "option1", "option2") if v.get(k)) or "única",
                               precio=v.get("price_number"), disponible=bool(v.get("available")), sku=v.get("sku")) for v in vs]
    disp = [v for v in vs if v.get("available")]
    if disp:
        prod.precio = min(v["price_number"] for v in disp if v.get("price_number") is not None)
        prod.disponibilidad = "en stock"
        cmp = [v["compare_at_price_number"] for v in disp if v.get("compare_at_price_number")]
        prod.precio_lista = max(cmp) if cmp else prod.precio_lista
    else:
        prod.disponibilidad = "sin stock"
    prod.moneda = prod.moneda or "ARS"
    st = [v.get("stock") for v in vs if isinstance(v.get("stock"), int)]
    prod.stock = sum(st) if st else None
    for v in vs:
        u = v.get("image_url")
        if u:
            u = "https:" + u if u.startswith("//") else u
            if u.split("?")[0] not in {x.split("?")[0] for x in prod.imagenes} and len(prod.imagenes) < 8:
                prod.imagenes.append(u)
    try:
        cuotas = _j.loads((disp or vs)[0].get("installments_data") or "{}")
        mejores = []
        for medio, planes in cuotas.items():
            sin = [int(n) for n, d in planes.items() if d.get("without_interests")]
            if sin:
                mejores.append(f"hasta {max(sin)} cuotas sin interés con {medio}")
        prod.cuotas = "; ".join(mejores) or None
    except (ValueError, AttributeError):
        pass
    return prod


def leer_producto(red: Red, url: str) -> Producto | None:
    h = red.get(url)
    p = extraer(h, url)
    if p is None:
        return None
    if p.plataforma == "tiendanube" or "data-variants=" in h:
        p = completar_tiendanube(h, p)
    elif p.plataforma == "shopify" or "/products/" in urlparse(url).path:
        p = completar_shopify(red, p)
    elif p.plataforma == "woocommerce":
        p = completar_woocommerce(red, p)
    return p
