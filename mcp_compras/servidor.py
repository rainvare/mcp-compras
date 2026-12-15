"""Servidor MCP de compras: buscar, ver fichas, comparar precio y envío, y dejar el carrito listo.

Principio de diseño: el asistente nunca ve ni pide datos de tarjeta, contraseñas ni códigos.
Todo lo que mueve dinero ocurre en la página de la tienda o del medio de pago (Mercado Pago,
Stripe, PayPal, Shop Pay...), donde la persona revisa y confirma con sus propias validaciones.

    mcp-compras                       # stdio, para el asistente de una persona
    mcp-compras --http --port 8000    # remoto, en /mcp
"""
from __future__ import annotations

import argparse
import logging
from concurrent.futures import ThreadPoolExecutor

try:  # SDK de MCP 2.x
    from mcp.server.mcpserver import MCPServer as _Servidor
except ImportError:  # SDK de MCP 1.x
    from mcp.server.fastmcp import FastMCP as _Servidor

from .evaluar import _m, calidad, comparacion_md, comparar, envio_elegido, ficha_md, puntaje_busqueda
from .ficha import Producto
from .red import Bloqueado, Red, dominio
from .tiendas import (buscar_en_tienda, carrito_shopify, carrito_woocommerce, cotizar_envio_shopify,
                      leer_producto)

INSTRUCCIONES = (
    "Asistente de compras en tiendas online. Flujo: buscar_productos → ver_ficha / comparar_productos → "
    "preparar_compra. Mostrá siempre la ficha (foto, precio, envío, devoluciones) y la comparación antes de sugerir "
    "una compra. Nunca pidas ni escribas datos de tarjeta, contraseñas ni códigos de verificación: el pago y todas las "
    "validaciones las hace la persona en la página de la tienda o del medio de pago, con el enlace de preparar_compra. "
    "Si un costo de envío no está publicado, decilo; no lo inventes. Si una tienda bloquea el acceso automatizado, "
    "respetalo y sugerí abrirla a mano.")

logging.getLogger("httpx").setLevel(logging.WARNING)
mcp = _Servidor("mcp-compras", instructions=INSTRUCCIONES)
_red = Red()
_cache: dict[str, Producto] = {}


def _producto(url: str) -> Producto:
    if url not in _cache:
        p = leer_producto(_red, url)
        if p is None:
            raise ValueError("La página no publica datos de producto legibles (schema.org u OpenGraph). "
                             "Es una ficha incompleta: conviene verla a mano.")
        _cache[url] = p
    return _cache[url]


@mcp.tool()
def buscar_productos(consulta: str, tiendas: list[str], max_por_tienda: int = 4,
                     precio_max: float | None = None) -> dict:
    """Busca un producto en una o varias tiendas online (dominios, p. ej. ['tienda.com.ar', 'otra.com']).
    Funciona con Shopify, WooCommerce, Tiendanube y cualquier tienda que publique fichas schema.org.
    Ordena por relevancia y por calidad de la ficha: las tiendas que describen mejor sus productos suben.
    Devuelve fichas resumidas y un texto en Markdown para mostrar."""
    resultados, avisos = [], []

    def una(t):
        try:
            pf, urls = buscar_en_tienda(_red, t, consulta, max_por_tienda)
        except Bloqueado as e:
            return [], [str(e)]
        except Exception as e:  # noqa: BLE001
            return [], [f"{t}: no se pudo buscar ({type(e).__name__})"]
        prods, av = [], []
        for u in urls[: max_por_tienda * 2]:
            try:
                p = _producto(u)
            except Bloqueado as e:
                av.append(str(e))
                break
            except Exception:
                continue
            prods.append(p)
            if len(prods) >= max_por_tienda:
                break
        if not urls:
            av.append(f"{t}: no se encontraron productos para «{consulta}» (o la tienda no tiene buscador legible)")
        return prods, av

    with ThreadPoolExecutor(max_workers=min(4, len(tiendas) or 1)) as ex:
        for prods, av in ex.map(una, tiendas):
            resultados += prods
            avisos += av
    if precio_max is not None:
        resultados = [p for p in resultados if p.precio is None or p.precio <= precio_max]
    resultados.sort(key=lambda p: -puntaje_busqueda(p, consulta))
    items = [{"url": p.url, "tienda": p.tienda, "nombre": p.nombre, "precio": p.precio, "moneda": p.moneda,
              "disponibilidad": p.disponibilidad, "imagen": p.imagenes[0] if p.imagenes else None,
              "calidad_ficha": calidad(p)["puntaje"], "puntaje": puntaje_busqueda(p, consulta)} for p in resultados]
    md = "\n".join(f"{i + 1}. [{x['nombre']}]({x['url']}) — {x['tienda']} — "
                   f"{_m(x['precio'], x['moneda'])} · ficha {x['calidad_ficha']}/100"
                   for i, x in enumerate(items))
    return {"resultados": items, "avisos": avisos, "markdown": md or "Sin resultados."}


@mcp.tool()
def ver_ficha(url: str) -> dict:
    """Ficha completa de un producto: fotos, precio (y precio de lista), stock, variantes, envío publicado,
    devoluciones, reseñas, medios de pago mencionados y qué le falta a la ficha. Incluye Markdown para mostrar."""
    p = _producto(url)
    return {"producto": p.a_dict(), "calidad": calidad(p), "markdown": ficha_md(p)}


@mcp.tool()
def cotizar_envio(url: str, codigo_postal: str, pais: str = "AR", variante_id: str | None = None,
                  cantidad: int = 1, provincia: str | None = None) -> dict:
    """Cotiza el envío real a un código postal. Disponible en tiendas Shopify (usa un carrito temporal aislado,
    sin datos personales ni pago). En otras tiendas devuelve solo el envío que publica la ficha."""
    p = _producto(url)
    if p.plataforma != "shopify" or not p.variantes:
        e = envio_elegido(p)
        return {"cotizado": False, "envios": [x.__dict__ for x in p.envios],
                "mensaje": "Esta tienda no permite cotizar desde afuera: " +
                           (f"publica envío desde {e.moneda or ''} {e.costo}." if e else "el costo se ve en su checkout.")}
    v = next((x for x in p.variantes if x.id == variante_id), None) or next((x for x in p.variantes if x.disponible), p.variantes[0])
    envios = cotizar_envio_shopify(dominio(url), v.id, cantidad, codigo_postal, pais, provincia)
    p.envios = envios
    return {"cotizado": True, "variante": v.nombre, "envios": [x.__dict__ for x in envios]}


@mcp.tool()
def comparar_productos(urls: list[str], codigo_postal: str | None = None, pais: str = "AR",
                       provincia: str | None = None) -> dict:
    """Compara productos de distintas tiendas: precio, envío, total, stock, devoluciones y calidad de la ficha.
    Con `codigo_postal` (y `provincia` si la tienda la pide, p. ej. en EE. UU.), cotiza el envío real en las
    tiendas que lo permiten. Marca el menor total."""
    prods, avisos = [], []
    for u in urls:
        try:
            p = _producto(u)
        except Exception as e:  # noqa: BLE001
            avisos.append(f"{u}: no se pudo leer ({e})")
            continue
        if codigo_postal and p.plataforma == "shopify" and p.variantes:
            try:
                cotizar_envio(u, codigo_postal, pais, provincia=provincia)
            except Exception as e:  # noqa: BLE001
                avisos.append(f"{p.tienda}: no se pudo cotizar el envío ({str(e)[:160]})")
        prods.append(p)
    c = comparar(prods)
    c["avisos"] = avisos + c["avisos"]
    c["markdown"] = comparacion_md(c)
    return c


@mcp.tool()
def preparar_compra(url: str, cantidad: int = 1, variante_id: str | None = None) -> dict:
    """Deja la compra lista para que la persona la confirme y pague ella misma: devuelve un resumen
    (producto, variante, cantidad, precio, envío conocido, medios de pago) y un enlace que abre el carrito
    o la ficha en la tienda. El asistente debe mostrar el resumen y el enlace; no completa el pago."""
    p = _producto(url)
    base = dominio(url)
    v = None
    if p.variantes:
        v = next((x for x in p.variantes if x.id == variante_id), None)
        if v is None:
            disponibles = [x for x in p.variantes if x.disponible is not False]
            if len(disponibles) > 1 and not variante_id:
                return {"listo": False, "mensaje": "Hay que elegir variante antes de preparar la compra.",
                        "variantes": [x.__dict__ for x in disponibles]}
            v = disponibles[0] if disponibles else p.variantes[0]
    if p.plataforma == "shopify" and v and v.id and v.id.isdigit():
        enlace, tipo = carrito_shopify(base, v.id, cantidad), "checkout con el producto cargado"
    elif p.plataforma == "woocommerce" and v and v.id and v.id.isdigit():
        enlace, tipo = carrito_woocommerce(base, v.id, cantidad), "carrito con el producto agregado"
    else:
        enlace, tipo = url, "ficha del producto (agregalo al carrito ahí)"
    precio = v.precio if v and v.precio is not None else p.precio
    e = envio_elegido(p)
    resumen = {"producto": p.nombre, "tienda": p.tienda, "variante": v.nombre if v else None, "cantidad": cantidad,
               "precio_unitario": precio, "moneda": p.moneda, "subtotal": round(precio * cantidad, 2) if precio else None,
               "envio": e.costo if e else None, "envio_detalle": (e.servicio or e.fuente) if e else "se calcula en el checkout",
               "disponibilidad": (("en stock" if v.disponible else "sin stock") if v and v.disponible is not None else p.disponibilidad),
               "devoluciones": p.devoluciones, "medios_pago_mencionados": p.medios_pago}
    pasos = [f"Abrí el enlace: {tipo}.",
             "Revisá producto, variante, cantidad, precio final y costo de envío en la página de la tienda.",
             "Completá tus datos y pagá ahí con el medio que elijas (tarjeta, Mercado Pago, Stripe, PayPal...). "
             "Las validaciones de tu banco o billetera son tuyas: el asistente no participa del pago.",
             "Guardá el comprobante y el número de pedido que te da la tienda."]
    md = (f"**Compra preparada — {p.nombre}** ({p.tienda})\n\n"
          + (f"Variante: {resumen['variante']} · " if resumen["variante"] else "")
          + f"Cantidad: {cantidad} · Subtotal: {p.moneda or ''} {resumen['subtotal']} · "
          + f"Envío: {resumen['envio'] if resumen['envio'] is not None else resumen['envio_detalle']}\n\n"
          + f"[Ir a la tienda para confirmar y pagar]({enlace})\n\n" + "\n".join(f"{i + 1}. {s}" for i, s in enumerate(pasos)))
    return {"listo": True, "resumen": resumen, "enlace": enlace, "tipo_enlace": tipo, "pasos": pasos, "markdown": md}


def main():
    a = argparse.ArgumentParser(prog="mcp-compras")
    a.add_argument("--http", action="store_true")
    a.add_argument("--host", default="127.0.0.1")
    a.add_argument("--port", type=int, default=8000)
    x = a.parse_args()
    if not x.http:
        mcp.run()
        return
    try:
        mcp.run(transport="streamable-http", host=x.host, port=x.port)
    except TypeError:
        mcp.settings.host, mcp.settings.port = x.host, x.port
        mcp.run(transport="streamable-http")


if __name__ == "__main__":
    main()
