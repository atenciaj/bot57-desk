# BOT DESK · cockpit + control

Panel local para mirar y gobernar BOT55 y BOT56 en testnet, y para ver la
operación de BOT57 (abierta y sus límites). Los controles exigen confirmación;
las claves viven solo en el servidor.

## Arrancar

- Escritorio: doble clic en **BOT DESK**.
- `BOT56.vbs` del Escritorio ahora abre este DESK en BTC 5 m; el panel viejo
  de BOT56 (`:8765`) queda solo como respaldo/API.
- Abre: <http://127.0.0.1:8766>
- Parar: **Cerrar BOT DESK**.
- Consola:

```bash
cd C:\Users\joseg\AppData\Local\hermes\profiles\quant\workspace\BOT-PROYECTO\DESK
python serve.py --port 8766
```

## Paneles y pantalla completa

- **Ocultar watchlist**: botón `‹` en la cabecera del panel o tecla `[`.
  Queda una pestaña fina en el borde izquierdo para recuperarla.
- **Ocultar panel derecho**: botón `›` en la barra `PANEL` o tecla `]`.
  Pestaña en el borde derecho para recuperarlo.
- El estado de ambos paneles se guarda en `localStorage` (`desk.panels`) y se
  respeta al recargar.
- **Maximizar el gráfico**: `⛶` en la barra del gráfico o tecla `F`. El gráfico
  ocupa todo el ancho bajo la cabecera; se mantienen visibles la barra superior
  (símbolo, temporalidad, vistas) y la barra de herramientas.
- **Maximizar un panel secundario**: `⛶` en su cabecera, junto al selector de
  par. En diseños 2 y 4 cada gráfico se maximiza por separado.
- `Esc` devuelve todo a su sitio.

## Qué muestra

- Gráfico de velas con **Lightweight Charts** (TradingView, Apache 2.0).
- Watchlist: BTC + los 9 pares de BOT55, con precio y cambio 24 h.
- Velas 1 m / 5 m / 15 m / 1 h / 4 h.
- **Entrada ejecutada**: se marca en el gráfico con `L` (long) o `S` (short)
  en la vela y el precio exactos del fill, con la hora `HH:MM:SS` tomada del
  `updateTime` de la orden.
- **Zoom del gráfico central**: botones `−`, `+` y `Ajustar`, rueda del ratón
  y atajos `+`, `-`, `0`. El zoom cambia la cantidad de velas visibles (60–1500)
  y conserva dibujos, liquidez y plan; se guarda en `localStorage`.
- **Lupa 2×**: botón `Lupa` en la barra de herramientas. Actívala y mueve el
  cursor sobre el gráfico: un círculo amplía la zona bajo el puntero sin cambiar
  la escala ni los datos. Se desactiva con el mismo botón o al elegir otra
  herramienta de dibujo.
- EMA 50/200, Donchian 55 y ADX.
- Marcadores de señales: `55 L/S` en cian y `56 L/S` en ámbar.
- **Liquidez**: mapa de calor y perfil del modelo propio de OI, con tiers
  10x/25x/50x/100x, `All`, etiquetas `#`/`%` y lista de zonas. Se calcula para
  cualquier símbolo del watchlist (incluido HYPEUSDT); el motor usa OI de 5 m
  aunque el gráfico esté en 1 m.
- BOT55: estado, equity virtual, riesgo por operación, posiciones y último scan.
- BOT56: estado, equity testnet, PnL, acierto, posición y último scan.
- **BOT57**: estado hedge, posiciones abiertas y **órdenes límite pendientes**,
  entrada, stop/target, parcial, PnL abierto, mark y PID. Se alimenta de
  `BOT57/state/live.json`; no tiene botones de control en el DESK.
- **BOT57 sobre el gráfico**: entrada límite antes del fill, SL, TP y la banda
  del pool 100x de mayor peso (`score × cubos`). Se dibuja en BTC para todas las
  temporalidades (1 m, 5 m, 15 m, 1 h y 4 h); el límite va punteado y la
  posición abierta con línea sólida.
- **Rango BOT57**: banda tenue entre el mínimo y el máximo de las últimas 96
  velas de 5 m. El DESK la etiqueta `RANGO · S>L`; los LONG se buscan dentro del
  rango por debajo del precio y los SHORT por encima, siempre con SHORT > LONG.
- **Plan BOT56**: entrada, SL, primer parcial y TP; zona de riesgo/beneficio
  sobre las velas, etiquetas con precio y distancia %, R:R, riesgo y beneficio
  en USD, y un mini gráfico del movimiento reciente con los mismos niveles.
- Señales recientes de ambos bots.
- Saldo y posiciones de la cuenta testnet compartida; BOT57 también la usa en
  hedge.

Refresco: overview cada 5 s; velas y mapa 100x cada 10 s (el servidor cachea la
liquidez 10 s). Los límites de BOT57 se **recalculan cada 15 s**: si el nivel
100x cambia más de 0,12 %, se cancela y se recoloca; si no, se actualizan
stop/TP. Caducan a los 30 min y el loop live los cancela/elimina en su siguiente
pasada de 15 s.

## Controles

Cada tarjeta tiene **Iniciar**, **Parar**, **HALT/Reanudar** y **Flatten**.
Toda acción pide escribir `CONFIRMAR` en un modal y queda en la auditoría.

- **Iniciar**: arranca el loop en testnet; no abre una operación hasta que haya
  señal.
- **Parar**: mata el proceso; una posición abierta conserva su stop en el
  exchange.
- **HALT**: bloquea entradas nuevas; no cierra la posición.
- **Reanudar**: quita el HALT.
- **Flatten**: cierra a mercado las posiciones del bot y cancela sus órdenes.
  Es irreversible.

El servidor solo acepta peticiones locales (`127.0.0.1`/`localhost`) y valida
`Origin`/`Referer`. Las claves no se envían al navegador.

## Rendimiento

Pestaña **Rendimiento**: PnL realizado por bot en 30/90/365 días, operaciones,
acierto, profit factor, drawdown máximo, barras diarias y últimas operaciones.
Incluye **BOT57**: lee `BOT57/state/live.json["trades"]`, añade **PnL abierto**
de sus posiciones vivas y registra los cierres por stop/TP del exchange.
BOT55 solo mostrará historial cuando su ledger tenga trades ejecutados; hoy su
tabla `trades` está vacía y el panel lo dice explícitamente.

## Alertas

Pestaña **Alertas** con campana y contador de no leídas. El motor evalúa cada
overview y registra:

- señales nuevas de BOT55/BOT56;
- arranque, parada, HALT y reanudación;
- latido perdido (`stale_sec`);
- cambios de posición;
- pérdida diaria (`daily_loss_pct`) y drawdown (`max_dd_pct`).

Se guardan en `state/alerts.json`; se pueden marcar como leídas. Los umbrales
están en `config.json`. No se envían avisos fuera de la máquina: Telegram queda
desactivado (`telegram: false`) para no duplicar los avisos de los bots.

## Arquitectura

- `serve.py`: servidor local, endpoints `/api/overview`, `/api/candles`,
  `/api/markers`, `/api/liquidity` (tiers 10/25/50/100 + `all`), `/api/pnl`,
  `/api/alerts`, `/api/alerts/read`, `/api/control`.
- `index.html`, `styles.css`, `app.js`: frontend.
- `app.js` dibuja el plan de BOT56 sobre el canvas: zonas entrada→SL y
  entrada→TP, líneas y etiquetas; `#planSpark` resume el precio de las últimas
  120 velas con los mismos niveles.
- El plan se calcula en `BOT56/app.py` (`bot_data()["plan"]`) y llega por
  `/api/overview`; el stop real de una posición abierta se toma de
  `state/testnet_state.json` (`stop_price`) y, si aún no existe, del modelo
  (2,2 % largo / 2,1 % corto).
- `lightweight-charts.standalone.production.js`: librería local.
- Lee `BOT/state/heartbeat.json`, `BOT/state/ledger.db`,
  `BOT56/state/ledger.db` y `BOT56/state/testnet_state.json`.
- El saldo/posiciones de testnet se leen en el servidor con las claves de
  `BOT/.env`; el navegador nunca las recibe.
- Los datos de velas son públicos de `fapi.binance.com`.

## Nivel 3.1

- **Layouts 1 / 2 / 4**: uno, dos o cuatro gráficos. El primario conserva
  dibujos y herramientas; los secundarios tienen su propio selector de símbolo
  y timeframe y cargan sus propias velas.
- **Plantillas**: selector con BTC scalp 5m, BTC liquidez 15m, ETH swing 4h
  y XRP 1h; **Guardar** crea una plantilla con símbolo, timeframe e indicadores.
- **Dibujos**: Cursor, Nivel horizontal, Tendencia de dos clicks y Borrar.
  Se guardan por símbolo/timeframe en `localStorage`. Hoy se dibujan en el
  gráfico primario; los secundarios son de lectura.
- **Indicadores**: EMA 50/200 y Donchian 55 en el primario; EMA en los
  secundarios. Se pueden apagar sin recargar.
- El layout y los símbolos de los paneles se guardan en `localStorage`.

## Límites

- Los controles son solo para **testnet**. No hay ruta a la cuenta real.
- Los gráficos secundarios son de lectura: no tienen dibujos ni herramientas.
- Los marcadores de BOT55 se anclan a la vela más cercana; su señal real es de
  4 h, así que en 5/15 m aparecen como referencia, no como entrada exacta.
- La liquidez es un **modelo OI-delta**: no son posiciones reales ni el heatmap
  propietario de Trading Different/Coinglass. Se dibuja sobre el gráfico
  primario; los secundarios no tienen capa de liquidez.
- El plan de BOT56 se dibuja solo cuando el gráfico muestra el símbolo del bot
  (`BTCUSDT`); en otro símbolo, la tarjeta muestra los niveles y el mini gráfico
  indica que hay que abrir BTC. El TP es el `far` de la señal; el primer parcial
  (`first`) puede coincidir con el TP.
- La cuenta testnet es compartida entre BOT55, BOT56 y BOT57; el equity de cada
  tarjeta es virtual e independiente. BOT57 opera en hedge y puede tener LONG y
  SHORT a la vez.
- No es un clon de la interfaz propietaria de TradingView; usa su librería open
  source y un diseño propio.

## Siguiente fase

Notificaciones externas opcionales (Telegram) y programación de resúmenes; la
ejecución seguirá siendo solo desde esta máquina.
