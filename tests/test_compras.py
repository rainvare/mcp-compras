import json

import pytest

from mcp_compras import servidor
from mcp_compras.evaluar import calidad, comparar, comparacion_md, ficha_md, puntaje_busqueda
from mcp_compras.ficha import Envio, Producto, Variante, detectar_pagos, extraer
from mcp_compras.tiendas import completar_tiendanube

LD = {
    "@context": "https://schema.org", "@type": "Product", "name": "Mate de calabaza forrado",
    "description": "Mate artesanal de calabaza forrado en cuero vacuno, con virola de alpaca. " * 5,
    "brand": {"@type": "Brand", "name": "Pampa"}, "sku": "MT-01", "gtin13": "7790000000001",
    "image": ["https://t.com/a.jpg", "https://t.com/b.jpg", "https://t.com/c.jpg"],
    "aggregateRating": {"ratingValue": "4,6", "reviewCount": "38"},
    "offers": {"@type": "Offer", "price": "25.000,50", "priceCurrency": "ARS", "availability": "https://schema.org/InStock",
               "itemCondition": "https://schema.org/NewCondition",
               "shippingDetails": {"@type": "OfferShippingDetails", "shippingRate": {"value": 4500, "currency": "ARS"},
                                   "shippingDestination": {"addressCountry": "AR"},
                                   "deliveryTime": {"handlingTime": {"minValue": 1, "maxValue": 2}, "transitTime": {"minValue": 2, "maxValue": 5}}},
               "hasMerchantReturnPolicy": {"returnPolicyCategory": "https://schema.org/MerchantReturnFiniteReturnWindow",
                                           "merchantReturnDays": 30, "returnFees": "https://schema.org/FreeReturn"}}}
HTML = f'<html><head><script type="application/ld+json">{json.dumps(LD)}</script></head><body>Pagá con Mercado Pago o PayPal. Visa y Mastercard.</body></html>'


def test_extrae_ficha_completa():
    p = extraer(HTML, "https://tienda.com.ar/productos/mate")
    assert p.nombre == "Mate de calabaza forrado" and p.precio == 25000.5 and p.moneda == "ARS"
    assert p.marca == "Pampa" and p.gtin == "7790000000001" and p.rating == 4.6 and p.resenas == 38
    assert p.envios[0].costo == 4500 and p.envios[0].dias_min == 3 and p.envios[0].dias_max == 7
    assert p.devoluciones == "30 días para devolver, devolución gratis"
    assert {"Mercado Pago", "PayPal", "Tarjetas"} <= set(p.medios_pago)
    assert calidad(p)["puntaje"] == 100


def test_solo_opengraph_y_sin_producto():
    og = ('<meta property="og:title" content="Termo 1L"><meta property="product:price:amount" content="19999">'
          '<meta property="product:price:currency" content="ARS">')
    p = extraer(f"<html><head>{og}</head></html>", "https://x.com/p/termo")
    assert p.nombre == "Termo 1L" and p.precio == 19999 and "opengraph" in p.fuente_datos
    assert extraer("<html><body>Hola</body></html>", "https://x.com/") is None


def test_pagos_sin_falsos_positivos():
    assert "MODO" not in detectar_pagos("de modo que llegue rápido; camisa striped")
    assert "Stripe" not in detectar_pagos("camisa striped")
    assert "MODO" in detectar_pagos("Pagá con MODO y obtené descuentos")


def test_tiendanube_variantes_stock_y_cuotas():
    vs = [{"product_id": 7, "id": 1, "option0": "Negro", "option1": "38", "price_number": 1000, "available": True, "stock": 2,
           "installments_data": json.dumps({"Pago Nube": {"3": {"without_interests": True}, "6": {"without_interests": False}}})},
          {"product_id": 7, "id": 2, "option0": "Negro", "option1": "39", "price_number": 1200, "available": False, "stock": 0}]
    otro = [{"product_id": 9, "id": 3, "price_number": 5, "available": True}]
    h = ("<script>LS.product = {\n id : 7, name: 'X'}</script>"
         f"<div data-variants=\"{json.dumps(otro).replace(chr(34), '&quot;')}\"></div>"
         f"<form data-variants=\"{json.dumps(vs).replace(chr(34), '&quot;')}\"></form>")
    p = completar_tiendanube(h, Producto(url="https://t.com/productos/x/", tienda="t.com", nombre="X"))
    assert [v.nombre for v in p.variantes] == ["Negro / 38", "Negro / 39"]
    assert p.precio == 1000 and p.stock == 2 and p.cuotas == "hasta 3 cuotas sin interés con Pago Nube"


def _p(tienda, precio, envio=None, moneda="ARS", **kw):
    return Producto(url=f"https://{tienda}/p/x", tienda=tienda, nombre="Mate", precio=precio, moneda=moneda,
                    envios=[Envio(costo=envio, moneda=moneda)] if envio is not None else [], disponibilidad="en stock", **kw)


def test_comparar_elige_menor_total_y_avisa():
    c = comparar([_p("a.com", 100, 50), _p("b.com", 120, 0), _p("c.com", 90)])
    assert c["mejor_total"] == "https://b.com/p/x"
    assert any("no publican el costo de envío" in a for a in c["avisos"])
    assert "★" in comparacion_md(c)
    c2 = comparar([_p("a.com", 100, 5), _p("b.com", 10, 1, moneda="USD")])
    assert c2["mejor_total"] is None and any("monedas" in a for a in c2["avisos"])


def test_ranking_premia_buena_ficha():
    buena = extraer(HTML, "https://a.com/productos/mate")
    pobre = _p("b.com", 20000)
    pobre.nombre = "Mate de calabaza"
    assert puntaje_busqueda(buena, "mate calabaza") > puntaje_busqueda(pobre, "mate calabaza")
    assert "Ver en la tienda" in ficha_md(buena)


def test_preparar_compra_pide_variante_y_arma_carrito(monkeypatch):
    p = _p("shop.com", 50, 10, moneda="USD", variantes=[Variante(id="111", nombre="S", precio=50, disponible=True),
                                                         Variante(id="222", nombre="M", precio=55, disponible=True)])
    p.plataforma = "shopify"
    monkeypatch.setattr(servidor, "_producto", lambda u: p)
    r = servidor.preparar_compra(p.url)
    assert r["listo"] is False and len(r["variantes"]) == 2
    r = servidor.preparar_compra(p.url, cantidad=2, variante_id="222")
    assert r["enlace"] == "https://shop.com/cart/222:2" and r["resumen"]["subtotal"] == 110
    texto = json.dumps(r, ensure_ascii=False).lower()
    assert "contraseña" not in texto and "cvv" not in texto and "el asistente no participa del pago" in texto
