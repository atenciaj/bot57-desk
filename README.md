# BOT57 · niveles de liquidación 100x en BTC 5m

Bot de **paper/testnet** que coloca órdenes límite en el pool de liquidación 100x
de mayor peso del mapa propio, y un cockpit local (BOT DESK) para verlo.

No hay dinero real en ningún camino: las órdenes van a Binance Demo/Testnet y las
claves no necesitan permiso de retiro.

> Aviso: esto no es asesoramiento financiero ni una promesa de rentabilidad. La
> estrategia está sin validar en forward: el propio diseño dice que necesita
> ~100 señales antes de plantearse dinero real.

## Qué hay dentro

```
BOTS/
  BOT56/liqmap.py        mapa de pools 10x/25x/50x/100x desde OI + velas de Binance
  BOT57/
    bot57.py             motor: mapa, señales, riesgo, paper trading
    testnet57.py         adaptador real de testnet: límites GTC, hedge, stop/TP
    config.json          parámetros de riesgo y de señal
    BOT57.md             diseño completo, evidencia y límites
DESK/
  serve.py               servidor local del cockpit (http://127.0.0.1:8766)
  index.html, app.js     UI con gráfico (Lightweight Charts), plan y PnL
  DESK.md                contrato del panel y sus fases
```

`liqmap.py` también lo usa BOT57: es el modelo que convierte el open interest en
niveles estimados de liquidación. **Es una estimación, no posiciones reales**:
los exchanges no publican entradas ni precios de liquidación.

## Cómo se calcula el nivel

Cada aumento de open interest se atribuye a entradas nuevas (largos si el precio
subió, cortos si bajó) y se proyecta su precio de liquidación:

```
largo:  entrada × (1 − 1/L + mmr)
corto:  entrada × (1 + 1/L − mmr)
```

Con L = 100x y mmr = 0,5 %, el nivel queda a ±0,5 % del precio de entrada. Se
agrupa por cubos de precio y se exige confluencia entre niveles (100x + 50x +
25x) para considerar una zona "densa".

## Reglas de entrada

- Solo BTCUSDT, velas de 5m, rango operativo de las últimas 96 velas.
- **LONG** en el borde superior de un pool de largos por debajo del precio.
- **SHORT** en el borde inferior de un pool de cortos por encima del precio.
- Solo se coloca el límite si el precio está a ≤ 0,6 % del nivel; si no se llena
  en 30 min, se cancela. Los límites pendientes se recalculan cada 15 s.
- Filtro de tendencia 1h (EMA 200 + pendiente): alcista → solo largos; bajista →
  solo cortos; neutro → ambos. Falla abierto si no hay datos.
- Un pool ya operado no se repite (ventana de 24 h).

## Reglas de riesgo

| Parámetro | Valor | Por qué |
|---|---:|---|
| Riesgo por lado | 0,5 % = 2,5 USDT | sobrevive a rachas |
| Riesgo combinado | 1,0 % | LONG y SHORT a la vez |
| Apalancamiento | 5x aislado | el stop queda lejos de la liquidación |
| Stop | 0,50 %–1,20 % | fuera del clúster, no dentro |
| Objetivo | ≥ 2R | en el pool 100x/50x/25x más cercano que lo cumpla |
| Coste máximo | 0,35R | comisión + slippage de ida y vuelta |
| Parcial | 50 % a 1R | luego stop a break-even |
| Pérdida diaria | 2 % | corta el día |
| Operaciones/día | 4 | evita sobreoperar |

El coste manda: con 0,14 % de fricción por ida y vuelta (0,05 % de comisión por
lado + 0,02 % de slippage por lado), un stop de 0,2 % deja el 70 % del riesgo en
comisiones y exige ~77 % de aciertos a 1,2R. Con 0,5 % de stop el coste baja al
28 % del riesgo.

## Ejecutar

Sin dependencias externas: solo Python 3.11+ y la librería estándar.

```bash
# pruebas sin red ni claves
python BOTS/BOT57/bot57.py --selftest

# snapshot del mapa y límites propuestos (lee la API pública de Binance)
python BOTS/BOT57/bot57.py --scan

# paper trading en local
python BOTS/BOT57/bot57.py --paper --loop 60

# testnet real (necesita claves demo en BOTS/BOT57/.env)
cp BOTS/BOT57/.env.example BOTS/BOT57/.env    # y rellenar
python BOTS/BOT57/testnet57.py --check
python BOTS/BOT57/testnet57.py --loop 15

# cockpit local
python DESK/serve.py --port 8766              # http://127.0.0.1:8766
```

O doble clic en **`Abrir BOT DESK.vbs`** (raíz del repo): arranca el panel sin
ventana de consola, espera a que responda y abre el navegador. Es idempotente:
si el puerto 8766 ya escucha, no duplica procesos.

El DESK resuelve dónde está el bot en este orden: `../BOT57` (el árbol de
trabajo, junto al repo) → `BOT57/` dentro del repo → `BOTS/BOT57/` (la copia
congelada). Así el panel muestra el bot que de verdad está operando y no el
snapshot del repo. Si solo tienes la copia congelada, el panel arranca igual pero
avisará de que no hay heartbeat.

Las claves de testnet se crean en <https://demo.binance.com> (Futures → Demo
Trading) o en el portal antiguo <https://testnet.binancefuture.com>. La cuenta
debe estar en **modo hedge** (`dualSidePosition=true`); el adaptador se niega a
operar si no lo está, porque cambiarlo afecta a toda la cuenta.


## BOT55AI en lugar de BOT55

El panel resuelve la tarjeta BOT55 contra la carpeta **`Bot55AI`** (junto al
DESK/repo) y solo cae al BOT55 antiguo si no la encuentra. Bot55AI debe tener
`bot55ai.py` y `config.json`; el DESK lee `state/status.json`,
`state/trades.jsonl` y `state/HALT`, lo arranca con
`python bot55ai.py --config config.json` y lo para con el PID de
`state/bot.pid`. Los botones HALT/Reanudar bloquean o permiten nuevas entradas
y Flatten cierra el símbolo configurado. En el gráfico los marcadores salen
como `55AI L/S`.

## Lo que este repo no incluye

- Claves, `.env`, historial de operaciones y estado local (`state/`): ignorados.
- BOT55 y BOT56 completos. El DESK los muestra vacíos si no están; solo se
  publica `liqmap.py`, que es el modelo compartido.

## Créditos y licencia

- Gráfico: [Lightweight Charts](https://github.com/tradingview/lightweight-charts)
  de TradingView, Apache-2.0.
- Datos: API pública de Binance USDⓈ-M (`/fapi/v1/klines`,
  `/futures/data/openInterestHist`) y testnet para las órdenes.
- Código: MIT, ver `LICENSE`.
