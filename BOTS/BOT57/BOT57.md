# BOT57 · límites en niveles 100x · BTC 5m

Bot **paper/forward** en testnet. Coloca órdenes **LIMIT** en el nivel 100x más
fuerte y espera el fill; no entra a mercado.

## Idea

BOT57 identifica en **BTCUSDT 5m** el pool de liquidación 100x con mayor peso
(`score × cubos`) y deja una orden límite en su borde:

- **LONG** en el borde superior de un pool de longs debajo del precio, dentro del
  rango de las últimas 96 velas de 5 m.
- **SHORT** en el borde inferior de un pool de shorts encima del precio, dentro
  del rango. El SHORT siempre queda por encima del LONG (separación mínima
  0,25 %); si no hay rango o no se cumple, no hay señal.
- Los límites pendientes se **recalculan cada 15 s** contra el mapa 100x actual:
  si el nivel se movió más de 0,12 %, se cancela y se recoloca; si sigue vigente,
  solo se actualizan stop/TP y el plan. Al llenarse, deja de recalcularse.
- Solo coloca la orden cuando el precio está a **≤ 0,6 %** del nivel.
- La orden queda **GTC** esperando; si no se llena en **30 min**, se cancela.
- Al llenarse, el adaptador live coloca el **stop** detrás de la zona y el
  **take profit** en el pool 100x opuesto.
- Puede haber **LONG y SHORT a la vez**, uno por lado, con hedge mode.
- Al ejecutarse el fill, el DESK marca la vela y el precio con `L` o `S` y la hora
  exacta del exchange; `state/live.json` guarda esa hora en `opened_ts`.
- El **rango** se guarda en `state/live.json["range"]` y el DESK lo dibuja como
  banda de fondo; su etiqueta indica `S>L`.

El nivel 100x es **fuente de liquidez**, no apalancamiento. La posición se abre
con 5x como máximo y el stop queda a 0,5–1,2 %, lejos de la liquidación real.

## Reglas añadidas desde la guía de mapas de liquidación

Aplicadas el 7-dic-2026 sobre la guía de extracción y operativa. Las cuatro son
verificables y reversibles por `config.json`:

| Regla | Clave | Qué hace |
|---|---|---|
| Asimetría largos/cortos | `regime` | Lee tendencia en 1 h (EMA 200 + pendiente). Sesgo alcista: solo largos; bajista: solo cortos; neutro: ambos. Falla abierto si no hay datos. |
| Objetivo en niveles bajos | `target_tiers` | El TP puede ser un pool de 50x o 25x, no solo el 100x opuesto. Toma el clúster denso más cercano que cumpla `min_rr`. |
| Coste medido en R | `max_cost_r` | Calcula comisión + slippage de ida y vuelta como fracción del riesgo y descarta la señal si supera el tope. |
| Un pool, una operación | `pool_dedup_pct` | El segundo toque del mismo pool no se opera, aunque pase el cooldown. |

Además: `min_rr` sube de 1,2 a 2,0 y el stop mínimo de 0,15 % a 0,50 %. Con
0,14 % de fricción por ida y vuelta, un stop de 0,2 % convertía el coste en el
70 % del riesgo; a 0,5 % baja al 28 %. Sin clúster denso del lado opuesto ya no
se inventa un objetivo a 1,2R: la señal se descarta.

`python bot57.py --selftest` cubre las cuatro reglas, el objetivo por tiers y la
ausencia de objetivo sintético.

## Archivos

- `bot57.py` — motor de señales, paper trading y estado.
- `testnet57.py` — adaptador live testnet con órdenes LIMIT y hedge.
- `config.json` — riesgo y parámetros.
- `state/paper.json` — posiciones y PnL paper.
- `state/live.json` — posiciones, límites pendientes y estado live.
- `state/testnet57.pid` — PID del loop live.

## Uso

```bash
python bot57.py --scan       # pools 100x y límites propuestos
python bot57.py --once       # un ciclo paper
python bot57.py --paper --loop 60
python bot57.py --status
python bot57.py --selftest

python testnet57.py --check       # claves, hedge, balance
python testnet57.py --once        # un ciclo live testnet
python testnet57.py --loop 15     # loop live / limpieza de límites
python testnet57.py --reset-entries  # cancela límites, cierra posiciones y limpia estado
```

## Salidas en el exchange (stop y objetivo)

| Orden | Tipo | Disparo | Clave |
|---|---|---|---|
| Stop | `STOP_MARKET` | `MARK_PRICE` + `priceProtect` | `stop_working_type` |
| Objetivo | `LIMIT` en reposo en el pool | precio alcanzado, fill maker | `tp_mode: "limit"` |
| Objetivo (alternativa) | `TAKE_PROFIT_MARKET` | `CONTRACT_PRICE` (último negociado) | `tp_mode: "trigger"` |

El stop va contra el precio de marca a propósito: evita que una mecha fina en el
libro saque la posición. El objetivo va como orden límite en reposo en el nivel
del pool: se llena a ese precio exacto, paga comisión maker (0,02 % frente a
0,05 %) y no persigue el precio a mercado cuando salta el disparo. En hedge mode
la reducción se hace por `positionSide`, no por `reduceOnly`.

Con `tp_mode: "trigger"` el objetivo vuelve a ser condicional y se dispara con el
último precio negociado (`CONTRACT_PRICE`), que es lo que conviene si se quiere
capturar la mecha sin depender del fill de una límite. El bot convierte solo los
TP condicionales que encuentre abiertos al arrancar con `tp_mode: "limit"`.

Si el TP del exchange desaparece, el bucle lo repone; si no puede, cierra a
mercado como red de seguridad.

## Prueba de vida

Cada pasada escribe `state/heartbeat57.json` con `ts`, `pid`, `loop` y el número
de posiciones y límites. Si el `ts` se queda viejo con el proceso vivo, el bucle
está atascado; si el proceso no existe, murió. El DESK ya lee ese archivo.

## Arranque con log

El `.vbs` arranca oculto con `pythonw` y no deja rastro. Para tener log:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "C:\Users\joseg\HERMES\BOTS\BOT57\start_testnet57.ps1"
```

Escribe `state/testnet57.log` sin búfer y `state/testnet57.err.log`. El PID queda
en `state/testnet57.pid`, así que `Cerrar BOT57 TESTNET.vbs` sigue sirviendo.

Reloj: este PC iba **6 s atrasado** y el venue devolvía `-1021 timestamp outside
recvWindow`. `testnet57.py` corrige el desfase leyendo `/fapi/v1/time` cada 10
minutos y usa `recvWindow` de 10 s. No hace falta tocar el reloj de Windows.

## Riesgo recomendado

| Parámetro | Valor | Por qué |
|---|---:|---|
| Capital | 500 USDT | cuenta de prueba |
| Riesgo por lado | 0,5 % = 2,50 USDT | sobrevive a rachas |
| Riesgo combinado | 1,0 % = 5,00 USDT | LONG + SHORT a la vez |
| Posiciones | 2 | una por lado, nunca dos del mismo lado |
| Apalancamiento | 5x aislado | el stop queda lejos de la liquidación |
| Notional por lado | máx. 500 USDT | margen 100 USDT por lado |
| Stop | 0,50 %–1,20 % | debajo/encima de la mecha y fuera del clúster |
| Objetivo | ≥ 2R | en el pool 100x/50x/25x más cercano que lo cumpla |
| Coste | ≤ 0,35R | comisión y slippage de ida y vuelta sobre el riesgo |
| Parcial | 50 % a 1R | asegura una parte |
| Break-even | tras el parcial | reduce el riesgo a cero |
| Pérdida diaria | 2 % = 10 USDT | corta el día |
| Operaciones/día | 4 | evita sobreoperar |
| Cooldown | 30 min por lado | no reentrar en la misma zona |
| Distancia a zona | máx. 2 % | solo niveles cercanos |
| Aproximación para limit | ≤ 0,6 % | espera el mejor momento |
| Vigencia del límite | 30 min | si no se llena, se cancela |
| Fuerza de zona | ≥ 2 cubos, score ≥ 5 | filtra ruido |

### Por qué no usar 100x de apalancamiento

A 100x, la liquidación está a ~0,5 % del precio. Cualquier ruido de 5 m puede
liquidar la posición antes de que el stop lógico se ejecute. BOT57 usa 100x solo
para **localizar** el nivel; la posición se abre a 5x y el stop queda a 0,15–0,8 %,
muy lejos de la liquidación real.

### LONG y SHORT al mismo tiempo

El motor de BOT57 mantiene dos lados independientes. Para ejecutarlos en
Binance hay que usar **modo hedge** (`dualSidePosition=true`), que es una
propiedad de **toda la cuenta**. No se puede activar en la cuenta actual sin
romper BOT55/BOT56, que operan en one-way.

Para testnet real de BOT57 hacen falta:

- una cuenta/subcuenta testnet separada;
- claves `BINANCE_TESTNET_KEY_BOT57` y `BINANCE_TESTNET_SECRET_BOT57`;
- `positionSide=LONG`/`SHORT` en cada orden;
- un adaptador de órdenes separado (`testnet57.py`).

No uses las claves actuales de BOT55/BOT56. BOT57 no cambia el modo de la
cuenta: si la cuenta BOT57 no está en hedge, se niega a abrir.

## Conectar la cuenta separada

1. Crea una cuenta/subcuenta en <https://demo.binance.com> (Futures →
   Demo Trading) o en el portal histórico <https://testnet.binancefuture.com>.
2. Genera una API key de futuros para ESA cuenta.
3. Rellena `C:\Users\joseg\HERMES\BOTS\BOT57\.env` con
   `BINANCE_TESTNET_KEY_BOT57` y `BINANCE_TESTNET_SECRET_BOT57`.
   No las pegues en el chat. También se aceptan en `BOT/.env`, pero el archivo
   separado evita mezclar cuentas.
   Si las claves son de `demo.binance.com`, añade también:
   `BINANCE_FUTURES_BASE_BOT57=https://demo-fapi.binance.com`
4. Comprueba:

```bash
python testnet57.py --check
python testnet57.py --enable-hedge   # solo si check dice hedge mode: False
python testnet57.py --once
python testnet57.py --loop 15
```

`--enable-hedge` solo actúa sobre las claves BOT57. No toca la cuenta de
BOT55/BOT56.

## Modo actual: cuenta compartida en hedge

BOT57 está usando la cuenta testnet que antes compartían BOT55/BOT56:

- BOT55: detenido y con `state/HALT`; ejecución automática en `false`.
- BOT56: detenido y con `state/HALT`.
- Cuenta: `dualSidePosition=true`.
- BOT57 lee las claves compartidas porque `BOT57/.env` tiene
  `BOT57_USE_SHARED_TESTNET=1`.
- La posición LONG y la SHORT pueden convivir; cada una tiene su stop y TP.

Si más adelante quieres volver a BOT56, primero hay que cerrar BOT57, devolver
la cuenta a one-way y quitar los `HALT`. No intentes correr BOT56 en hedge.

## Reglas que faltan antes de dinero real

1. Validar el mapa 100x con histórico de OI; Binance solo publica una ventana
   corta, no un año.
2. Medir al menos 100 señales forward y separar LONG/SHORT.
3. Añadir coste de funding y slippage al PnL.
4. Probar el modo hedge en una cuenta testnet separada.
5. Revisar que el stop se ejecute en huecos y velas rápidas.

## Lectura actual

BOT57 ya no espera una vela de barrido para entrar: selecciona el pool 100x de
mayor peso, coloca un límite en su borde cuando el precio se aproxima y espera
el fill. El fill es la confirmación de la orden; si no llega en 30 minutos, el
límite se cancela y el bot sigue escaneando.
