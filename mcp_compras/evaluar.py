"""Calidad de la ficha, relevancia, comparación y presentación en Markdown.

La búsqueda premia a las tiendas que describen bien lo que venden: una ficha completa
(descripción, marca, código, fotos, envío, devoluciones, reseñas) sube en el ranking.
"""
from __future__ import annotations

import re

from .ficha import Producto

CRITERIOS = [  # (clave, peso, cómo se cumple)
    ("descripcion", 20, lambda p: len(p.descripcion) >= 200),
    ("precio", 15, lambda p: p.precio is not None and bool(p.moneda)),
    ("imagenes", 10, lambda p: len(p.imagenes) >= 3),
    ("disponibilidad", 10, lambda p: bool(p.disponibilidad)),
    ("marca", 8, lambda p: bool(p.marca)),
    ("codigo", 8, lambda p: bool(p.gtin or p.sku)),
    ("envio", 12, lambda p: any(e.costo is not None for e in p.envios)),
    ("devoluciones", 10, lambda p: bool(p.devoluciones)),
    ("resenas", 7, lambda p: bool(p.resenas)),
]
NOMBRES = {"descripcion": "descripción detallada", "precio": "precio y moneda", "imagenes": "3 o más fotos",
           "disponibilidad": "stock", "marca": "marca", "codigo": "código (GTIN/SKU)", "envio": "costo de envío publicado",
           "devoluciones": "política de devolución", "resenas": "reseñas"}


def calidad(p: Producto) -> dict:
    ok = [k for k, _, f in CRITERIOS if f(p)]
    puntaje = sum(w for k, w, _ in CRITERIOS if k in ok)
    return {"puntaje": puntaje, "tiene": [NOMBRES[k] for k in ok],
            "falta": [NOMBRES[k] for k, _, _ in CRITERIOS if k not in ok]}


def relevancia(p: Producto, consulta: str) -> float:
    pal = [w for w in re.findall(r"\w+", consulta.lower()) if len(w) > 2]
    if not pal:
        return 1.0
    nombre, desc = p.nombre.lower(), p.descripcion.lower()
    return sum(2 if w in nombre else (1 if w in desc else 0) for w in pal) / (2 * len(pal))


def puntaje_busqueda(p: Producto, consulta: str) -> float:
    """60% relevancia + 40% calidad de la ficha; penaliza lo que no está disponible."""
    s = 0.6 * relevancia(p, consulta) + 0.4 * calidad(p)["puntaje"] / 100
    if p.disponibilidad in ("sin stock", "agotado", "discontinuado"):
        s *= 0.5
    return round(s, 3)


def _m(x, moneda):
    if x is None:
        return "–"
    s = f"{x:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    s = s[:-3] if s.endswith(",00") else s
    return f"{moneda or ''} {s}".strip()


def envio_elegido(p: Producto):
    con = [e for e in p.envios if e.costo is not None]
    return min(con, key=lambda e: e.costo) if con else None


def comparar(prods: list[Producto]) -> dict:
    filas = []
    for p in prods:
        e = envio_elegido(p)
        total = (p.precio + e.costo) if (p.precio is not None and e and (e.moneda in (None, p.moneda))) else None
        filas.append({"tienda": p.tienda, "producto": p.nombre, "url": p.url, "precio": p.precio, "moneda": p.moneda,
                      "precio_lista": p.precio_lista, "envio": e.costo if e else None,
                      "envio_detalle": (e.servicio or e.destino or e.fuente) if e else "se calcula en el checkout",
                      "total": total, "disponibilidad": p.disponibilidad, "devoluciones": p.devoluciones,
                      "calidad_ficha": calidad(p)["puntaje"], "medios_pago": p.medios_pago})
    monedas = {f["moneda"] for f in filas if f["moneda"]}
    avisos = []
    if len(monedas) > 1:
        avisos.append(f"Hay precios en distintas monedas ({', '.join(sorted(monedas))}): no se convierten, comparalos con el tipo de cambio que uses.")
    if any(f["envio"] is None for f in filas):
        avisos.append("Algunas tiendas no publican el costo de envío: el total real se ve en su checkout (o cotizalo con tu código postal si es Shopify).")
    con_total = [f for f in filas if f["total"] is not None and f["disponibilidad"] not in ("sin stock", "agotado")]
    mejor = min(con_total, key=lambda f: f["total"]) if len(monedas) <= 1 and con_total else None
    return {"filas": filas, "mejor_total": mejor["url"] if mejor else None, "avisos": avisos}


def ficha_md(p: Producto) -> str:
    q = calidad(p)
    L = [f"### {p.nombre}", f"**{p.tienda}**" + (f" · {p.marca}" if p.marca else "")]
    if p.imagenes:
        L.append(f"![{p.nombre}]({p.imagenes[0]})")
    precio = _m(p.precio, p.moneda)
    if p.precio_lista and p.precio and p.precio_lista > p.precio:
        precio += f" ~~{_m(p.precio_lista, p.moneda)}~~ (−{round(100 * (1 - p.precio / p.precio_lista))}%)"
    L.append(f"**Precio:** {precio} · **Stock:** {p.disponibilidad or 'sin dato'}" + (f" ({p.stock} u.)" if p.stock else ""))
    e = envio_elegido(p)
    L.append(f"**Envío:** {_m(e.costo, e.moneda) + (' · ' + e.servicio if e.servicio else '') if e else 'se calcula en el checkout'}")
    if p.devoluciones:
        L.append(f"**Devoluciones:** {p.devoluciones}")
    if p.rating:
        L.append(f"**Reseñas:** {p.rating:.1f}/5" + (f" ({p.resenas})" if p.resenas else ""))
    if p.variantes and len(p.variantes) > 1:
        disp = [v.nombre for v in p.variantes if v.disponible is not False][:8]
        L.append(f"**Variantes disponibles:** {', '.join(disp) or 'ninguna'}")
    if p.medios_pago:
        L.append(f"**Medios de pago mencionados:** {', '.join(p.medios_pago)}" + (f" · {p.cuotas}" if p.cuotas else ""))
    if p.descripcion:
        d = p.descripcion
        L.append("> " + (d[:400] + "…" if len(d) > 400 else d))
    L.append(f"Calidad de la ficha: {q['puntaje']}/100" + (f" (falta: {', '.join(q['falta'])})" if q["falta"] else ""))
    L.append(f"[Ver en la tienda]({p.url})")
    return "\n\n".join(L)


def comparacion_md(c: dict) -> str:
    L = ["| Tienda | Producto | Precio | Envío | Total | Stock | Ficha |", "|---|---|---|---|---|---|---|"]
    for f in c["filas"]:
        m = f["moneda"]
        estrella = " ★" if f["url"] == c["mejor_total"] else ""
        L.append(f"| {f['tienda']}{estrella} | [{f['producto'][:40]}]({f['url']}) | {_m(f['precio'], m)} | "
                 f"{_m(f['envio'], m) if f['envio'] is not None else 'en checkout'} | {_m(f['total'], m)} | "
                 f"{f['disponibilidad'] or '–'} | {f['calidad_ficha']}/100 |")
    if c["mejor_total"]:
        L.append("\n★ menor total con envío entre las opciones con costo de envío conocido.")
    L += [f"\n*{a}*" for a in c["avisos"]]
    return "\n".join(L)
