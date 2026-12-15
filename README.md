# mcp-compras

Servidor MCP para comprar en tiendas online desde el chat de IA. El asistente busca, muestra la
ficha de cada producto, compara precio y envío y deja el carrito listo. **La persona confirma y paga
en la página de la tienda o del medio de pago**: el asistente nunca ve ni pide datos de tarjeta,
contraseñas ni códigos.

## Qué hace

| Herramienta | Qué devuelve |
|---|---|
| `buscar_productos(consulta, tiendas)` | Resultados de una o varias tiendas, ordenados por relevancia y por **calidad de la ficha** |
| `ver_ficha(url)` | Fotos, precio y precio de lista, stock, variantes, envío, devoluciones, reseñas, cuotas y medios de pago |
| `cotizar_envio(url, codigo_postal)` | Costo de envío real a un código postal (tiendas Shopify) |
| `comparar_productos(urls, codigo_postal?)` | Tabla de precio, envío, total, stock y calidad; marca el menor total |
| `preparar_compra(url, cantidad, variante_id?)` | Resumen para confirmar y enlace al carrito o a la ficha |

Cada herramienta devuelve datos estructurados y un `markdown` listo para mostrar en el chat.

## Tiendas compatibles

| Plataforma | Búsqueda | Variantes y stock | Envío | Carrito precargado |
|---|---|---|---|---|
| Shopify | buscador interno | sí | cotización real por código postal | sí, abre el checkout con el producto |
| WooCommerce | Store API pública | sí | si la ficha lo publica | sí |
| Tiendanube | categorías y sitemap (su `robots.txt` veda el buscador) | sí, con cuotas sin interés | se ve en el checkout (su `robots.txt` veda la cotización) | ficha del producto |
| Cualquier otra | buscador, categorías o sitemap | si publica schema.org | si publica `shippingDetails` | ficha del producto |

**Mercado Libre** bloquea la lectura automatizada de sus páginas. Necesita su API oficial con el
inicio de sesión de la persona: queda para la versión 2.

## Por qué las buenas fichas ganan

El ranking combina relevancia (60%) y calidad de la ficha (40%). La calidad suma puntos por
descripción detallada, precio y moneda, 3 o más fotos, stock, marca, código GTIN o SKU, costo de
envío publicado, política de devolución y reseñas. Una tienda con fichas completas aparece primero.
Y `ver_ficha` le dice a cualquier tienda qué le falta: sirve también como diagnóstico para vendedores.

## Seguridad y buenos modales

- Sin datos de pago: el flujo termina en un enlace. Los medios de pago y sus validaciones (banco,
  billetera, 3-D Secure) los maneja la tienda o el procesador.
- Respeta `robots.txt` y espacia los pedidos a cada tienda (`MCP_COMPRAS_PAUSA`, 0,8 s por defecto).
- Si una tienda rechaza el acceso automatizado, el servidor lo informa y no insiste.
- La cotización de envío de Shopify usa un carrito temporal en una sesión aislada, sin datos personales.
- No convierte monedas ni inventa costos de envío: si no están publicados, lo dice.

## Uso

```bash
pip install -e .
mcp-compras                         # local (stdio)
mcp-compras --http --port 8000      # remoto: http://servidor:8000/mcp
docker build -t mcp-compras . && docker run -p 8000:8000 mcp-compras
```

Configuración para un asistente compatible con MCP:

```json
{"mcpServers": {"compras": {"command": "mcp-compras"}}}
```

Ejemplos de pedidos:

- "Buscame zapatillas urbanas de cuero talle 40 en bensimon.com.ar y otra.com.ar, y comparalas."
- "¿Cuánto sale el envío al 1425 de la segunda opción?"
- "Preparame la compra del talle 40."

## Pruebas

```bash
pip install -e ".[dev]" && pytest
```

## Próximas versiones

1. Mercado Libre con OAuth de la persona (búsqueda, envío por código postal y checkout propio).
2. Comercio agéntico nativo: tiendas con ACP o UCP para cerrar la compra con un token de pago
   delegado y la aprobación explícita de la persona.
3. Vista de ficha como interfaz dentro del chat (MCP Apps).
4. Historial de precios y alertas de baja.
