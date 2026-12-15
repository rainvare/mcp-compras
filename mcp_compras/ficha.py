"""Ficha de producto normalizada, extraída de los datos estructurados de la página
(schema.org en JSON-LD o microdata, y OpenGraph como respaldo)."""
from __future__ import annotations

import html as _html
import re
from dataclasses import asdict, dataclass, field
from urllib.parse import urljoin, urlparse

import extruct

DISP = {"instock": "en stock", "outofstock": "sin stock", "preorder": "preventa", "backorder": "a pedido",
        "limitedavailability": "pocas unidades", "soldout": "agotado", "instoreonly": "solo en local",
        "discontinued": "discontinuado", "onlineonly": "en stock"}

PAGOS = {"Mercado Pago": r"mercado\s?pago", "PayPal": r"paypal", "Stripe": r"js\.stripe\.com|\bstripe\b(?!d)", "Shop Pay": r"shop\s?pay",
         "Apple Pay": r"apple\s?pay", "Google Pay": r"google\s?pay", "MODO": r"pag[aá]\s+con\s+modo|\bmodo\b[^<]{0,25}\b(qr|app|billetera)", "Pago Nube": r"pago\s?nube",
         "Tarjetas": r"\bvisa\b|mastercard|american express|\bamex\b", "Transferencia": r"transferencia bancaria",
         "Klarna": r"klarna"}


@dataclass
class Envio:
    destino: str | None = None
    costo: float | None = None
    moneda: str | None = None
    dias_min: int | None = None
    dias_max: int | None = None
    servicio: str | None = None
    fuente: str = "ficha"


@dataclass
class Variante:
    id: str | None
    nombre: str
    precio: float | None = None
    disponible: bool | None = None
    sku: str | None = None


@dataclass
class Producto:
    url: str
    tienda: str
    nombre: str
    descripcion: str = ""
    marca: str | None = None
    imagenes: list[str] = field(default_factory=list)
    precio: float | None = None
    precio_lista: float | None = None
    moneda: str | None = None
    disponibilidad: str | None = None
    condicion: str | None = None
    sku: str | None = None
    gtin: str | None = None
    vendedor: str | None = None
    variantes: list[Variante] = field(default_factory=list)
    stock: int | None = None
    envios: list[Envio] = field(default_factory=list)
    devoluciones: str | None = None
    rating: float | None = None
    resenas: int | None = None
    medios_pago: list[str] = field(default_factory=list)
    cuotas: str | None = None
    plataforma: str = "genérica"
    fuente_datos: list[str] = field(default_factory=list)

    def a_dict(self) -> dict:
        return asdict(self)


def _num(x):
    if x is None:
        return None
    if isinstance(x, (int, float)):
        return float(x)
    s = str(x).strip().replace("\xa0", "")
    s = re.sub(r"[^\d.,-]", "", s)
    if not s:
        return None
    if "," in s and "." in s:
        s = s.replace(".", "").replace(",", ".") if s.rfind(",") > s.rfind(".") else s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".") if len(s.split(",")[-1]) in (1, 2) else s.replace(",", "")
    try:
        return float(s)
    except ValueError:
        return None


def _texto(x) -> str:
    if isinstance(x, list):
        x = " ".join(_texto(i) for i in x)
    if isinstance(x, dict):
        x = x.get("name") or x.get("@value") or ""
    s = _html.unescape(re.sub(r"<[^>]+>", " ", str(x or "")))
    return re.sub(r"\s+", " ", s).strip()


def _tipo(o) -> set[str]:
    t = o.get("@type") if isinstance(o, dict) else None
    t = t if isinstance(t, list) else [t]
    return {str(i).split("/")[-1] for i in t if i}


def _aplanar(datos):
    """Recorre @graph y objetos anidados para encontrar todos los nodos."""
    pila, out = list(datos), []
    while pila:
        o = pila.pop()
        if isinstance(o, list):
            pila.extend(o)
        elif isinstance(o, dict):
            out.append(o)
            if "@graph" in o:
                pila.extend(o["@graph"] if isinstance(o["@graph"], list) else [o["@graph"]])
    return out


def _imagenes(x, base) -> list[str]:
    xs = x if isinstance(x, list) else [x]
    out = []
    for i in xs:
        u = i.get("url") or i.get("contentUrl") if isinstance(i, dict) else i
        if u and isinstance(u, str):
            u = urljoin(base, u)
            if u not in out:
                out.append(u)
    # Shopify repite la misma imagen en varios tamaños: quedarse con una por archivo, en tamaño original
    vistos, limpio = set(), []
    for u in out:
        k = re.sub(r"([?&])(width|w|height|h)=\d+&?", r"\1", u).rstrip("?&")
        if k not in vistos:
            vistos.add(k)
            limpio.append(k)
    return limpio[:8]


def _ofertas(o) -> list[dict]:
    of = o.get("offers") or []
    of = of if isinstance(of, list) else [of]
    res = []
    for x in of:
        if isinstance(x, dict) and "AggregateOffer" in _tipo(x):
            sub = x.get("offers")
            res.extend(sub if isinstance(sub, list) else ([sub] if sub else [x]))
        elif isinstance(x, dict):
            res.append(x)
    return res


def _envios(of: dict) -> list[Envio]:
    sd = of.get("shippingDetails") or []
    sd = sd if isinstance(sd, list) else [sd]
    out = []
    for s in sd:
        if not isinstance(s, dict):
            continue
        rate = s.get("shippingRate") or {}
        dest = s.get("shippingDestination") or {}
        dest = dest[0] if isinstance(dest, list) and dest else dest
        dt = s.get("deliveryTime") or {}
        tt = (dt.get("transitTime") or {}) if isinstance(dt, dict) else {}
        ht = (dt.get("handlingTime") or {}) if isinstance(dt, dict) else {}
        mn = (_num(tt.get("minValue")) or 0) + (_num(ht.get("minValue")) or 0)
        mx = (_num(tt.get("maxValue")) or 0) + (_num(ht.get("maxValue")) or 0)
        out.append(Envio(destino=_texto(dest.get("addressCountry") or dest.get("addressRegion") or dest.get("name")) or None,
                         costo=_num(rate.get("value")) if isinstance(rate, dict) else None,
                         moneda=rate.get("currency") if isinstance(rate, dict) else None,
                         dias_min=int(mn) or None, dias_max=int(mx) or None))
    return out


def _devoluciones(of: dict, prod: dict) -> str | None:
    rp = of.get("hasMerchantReturnPolicy") or prod.get("hasMerchantReturnPolicy")
    rp = rp[0] if isinstance(rp, list) and rp else rp
    if not isinstance(rp, dict):
        return None
    cat = str(rp.get("returnPolicyCategory", "")).split("/")[-1]
    dias = rp.get("merchantReturnDays")
    if "NotPermitted" in cat:
        return "no acepta devoluciones"
    partes = [f"{int(_num(dias))} días para devolver" if dias else "acepta devoluciones"]
    fees = str(rp.get("returnFees", "")).split("/")[-1]
    if "Free" in fees:
        partes.append("devolución gratis")
    elif "Customer" in fees:
        partes.append("el envío de la devolución lo paga quien compra")
    return ", ".join(partes)


def detectar_pagos(html: str) -> list[str]:
    t = html.lower()
    return [k for k, rx in PAGOS.items() if re.search(rx, t)]


def detectar_plataforma(html: str) -> str:
    t = html[:200000]
    if "cdn.shopify.com" in t or "Shopify.shop" in t:
        return "shopify"
    if "woocommerce" in t.lower():
        return "woocommerce"
    if "nuvemshop" in t or "tiendanube" in t.lower() or "LS.store" in t:
        return "tiendanube"
    if "vtex" in t.lower():
        return "vtex"
    if "mlstatic.com" in t:
        return "mercadolibre"
    return "genérica"


def extraer(html: str, url: str) -> Producto | None:
    """Devuelve la ficha normalizada o None si la página no describe un producto."""
    try:
        d = extruct.extract(html, base_url=url, syntaxes=["json-ld", "microdata", "opengraph"], uniform=True, errors="ignore")
    except Exception:
        d = {"json-ld": [], "microdata": [], "opengraph": []}
    nodos = _aplanar(d.get("json-ld", [])) + _aplanar(d.get("microdata", []))
    prods = [n for n in nodos if _tipo(n) & {"Product", "ProductGroup", "IndividualProduct", "Vehicle", "Book"}]
    og = {}
    for o in d.get("opengraph", []):
        og.update({k: v for k, v in o.items() if not k.startswith("@")})
    tienda = urlparse(url).netloc.removeprefix("www.")
    if not prods and not (og.get("product:price:amount") or og.get("og:price:amount")):
        return None
    fuentes = []
    if prods:
        # preferir el ProductGroup o el producto con más datos
        p = max(prods, key=lambda n: (("ProductGroup" in _tipo(n)) * 2 + bool(n.get("offers")) + len(str(n)) / 1e5))
        fuentes.append("schema.org")
        ofs = _ofertas(p)
        variantes_nodos = p.get("hasVariant") or []
        variantes_nodos = variantes_nodos if isinstance(variantes_nodos, list) else [variantes_nodos]
        if not ofs:
            for v in variantes_nodos:
                if isinstance(v, dict):
                    ofs.extend(_ofertas(v))
        of = next((o for o in ofs if o.get("price") or o.get("lowPrice")), ofs[0] if ofs else {})
        ps = of.get("priceSpecification") or {}
        ps = ps[0] if isinstance(ps, list) and ps else ps
        precio = _num(of.get("price") or of.get("lowPrice") or (ps.get("price") if isinstance(ps, dict) else None))
        moneda = of.get("priceCurrency") or (ps.get("priceCurrency") if isinstance(ps, dict) else None)
        disp = str(of.get("availability", "")).split("/")[-1].lower()
        marca = p.get("brand")
        rating = p.get("aggregateRating") or {}
        variantes = []
        for v in variantes_nodos[:40]:
            if not isinstance(v, dict):
                continue
            vo = (_ofertas(v) or [{}])[0]
            variantes.append(Variante(id=v.get("sku") or v.get("@id"), nombre=_texto(v.get("name")) or v.get("url", ""),
                                      precio=_num(vo.get("price")), sku=v.get("sku"),
                                      disponible=None if not vo else "instock" in str(vo.get("availability", "")).lower()))
        prod = Producto(
            url=url, tienda=tienda, nombre=_texto(p.get("name")) or _texto(og.get("og:title")),
            descripcion=_texto(p.get("description")) or _texto(og.get("og:description")),
            marca=_texto(marca) or None, imagenes=_imagenes(p.get("image") or og.get("og:image"), url),
            precio=precio, moneda=moneda, disponibilidad=DISP.get(disp, disp or None),
            condicion=(str(of.get("itemCondition", "")).split("/")[-1].replace("Condition", "").lower() or None),
            sku=p.get("sku") or of.get("sku"), gtin=p.get("gtin13") or p.get("gtin") or p.get("gtin12") or p.get("gtin14") or p.get("mpn"),
            vendedor=_texto(of.get("seller")) or None, variantes=variantes, envios=_envios(of),
            devoluciones=_devoluciones(of, p),
            rating=_num(rating.get("ratingValue")) if isinstance(rating, dict) else None,
            resenas=int(_num(rating.get("reviewCount") or rating.get("ratingCount")) or 0) or None if isinstance(rating, dict) else None,
        )
        if not prod.precio and og.get("product:price:amount"):
            prod.precio, prod.moneda = _num(og["product:price:amount"]), og.get("product:price:currency")
            fuentes.append("opengraph")
    else:
        fuentes.append("opengraph")
        prod = Producto(url=url, tienda=tienda, nombre=_texto(og.get("og:title")), descripcion=_texto(og.get("og:description")),
                        imagenes=_imagenes(og.get("og:image"), url),
                        precio=_num(og.get("product:price:amount") or og.get("og:price:amount")),
                        moneda=og.get("product:price:currency") or og.get("og:price:currency"),
                        marca=_texto(og.get("product:brand")) or None,
                        disponibilidad=DISP.get(str(og.get("product:availability", "")).replace(" ", "").lower()))
    prod.medios_pago = detectar_pagos(html)
    prod.plataforma = detectar_plataforma(html)
    prod.fuente_datos = fuentes
    return prod
