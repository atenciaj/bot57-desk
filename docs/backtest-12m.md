# Backtest 12 meses · BOT57

Datos: Binance Vision, `futures/um`, BTCUSDT 5m + métricas con OI cada 5 min.
Periodo: **2025-12-01 → 2026-11-30** (105.120 velas, 365 días).

Motor: `backtest57.py`. Reutiliza `liqmap.zones` (la misma función que el bot)
para que el mapa del backtest y el del live no puedan divergir. Todo es as-of:
en la vela *i* solo se usan datos con timestamp ≤ *i*. El límite se considera
llenado si el precio toca el nivel en las 6 velas siguientes (30 min, como el
live); el stop se evalúa antes que el objetivo dentro de cada vela.

## Resultado principal

| Prueba | n | acierto | R medio | R total | PF |
|---|---:|---:|---:|---:|---:|
| Base (stop 0,5-1,2 % · R:R ≥ 2) | 771 | 49,7 % | **−0,178** | −137,2 | 0,71 |
| Base **sin costes** | 771 | 49,7 % | **+0,003** | +2,6 | 1,01 |
| Control: niveles aleatorios | 1.181 | 54,0 % | −0,095 | −112,4 | 0,83 |
| Control: nivel espejo (misma geometría, lado opuesto) | 1.024 | 18,2 % | −0,843 | −863,1 | 0,17 |

**Sin costes el sistema es una moneda al aire** (+0,003R, PF 1,01). Con costes
reales pierde 0,18R por operación. El coste por operación, medido en R, es de
~0,24R en las perdedoras: 0,02 % + 0,05 % de comisión, 0,05 % de slippage en el
stop, sobre un riesgo del 0,5 %.

Por meses: 11 de 12 negativos (solo 2026-09 con +0,029). Peor: 2026-10 (−0,543).

## Markout: ¿el nivel predice algo?

Desplazamiento del precio a favor desde el fill, en puntos base, sin stop ni objetivo:

| horizonte | media | mediana | t |
|---|---:|---:|---:|
| +5 min | +0,66 pb | +2,11 pb | 0,87 |
| +25 min | +2,17 pb | +3,22 pb | 1,49 |
| +75 min | −0,15 pb | +3,32 pb | −0,07 |
| +150 min | −1,77 pb | +1,64 pb | −0,61 |
| +5 h | +0,31 pb | +0,85 pb | 0,08 |

La reacción existe y es positiva al principio (mediana +3,2 pb a los 25 minutos),
pero **no es estadísticamente significativa y es 7 veces menor que el coste de
ida y vuelta (14 pb)**. No hay información suficiente para pagar la ejecución.

## Sensibilidad (exploratoria, no validación)

| Configuración | n | R medio | PF |
|---|---:|---:|---:|
| stop 1,0-1,6 % · R:R 2 | 368 | −0,032 | 0,94 |
| stop 1,5-2,5 % · R:R 2 | 142 | −0,007 | 0,98 |
| stop 1,0-1,6 % · R:R 3 | 159 | −0,010 | 0,98 |
| stop 1,0-1,6 % · R:R 1,5 | 491 | −0,099 | 0,82 |
| base sin parcial | 729 | −0,179 | 0,80 |

Ampliar el stop mejora porque diluye el coste (mismo coste absoluto sobre un
riesgo mayor), no porque la señal mejore: en el mejor caso queda en tablas. Con
esta rejilla se pueden fabricar celdas positivas cambiando varios parámetros a la
vez, pero eso es sobreajuste, no evidencia.

## Conclusión

La hipótesis, tal como está implementada, **no supera el coste de ejecución**. El
mapa aporta algo de dirección (el control espejo es mucho peor: −0,843R), pero la
magnitud es de pocos puntos base y el coste de ida y vuelta es de 14 pb.

Para que esto cambie hace falta una de tres, y ninguna es un parámetro:

1. **Menos coste**: ejecución maker en todo el ciclo, o comisiones por debajo de
   0,01 % por lado.
2. **Más señal**: sustituir la atribución por color de vela por volumen taker y
   calibrar contra liquidaciones reales (`forceOrder`).
3. **Otro objetivo**: dejar de usar R:R ≥ 2 con stop de 0,5 %. El markout sugiere
   que el movimiento típico son 3-5 pb, así que un objetivo realista estaría a esa
   escala, no a 1-3 %.

## Reproducir

```bash
python backtest/fetch_vision.py --months 2025-12 2026-11   # 377 ficheros, 25 MB
python backtest/backtest57.py --months 2025-12 2026-11
python backtest/diag57.py                                  # costes vs señal
python backtest/sweep57.py                                 # rejilla de sensibilidad
```
