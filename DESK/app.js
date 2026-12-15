const $ = id => document.getElementById(id);
const fmt = (n, d = 2) => Number(n).toLocaleString('en-US', {minimumFractionDigits: d, maximumFractionDigits: d});
const money = v => (Number(v) >= 0 ? '+' : '') + '$' + fmt(Number(v), 2);
const esc = s => String(s ?? '').replace(/[&<>]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;'}[c]));
const base = s => s.replace('USDT','');
/* Escribe HTML sólo si cambió: las listas se refrescan cada 5 s y repintarlas
   idénticas produce titileo visible sin aportar nada. */
const setHTML = (el, html) => { if (el && el.__html !== html) { el.__html = html; el.innerHTML = html; } };
// Actualiza en sitio: si el nodo y sus hijos tienen la misma forma, cambia sólo
// el texto y los atributos. Reemplazar el nodo (aunque sea pequeño) es un frame
// en blanco cada refresco, y eso es lo que se ve como titileo.
const morphNode = (a, b) => {
  if (!a || !b || a.nodeName !== b.nodeName) { if (a) a.replaceWith(b); return; }
  for (const at of Array.from(b.attributes || [])) {
    if (a.getAttribute(at.name) !== at.value) a.setAttribute(at.name, at.value);
  }
  for (const at of Array.from(a.attributes || [])) {
    if (!b.hasAttribute(at.name)) a.removeAttribute(at.name);
  }
  const ac = Array.from(a.childNodes), bc = Array.from(b.childNodes);
  const sameShape = ac.length === bc.length && ac.every((n, i) => n.nodeType === bc[i].nodeType);
  if (!sameShape) { a.replaceWith(b); return; }
  for (let i = 0; i < bc.length; i++) {
    if (bc[i].nodeType === 3) { if (ac[i].nodeValue !== bc[i].nodeValue) ac[i].nodeValue = bc[i].nodeValue; }
    else if (bc[i].nodeType === 1) morphNode(ac[i], bc[i]);
  }
};
// Como setHTML, pero para listas: reemplaza sólo las filas cuyo HTML cambió.
// Un innerHTML completo borra y recrea todos los nodos, y cada recreación es un
// frame en blanco = parpadeo visible.
const setList = (el, html) => {
  if (!el) return;
  const sig = html == null ? '' : String(html);
  if (el.__listSig === sig) return;
  el.__listSig = sig;
  const tmp = document.createElement('div');
  tmp.innerHTML = sig;
  const cur = Array.from(el.children), nxt = Array.from(tmp.children);
  for (let i = 0; i < nxt.length; i++) {
    if (!cur[i]) { el.appendChild(nxt[i]); continue; }
    if (cur[i].outerHTML !== nxt[i].outerHTML) morphNode(cur[i], nxt[i]);
  }
  for (let i = nxt.length; i < cur.length; i++) cur[i].remove();
};

const QP = new URLSearchParams(location.search);
let symbol = QP.get('symbol') || 'BTCUSDT';
let interval = QP.get('interval') || '15m';
let viewBars = Math.max(60, Math.min(1500, parseInt(QP.get('limit') || '600', 10) || 600));
let layout = '1';
let secondaries = [];
let savedSecondaries = [];
let candlesData = [];
let markersData = [];
let poolLines = [];
let LIQ = null;
let showLiq = true;
let HEAT = null;
let showHeat = false;
let heatAt = 0;
let HFT = null;
let liqTier = 'all';
let liqUnit = '#';
let OVER = null;
let PLAN = null;
let B57 = {};
let PLAN57 = [];
let PLAN57_SYMBOL = 'BTCUSDT';
let OPS = {closed: [], open: []};
let OPS_SYMBOL = '';
let showOps = true;
let RANGE57 = null;
let loading = false;
let lastLoad = 0;
let lastCandleSig = '';
let lastMarkerSig = '';
let lastCandleMeta = null;
let pendingAction = null;
let view = 'chart';
let PNL = null;
let showEma = true, showDon = true, tool = 'cursor', pendingDraw = null, drawings = [];
let lastDrawKey = '';
let loupeOn = false, loupePoint = null, loupeShot = null, loupeShotAt = 0, loupeRaf = 0;
try {
  const ws = JSON.parse(localStorage.getItem('desk.workspace') || 'null');
  if (ws && !QP.get('symbol')) {
    symbol = ws.symbol || symbol; interval = ws.interval || interval;
    viewBars = Math.max(60, Math.min(1500, parseInt(ws.viewBars || viewBars, 10) || viewBars));
    showEma = ws.ema !== false; showDon = ws.don !== false;
    layout = String(ws.layout || '1');
    savedSecondaries = Array.isArray(ws.secondaries) ? ws.secondaries : [];
    showLiq = ws.liq !== false; liqTier = ws.liqTier || 'all'; liqUnit = ws.liqUnit || '#';
    showOps = ws.ops !== false;
  }
} catch (e) {}
if (QP.get('liqTier')) liqTier = ['all','10','25','50','100'].includes(QP.get('liqTier')) ? QP.get('liqTier') : 'all';
if (QP.get('liqUnit') === '%') liqUnit = '%';

const chart = LightweightCharts.createChart($('chart'), {
  layout: {background: {type: 'solid', color: '#080c11'}, textColor: '#7d8b98', fontSize: 11},
  grid: {vertLines: {color: '#111a22'}, horzLines: {color: '#111a22'}},
  crosshair: {mode: LightweightCharts.CrosshairMode.Normal,
    vertLine: {color: '#334155', labelBackgroundColor: '#0e3a46'},
    horzLine: {color: '#334155', labelBackgroundColor: '#0e3a46'}},
  rightPriceScale: {borderColor: '#1b2530', scaleMargins: {top: 0.08, bottom: 0.24}},
  timeScale: {borderColor: '#1b2530', timeVisible: true, secondsVisible: false, rightOffset: 4},
  watermark: {visible: true, text: 'BOT DESK', color: 'rgba(255,255,255,0.025)', fontSize: 46},
  handleScroll: {mouseWheel: true, pressedMouseMove: true},
  handleScale: {mouseWheel: true, pinch: true}
});

const candleSeries = chart.addCandlestickSeries({
  upColor: '#34d399', downColor: '#f87171', borderVisible: false,
  wickUpColor: '#34d399', wickDownColor: '#f87171',
  priceFormat: {type: 'price', precision: 2, minMove: 0.01}
});
const volumeSeries = chart.addHistogramSeries({
  priceScaleId: 'vol', priceFormat: {type: 'volume'}, lastValueVisible: false, priceLineVisible: false
});
chart.priceScale('vol').applyOptions({scaleMargins: {top: 0.84, bottom: 0.02}});
const emaFast = chart.addLineSeries({color: '#22d3ee', lineWidth: 1, priceLineVisible: false,
  lastValueVisible: false, crosshairMarkerVisible: false});
const emaSlow = chart.addLineSeries({color: '#a78bfa', lineWidth: 1, priceLineVisible: false,
  lastValueVisible: false, crosshairMarkerVisible: false});
const donHi = chart.addLineSeries({color: 'rgba(251,191,36,.55)', lineWidth: 1, lineStyle: 2,
  priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false});
const donLo = chart.addLineSeries({color: 'rgba(251,191,36,.55)', lineWidth: 1, lineStyle: 2,
  priceLineVisible: false, lastValueVisible: false, crosshairMarkerVisible: false});
// Precio de marca del venue: la referencia con la que se ejecutan stops y
// liquidaciones. El gráfico (velas) es el último precio negociado; esta línea
// punteada es la segunda lectura que muestra cualquier exchange de futuros.
const markSeries = chart.addLineSeries({color: 'rgba(251,191,36,.9)', lineWidth: 1, lineStyle: 3,
  priceLineVisible: true, lastValueVisible: true, crosshairMarkerVisible: false, title: 'MARK'});

const overlay = $('overlay');
const octx = overlay.getContext('2d');

function drawingsKey() { return `desk.draw:${symbol}|${interval}`; }
function loadDrawings() {
  try { drawings = JSON.parse(localStorage.getItem(drawingsKey()) || '[]'); }
  catch { drawings = []; }
  pendingDraw = null;
}
function saveDrawings() { localStorage.setItem(drawingsKey(), JSON.stringify(drawings)); }
function resizeOverlay() {
  const el = $('chart'), r = devicePixelRatio || 1;
  overlay.width = el.clientWidth * r; overlay.height = el.clientHeight * r;
  overlay.style.width = el.clientWidth + 'px'; overlay.style.height = el.clientHeight + 'px';
  octx.setTransform(r, 0, 0, r, 0, 0);
}
function drawOverlay() {
  const el = $('chart'), w = el.clientWidth, h = el.clientHeight;
  octx.clearRect(0, 0, w, h);
  drawHftBands(w, h);
  drawHeatgrid(w, h);
  drawLiqHeat(w, h);
  drawPlan(w, h);
  drawPlans57(w, h);
  drawRange57(w, h);
  drawOps(w, h);
  const drawOne = d => {
    if (d.type === 'h') {
      const y = candleSeries.priceToCoordinate(d.price);
      if (y == null) return;
      octx.strokeStyle = d.color || '#22d3ee'; octx.lineWidth = 1;
      octx.setLineDash(d.dash ? [5, 4] : []);
      octx.beginPath(); octx.moveTo(0, y); octx.lineTo(w - 54, y); octx.stroke();
      octx.setLineDash([]);
    } else if (d.type === 't') {
      const x1 = chart.timeScale().timeToCoordinate(d.p1.time);
      const x2 = chart.timeScale().timeToCoordinate(d.p2.time);
      const y1 = candleSeries.priceToCoordinate(d.p1.price);
      const y2 = candleSeries.priceToCoordinate(d.p2.price);
      if (x1 == null || x2 == null || y1 == null || y2 == null) return;
      octx.strokeStyle = d.color || '#22d3ee'; octx.lineWidth = 1.4;
      octx.beginPath(); octx.moveTo(x1, y1); octx.lineTo(x2, y2); octx.stroke();
    }
  };
  drawings.forEach(drawOne);
  if (pendingDraw && tool === 'trend') {
    const x = chart.timeScale().timeToCoordinate(pendingDraw.time);
    const y = candleSeries.priceToCoordinate(pendingDraw.price);
    if (x != null && y != null) {
      octx.fillStyle = '#fbbf24'; octx.beginPath(); octx.arc(x, y, 3, 0, 7); octx.fill();
    }
  }
  drawLoupe(w, h);
}
function setTool(t) {
  if (loupeOn && t !== 'cursor') setLoupe(false);
  tool = t; if (t !== 'trend') pendingDraw = null;
  chart.applyOptions({handleScroll: t === 'cursor', handleScale: true});
  document.querySelectorAll('.drawbtn').forEach(b => b.classList.toggle('on', b.dataset.tool === t));
  const hint = $('drawHint');
  hint.textContent = t === 'cursor' ? 'click en el gráfico' : t === 'hline' ? 'click para nivel' : 'dos clicks para tendencia';
  drawOverlay();
}
chart.subscribeClick(param => {
  if (tool === 'cursor' || !param || !param.point) return;
  const price = candleSeries.coordinateToPrice(param.point.y);
  if (price == null) return;
  if (tool === 'hline') {
    drawings.push({type: 'h', price, color: '#22d3ee'});
    saveDrawings(); setTool('cursor');
  } else if (tool === 'trend' && param.time) {
    if (!pendingDraw) { pendingDraw = {time: param.time, price}; drawOverlay(); }
    else {
      drawings.push({type: 't', p1: pendingDraw, p2: {time: param.time, price}, color: '#fbbf24'});
      saveDrawings(); setTool('cursor');
    }
  }
});
chart.timeScale().subscribeVisibleLogicalRangeChange(drawOverlay);

function zoomBy(factor) {
  if (loading) return;
  const next = Math.max(60, Math.min(1500, Math.round(viewBars * factor)));
  if (next === viewBars) return;
  viewBars = next;
  saveWorkspace();
  loadChart(true);
}

function zoomFit() {
  if (loading) return;
  viewBars = 600;
  saveWorkspace();
  loadChart(true);
}

function refreshLoupeShot() {
  if (!loupeOn) return;
  try {
    const shot = chart.takeScreenshot();
    if (shot && shot.width && shot.height) {
      loupeShot = shot;
      loupeShotAt = performance.now();
    }
  } catch (e) {}
}

function drawLoupe(w, h) {
  if (!loupeOn || !loupePoint) return;
  if (!loupeShot) refreshLoupeShot();
  if (!loupeShot) return;
  const R = 92, zoom = 2.15;
  const {x, y} = loupePoint;
  if (x < 0 || y < 0 || x > w || y > h) return;
  const cssW = Math.max(1, $('chart').clientWidth);
  const scale = loupeShot.width / cssW;
  const sw = (R * 2) / zoom;
  const sh = (R * 2) / zoom;
  let sx = (x - sw / 2) * scale;
  let sy = (y - sh / 2) * scale;
  sx = Math.max(0, Math.min(sx, loupeShot.width - sw * scale));
  sy = Math.max(0, Math.min(sy, loupeShot.height - sh * scale));

  octx.save();
  octx.beginPath(); octx.arc(x, y, R, 0, Math.PI * 2); octx.clip();
  octx.fillStyle = '#080c11'; octx.fillRect(x - R, y - R, R * 2, R * 2);
  octx.drawImage(loupeShot, sx, sy, sw * scale, sh * scale, x - R, y - R, R * 2, R * 2);
  // Cruz central de la lupa.
  octx.strokeStyle = 'rgba(34,211,238,.55)'; octx.lineWidth = 1;
  octx.setLineDash([3, 4]);
  octx.beginPath(); octx.moveTo(x - R, y); octx.lineTo(x + R, y);
  octx.moveTo(x, y - R); octx.lineTo(x, y + R); octx.stroke();
  octx.setLineDash([]);
  octx.restore();

  octx.save();
  octx.strokeStyle = 'rgba(34,211,238,.95)'; octx.lineWidth = 2;
  octx.beginPath(); octx.arc(x, y, R, 0, Math.PI * 2); octx.stroke();
  octx.strokeStyle = 'rgba(8,12,17,.9)'; octx.lineWidth = 1;
  octx.beginPath(); octx.arc(x, y, R + 2, 0, Math.PI * 2); octx.stroke();
  octx.fillStyle = 'rgba(8,12,17,.9)';
  octx.fillRect(x - 22, y + R - 18, 44, 15);
  octx.strokeStyle = 'rgba(34,211,238,.8)'; octx.strokeRect(x - 22, y + R - 18, 44, 15);
  octx.fillStyle = '#22d3ee'; octx.font = '9px monospace'; octx.textAlign = 'center';
  octx.textBaseline = 'middle'; octx.fillText('2×', x, y + R - 10);
  octx.restore();
}

function setLoupe(on) {
  loupeOn = !!on;
  $('magBtn').classList.toggle('on', loupeOn);
  if (loupeOn) {
    loupeShot = null; loupePoint = null;
    $('drawHint').textContent = 'lupa 2× · mueve el cursor';
    toast('Lupa 2× activa · mueve el cursor sobre el gráfico');
  } else {
    loupePoint = null;
    $('drawHint').textContent = 'click en el gráfico';
  }
  drawOverlay();
}

$('zoomIn').onclick = () => zoomBy(0.6);
$('zoomOut').onclick = () => zoomBy(1 / 0.6);
$('zoomFit').onclick = zoomFit;
$('magBtn').onclick = () => setLoupe(!loupeOn);
$('chart').addEventListener('mousemove', e => {
  if (!loupeOn) return;
  const r = $('chart').getBoundingClientRect();
  loupePoint = {x: e.clientX - r.left, y: e.clientY - r.top};
  if (performance.now() - loupeShotAt > 120) refreshLoupeShot();
  if (!loupeRaf) {
    loupeRaf = requestAnimationFrame(() => { loupeRaf = 0; drawOverlay(); });
  }
});
$('chart').addEventListener('mouseleave', () => {
  if (!loupeOn) return;
  loupePoint = null;
  drawOverlay();
});
document.addEventListener('keydown', e => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  const tag = (e.target && e.target.tagName) || '';
  if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return;
  if (e.key === '+' || e.key === '=') { e.preventDefault(); zoomBy(0.75); }
  else if (e.key === '-') { e.preventDefault(); zoomBy(1 / 0.75); }
  else if (e.key === '0') { e.preventDefault(); zoomFit(); }
});


function resize() {
  const el = $('chart');
  chart.applyOptions({width: el.clientWidth, height: el.clientHeight});
  resizeOverlay(); drawOverlay(); drawLiqProfile(); drawPlanSpark();
  secondaries.forEach(s => s.chart.applyOptions({width: s.chartEl.clientWidth, height: s.chartEl.clientHeight}));
}
new ResizeObserver(resize).observe($('chart'));
resize();

function secondaryConfigs(n) {
  if (n === 2) return [{symbol:'ETHUSDT', interval:'1h'}];
  if (n === 4) return [{symbol:'ETHUSDT', interval:'1h'}, {symbol:'BNBUSDT', interval:'1h'}, {symbol:'SOLUSDT', interval:'15m'}];
  return [];
}

function setLayout(n, configs = null) {
  layout = String(n);
  $('chartGrid').className = 'g' + layout;
  secondaries.forEach(s => s.el.remove());
  secondaries = [];
  const need = Number(layout) - 1;
  const defaults = secondaryConfigs(Number(layout));
  const list = [...(configs || defaults)];
  for (const c of defaults) {
    if (list.length >= need) break;
    if (!list.some(x => x.symbol === c.symbol)) list.push(c);
  }
  list.slice(0, need).forEach(cfg => createSecondary(cfg));
  document.querySelectorAll('.layoutbtn').forEach(b => b.classList.toggle('on', b.dataset.layout === layout));
  saveWorkspace();
  resize();
}

function createSecondary(cfg) {
  const el = document.createElement('div');
  el.className = 'secpane';
  el.innerHTML = `<div class="sechead"><select class="secsym"></select><select class="sectf"></select><span class="spx">—</span><button class="hidebtn maxbtn" title="Maximizar ( F )">⛶</button></div><div class="secchart"></div>`;
  $('chartGrid').appendChild(el);
  const symSel = el.querySelector('.secsym'), tfSel = el.querySelector('.sectf'), px = el.querySelector('.spx');
  const syms = ['BTCUSDT','ETHUSDT','BNBUSDT','XRPUSDT','SOLUSDT','TRXUSDT','ZECUSDT','HYPEUSDT','DOGEUSDT','XMRUSDT'];
  symSel.innerHTML = syms.map(x => `<option value="${x}">${base(x)}</option>`).join('');
  symSel.value = cfg.symbol;
  tfSel.innerHTML = ['1m','5m','15m','1h','4h'].map(x => `<option value="${x}">${x}</option>`).join('');
  tfSel.value = cfg.interval;
  const chartEl = el.querySelector('.secchart');
  const sc = LightweightCharts.createChart(chartEl, {
    layout: {background:{type:'solid',color:'#080c11'}, textColor:'#7d8b98', fontSize:10},
    grid: {vertLines:{color:'#101820'}, horzLines:{color:'#101820'}},
    rightPriceScale: {borderColor:'#1b2530', scaleMargins:{top:0.08,bottom:0.22}},
    timeScale: {borderColor:'#1b2530', timeVisible:true, secondsVisible:false, rightOffset:3},
    watermark: {visible:true, text:base(cfg.symbol), color:'rgba(255,255,255,.025)', fontSize:30}
  });
  const cs = sc.addCandlestickSeries({upColor:'#34d399',downColor:'#f87171',borderVisible:false,
    wickUpColor:'#34d399',wickDownColor:'#f87171',priceFormat:{type:'price',precision:2,minMove:0.01}});
  const vol = sc.addHistogramSeries({priceScaleId:'vol', priceFormat:{type:'volume'}, lastValueVisible:false, priceLineVisible:false});
  sc.priceScale('vol').applyOptions({scaleMargins:{top:0.84,bottom:0.02}});
  const ef = sc.addLineSeries({color:'#22d3ee',lineWidth:1,priceLineVisible:false,lastValueVisible:false,crosshairMarkerVisible:false});
  const es = sc.addLineSeries({color:'#a78bfa',lineWidth:1,priceLineVisible:false,lastValueVisible:false,crosshairMarkerVisible:false});
  const mk = sc.addLineSeries({color:'rgba(251,191,36,.9)',lineWidth:1,lineStyle:3,priceLineVisible:false,lastValueVisible:false,crosshairMarkerVisible:false});
  const s = {el, chart:sc, chartEl, candle:cs, volume:vol, emaF:ef, emaS:es, mark:mk, symSel, tfSel, px,
             symbol:cfg.symbol, interval:cfg.interval};
  secondaries.push(s);
  el.querySelector('.maxbtn').onclick = () => toggleMax(el);
  symSel.onchange = () => { s.symbol = symSel.value; s.chart.applyOptions({watermark:{visible:true,text:base(s.symbol)}}); saveWorkspace(); loadSecondary(s, true); };
  tfSel.onchange = () => { s.interval = tfSel.value; saveWorkspace(); loadSecondary(s, true); };
  const ro = new ResizeObserver(() => { s.chart.applyOptions({width: chartEl.clientWidth, height: chartEl.clientHeight}); });
  ro.observe(chartEl);
  loadSecondary(s, true);
  return s;
}

async function loadSecondary(s, fit = false) {
  try {
    const [cs, ms, mk] = await Promise.all([
      fetch(`/api/candles?symbol=${s.symbol}&interval=${s.interval}`, {cache:'no-store'}).then(r => r.json()),
      fetch(`/api/markers?symbol=${s.symbol}&interval=${s.interval}`, {cache:'no-store'}).then(r => r.json()),
      fetch(`/api/mark?symbol=${s.symbol}&interval=${s.interval}`, {cache:'no-store'}).then(r => r.json()).catch(() => [])
    ]);
    if (!Array.isArray(cs) || !cs.length) return;
    s.candle.applyOptions({priceFormat: priceFmt(cs[cs.length-1].close)});
    s.data = cs;
    s.candle.setData(cs);
    if (s.mark) s.mark.setData(Array.isArray(mk) ? mk : []);
    s.candle.setMarkers(Array.isArray(ms) ? ms : []);
    s.volume.setData(cs.map(c => ({time:c.time, value:c.volume, color:c.close>=c.open?'rgba(52,211,153,.16)':'rgba(248,113,113,.16)'})));
    s.emaF.setData(showEma ? ema(cs, 50) : []);
    s.emaS.setData(showEma ? ema(cs, 200) : []);
    s.px.textContent = fmt(cs[cs.length-1].close, priceFmt(cs[cs.length-1].close).precision);
    if (fit) s.chart.timeScale().fitContent();
    s.chart.applyOptions({width: s.chartEl.clientWidth, height: s.chartEl.clientHeight});
  } catch (e) {}
}

function ema(data, n) {
  const k = 2 / (n + 1), out = [];
  let prev = null;
  data.forEach((c, i) => {
    if (i < n - 1) return;
    if (prev === null) {
      let s = 0; for (let j = i - n + 1; j <= i; j++) s += data[j].close;
      prev = s / n;
    } else prev = c.close * k + prev * (1 - k);
    out.push({time: c.time, value: prev});
  });
  return out;
}
function donchian(data, n) {
  const hi = [], lo = [];
  for (let i = n - 1; i < data.length; i++) {
    let h = -Infinity, l = Infinity;
    for (let j = i - n + 1; j <= i; j++) { h = Math.max(h, data[j].high); l = Math.min(l, data[j].low); }
    hi.push({time: data[i].time, value: h});
    lo.push({time: data[i].time, value: l});
  }
  return [hi, lo];
}
function adx(data, n = 14) {
  if (data.length < n * 2 + 2) return null;
  let sp = 0, sn = 0, st = 0, dx = [];
  for (let i = 1; i < data.length; i++) {
    const up = data[i].high - data[i-1].high, dn = data[i-1].low - data[i].low;
    const pdm = up > dn && up > 0 ? up : 0, ndm = dn > up && dn > 0 ? dn : 0;
    const tr = Math.max(data[i].high - data[i].low, Math.abs(data[i].high - data[i-1].close), Math.abs(data[i].low - data[i-1].close));
    if (i <= n) { sp += pdm; sn += ndm; st += tr; continue; }
    sp = sp - sp / n + pdm; sn = sn - sn / n + ndm; st = st - st / n + tr;
    const pdi = st ? 100 * sp / st : 0, ndi = st ? 100 * sn / st : 0;
    dx.push(pdi + ndi ? 100 * Math.abs(pdi - ndi) / (pdi + ndi) : 0);
  }
  if (dx.length < n) return null;
  let a = dx.slice(0, n).reduce((x, y) => x + y, 0) / n;
  for (let i = n; i < dx.length; i++) a = (a * (n - 1) + dx[i]) / n;
  return a;
}
function applyIndicatorsLast() {
  /* Camino incremental: recalcula y reemplaza SÓLO el último punto de cada
     indicador. setData() de la serie completa repinta el canvas entero y es
     lo que se veía como titileo cada 10 s. */
  const cs = candlesData || [];
  if (!cs.length) return;
  if (showEma) {
    const ef = ema(cs, 50), es = ema(cs, 200);
    if (ef.length) emaFast.update(ef[ef.length - 1]);
    if (es.length) emaSlow.update(es[es.length - 1]);
  }
  if (showDon) {
    const [hi, lo] = donchian(cs, OVER?.config?.donchian || 55);
    if (hi.length) donHi.update(hi[hi.length - 1]);
    if (lo.length) donLo.update(lo[lo.length - 1]);
  }
  $('indEma').classList.toggle('on', showEma);
  $('indDon').classList.toggle('on', showDon);
}

function applyIndicators() {
  const cs = candlesData || [];
  emaFast.setData(showEma && cs.length ? ema(cs, 50) : []);
  emaSlow.setData(showEma && cs.length ? ema(cs, 200) : []);
  const [hi, lo] = cs.length ? donchian(cs, OVER?.config?.donchian || 55) : [[], []];
  donHi.setData(showDon ? hi : []);
  donLo.setData(showDon ? lo : []);
  $('indEma').classList.toggle('on', showEma);
  $('indDon').classList.toggle('on', showDon);
  secondaries.forEach(s => {
    if (!s.data) return;
    s.emaF.setData(showEma ? ema(s.data, 50) : []);
    s.emaS.setData(showEma ? ema(s.data, 200) : []);
  });
}

function priceFmt(v) {
  if (v < 0.01) return {type: 'price', precision: 6, minMove: 0.000001};
  if (v < 1) return {type: 'price', precision: 5, minMove: 0.00001};
  if (v < 100) return {type: 'price', precision: 3, minMove: 0.001};
  return {type: 'price', precision: 2, minMove: 0.01};
}

function updateLegend() {
  const c = candlesData[candlesData.length - 1];
  if (!c) return;
  const a = adx(candlesData);
  const ef = ema(candlesData, 50), es = ema(candlesData, 200);
  const f = ef.length ? ef[ef.length-1].value : null, s = es.length ? es[es.length-1].value : null;
  setList($('legend'),
    `<span>O <b>${fmt(c.open, priceFmt(c.close).precision)}</b></span>` +
    `<span>H <b>${fmt(c.high, priceFmt(c.close).precision)}</b></span>` +
    `<span>L <b>${fmt(c.low, priceFmt(c.close).precision)}</b></span>` +
    `<span>C <b>${fmt(c.close, priceFmt(c.close).precision)}</b></span>` +
    (f ? `<span>EMA50 <b>${fmt(f, 1)}</b></span>` : '') +
    (s ? `<span>EMA200 <b>${fmt(s, 1)}</b></span>` : '') +
    (a ? `<span>ADX <b>${a.toFixed(0)}</b></span>` : ''));
}

async function loadChart(fit = true) {
  if (loading) return;
  loading = true;
  $('chartNote').textContent = 'cargando velas…';
  try {
    const [cs, ms, mk, ops] = await Promise.all([
      fetch(`/api/candles?symbol=${symbol}&interval=${interval}&limit=${viewBars}`, {cache: 'no-store'}).then(r => r.json()),
      fetch(`/api/markers?symbol=${symbol}&interval=${interval}`, {cache: 'no-store'}).then(r => r.json()),
      fetch(`/api/mark?symbol=${symbol}&interval=${interval}&limit=${viewBars}`, {cache: 'no-store'}).then(r => r.json()).catch(() => []),
      fetch(`/api/ops?symbol=${symbol}`, {cache: 'no-store'}).then(r => r.json()).catch(() => null)
    ]);
    if (!Array.isArray(cs) || !cs.length) throw new Error('sin velas');
    candlesData = cs;
    OPS = (ops && ops.ok) ? ops : {closed: [], open: []};
    OPS_SYMBOL = symbol;
    /* Firma de la última vela: si el refresco automático trae lo mismo, no se
       vuelve a pintar la serie entera (600 velas + 4 indicadores cada 10 s). */
    const tail = cs[cs.length - 1];
    const sig = `${symbol}|${interval}|${viewBars}|${cs.length}|${tail.time}|${tail.open}|${tail.high}|${tail.low}|${tail.close}`;
    const same = !fit && sig === lastCandleSig;
    lastCandleSig = sig;
    /* ¿Sólo se movió la última vela (misma serie, mismo hueco temporal)?
       Entonces basta update() del último punto en vez de setData() de 600. */
    const ckey = `${symbol}|${interval}|${viewBars}`;
    const prevTime = (cs[cs.length - 2] || {}).time;
    const incremental = !fit && !!lastCandleMeta &&
      lastCandleMeta.key === ckey && lastCandleMeta.n === cs.length &&
      lastCandleMeta.time === tail.time && lastCandleMeta.prevTime === prevTime;
    lastCandleMeta = {key: ckey, n: cs.length, time: tail.time, prevTime};
    if (incremental) {
      candleSeries.update(tail);
      volumeSeries.update({time: tail.time, value: tail.volume,
        color: tail.close >= tail.open ? 'rgba(52,211,153,.18)' : 'rgba(248,113,113,.18)'});
      if (Array.isArray(mk) && mk.length) {
        const mLast = mk[mk.length - 1];
        if (mLast && mLast.time === tail.time) markSeries.update(mLast);
        else markSeries.setData(mk);
      }
      applyIndicatorsLast();
    } else if (!same) {
      candleSeries.applyOptions({priceFormat: priceFmt(tail.close)});
      candleSeries.setData(cs);
      markSeries.setData(Array.isArray(mk) ? mk : []);
      volumeSeries.setData(cs.map(c => ({time: c.time, value: c.volume,
        color: c.close >= c.open ? 'rgba(52,211,153,.18)' : 'rgba(248,113,113,.18)'})));
      applyIndicators();
    }
    const msig = JSON.stringify(ms || []);
    if (msig !== lastMarkerSig) {
      lastMarkerSig = msig;
      markersData = Array.isArray(ms) ? ms : [];
      candleSeries.setMarkers(markersData);
    }
    if (loupeOn && !same) { loupeShot = null; refreshLoupeShot(); }
    if (drawingsKey() !== lastDrawKey) { loadDrawings(); lastDrawKey = drawingsKey(); }
    updateLegend();
    $('chartTitle').textContent = `${symbol} · ${interval}`;
    $('chartNote').textContent = `${cs.length} velas · última ${new Date(cs[cs.length-1].time*1000).toLocaleTimeString()}`;
    if (fit) chart.timeScale().fitContent();
    resizeOverlay(); drawOverlay(); drawPlanSpark();
    await loadLiquidity();
    if (showHeat) loadHeat(false);
    loadHft();
    lastLoad = Date.now();
  } catch (e) {
    $('chartNote').textContent = 'error de datos: ' + e.message;
  } finally { loading = false; }
}

function liqSeries() {
  if (!LIQ) return null;
  if (liqTier === 'all') return {long: LIQ.all?.long || [], short: LIQ.all?.short || []};
  return {long: LIQ.long?.[liqTier] || [], short: LIQ.short?.[liqTier] || []};
}

function liqLabel(v) {
  if (!LIQ) return fmt(v, 2);
  return liqUnit === '%' ? ((v / LIQ.price - 1) * 100).toFixed(2) + '%' : fmt(v, priceFmt(LIQ.price).precision);
}

function heatColor(v) {
  const t = Math.max(0, Math.min(1, v));
  const hue = 225 - 205 * t;              // azul profundo -> ámbar
  const light = 34 + 30 * t;
  const alpha = 0.08 + 0.55 * t;
  return `hsla(${hue.toFixed(0)}, 90%, ${light.toFixed(0)}%, ${alpha.toFixed(2)})`;
}

function xForHeatTime(tsec) {
  // El mapa es de 5 m; el gráfico puede estar en 1 m, 5 m, 15 m... Se interpola
  // la x entre las dos velas del gráfico que rodean ese instante.
  const arr = candlesData || [];
  const n = arr.length;
  if (!n || tsec < arr[0].time) return null;
  let lo = 0, hi = n - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (arr[mid].time <= tsec) lo = mid; else hi = mid - 1;
  }
  const x1 = chart.timeScale().timeToCoordinate(arr[lo].time);
  if (x1 == null) return null;
  if (lo >= n - 1) return x1;
  const x2 = chart.timeScale().timeToCoordinate(arr[lo + 1].time);
  if (x2 == null) return x1;
  const f = (tsec - arr[lo].time) / Math.max(1, arr[lo + 1].time - arr[lo].time);
  return x1 + f * (x2 - x1);
}

function drawHftBands(w, h) {
  if (!HFT || !HFT.series || !HFT.series.length) return;
  const right = Math.max(80, w - 58);
  octx.save();
  for (let i = 0; i < HFT.series.length; i++) {
    const p = HFT.series[i];
    if (!p || p[2] !== 'on') continue;
    const x1 = xForHeatTime(p[0] / 1000);
    const x2 = xForHeatTime((p[0] + 60000) / 1000);
    if (x1 == null || x2 == null) continue;
    if (x2 < 0 || x1 > right) continue;
    octx.fillStyle = 'rgba(239,68,68,0.055)';
    octx.fillRect(Math.min(x1, x2), 0, Math.max(1, Math.abs(x2 - x1)), h);
  }
  octx.restore();
}

async function loadHft() {
  try {
    const d = await fetch('/api/hft', {cache: 'no-store'}).then(r => r.json());
    HFT = d && d.ok ? d : null;
  } catch (e) { /* se conserva el anterior */ }
  const chip = $('hftChip');
  if (chip) {
    const n = HFT && HFT.now ? HFT.now : null;
    if (!n || n.score == null) {
      chip.textContent = 'ALG —';
      chip.className = 'hftchip';
    } else {
      const c = n.comps || {};
      chip.textContent = `ALG ${Math.round(n.score)} · ${n.state === 'on' ? 'ON' : 'off'}`;
      chip.title = `Actividad algorítmica 1m: ${n.score}/100 (percentil medio vs misma hora, 14 días)\n` +
                   `n=${c.n} trades · desequilibrio ${c.imb} · rango ${(c.rng * 100).toFixed(3)}% · vol $${Math.round((c.vol || 0) / 1e6)}M\n` +
                   `Encendido ≥${n.on} · apagado <${n.off}`;
      chip.className = 'hftchip' + (n.state === 'on' ? ' on' : '');
    }
  }
  drawOverlay();
}

function drawHeatgrid(w, h) {
  if (!showHeat || !HEAT || !HEAT.ok) return;
  const ts = chart.timeScale();
  const right = Math.max(80, w - 58);
  const nb = HEAT.bins, prices = HEAT.prices, H = HEAT.heat;
  if (!nb || !H || !H.length) return;
  const step = prices.length > 1 ? prices[1] - prices[0] : 0;
  if (!(step > 0)) return;
  const ys = new Array(nb);
  for (let b = 0; b < nb; b++) {
    const y1 = candleSeries.priceToCoordinate(prices[b] - step / 2);
    const y2 = candleSeries.priceToCoordinate(prices[b] + step / 2);
    ys[b] = (y1 == null || y2 == null) ? null : [Math.min(y1, y2), Math.abs(y2 - y1)];
  }
  let dx = 3;
  const xa = xForHeatTime(HEAT.times[0] / 1000);
  const xb = xForHeatTime(HEAT.times[Math.min(HEAT.times.length - 1, 1)] / 1000);
  if (xa != null && xb != null) dx = Math.max(1, Math.abs(xb - xa));
  octx.save();
  for (let c = 0; c < HEAT.times.length; c++) {
    const x = xForHeatTime(HEAT.times[c] / 1000);
    if (x == null || x < -dx || x > right + dx) continue;
    const col = H[c];
    for (let b = 0; b < nb; b++) {
      const v = col[b];
      if (v < 0.05) continue;
      const yy = ys[b];
      if (!yy) continue;
      octx.fillStyle = heatColor(v);
      octx.fillRect(x - dx / 2, yy[0], Math.max(1, dx), Math.max(1.1, yy[1]));
    }
  }
  octx.restore();
}

async function loadHeat(force) {
  if (!showHeat) return;
  const key = symbol + '|' + liqTier;
  if (!force && HEAT && HEAT._key === key && Date.now() - heatAt < 60000) return;
  try {
    const d = await fetch(`/api/heat?symbol=${symbol}&bars=288&tier=${encodeURIComponent(liqTier)}`,
                          {cache: 'no-store'}).then(r => r.json());
    if (!d.ok) throw new Error(d.error || 'sin datos');
    d._key = key; HEAT = d; heatAt = Date.now();
  } catch (e) { /* se conserva el heatmap anterior */ }
  drawOverlay();
}

function drawLiqHeat(w, h) {
  if (!showLiq || !LIQ) return;
  const s = liqSeries(); if (!s) return;
  const grid = LIQ.grid || [];
  const right = Math.max(80, w - 58);
  octx.save();
  for (let i = 0; i < grid.length; i++) {
    const y = candleSeries.priceToCoordinate(grid[i]);
    if (y == null || y < 0 || y > h) continue;
    const below = grid[i] < LIQ.price;
    const v = below ? s.long[i] : s.short[i];
    if (!v || v < 2) continue;
    const alpha = Math.min(0.22, 0.03 + v / 100 * 0.19);
    octx.fillStyle = below ? `rgba(248,113,113,${alpha})` : `rgba(52,211,153,${alpha})`;
    octx.fillRect(0, y - 2.5, right, 5);
  }
  const zones = (LIQ.zones || []).filter(z => liqTier === 'all' || String(z.tier) === liqTier).slice(0, 6);
  octx.font = '9px monospace'; octx.textAlign = 'right'; octx.textBaseline = 'middle';
  for (const z of zones) {
    const mid = (z.from + z.to) / 2;
    const y = candleSeries.priceToCoordinate(mid);
    if (y == null || y < 0 || y > h) continue;
    const col = z.side === 'short' ? 'rgba(52,211,153,.62)' : 'rgba(248,113,113,.62)';
    octx.strokeStyle = col; octx.lineWidth = 1;
    octx.beginPath(); octx.moveTo(right - 46, y); octx.lineTo(right, y); octx.stroke();
    octx.fillStyle = col;
    octx.fillText(`${z.side === 'short' ? 'S' : 'L'}${z.tier}x ${liqLabel(mid)}`, right - 4, y - 4);
  }
  octx.restore();
}

function drawPlan(w, h) {
  if (!PLAN || !PLAN.valid || PLAN.symbol !== symbol) return;
  const right = Math.max(80, w - 58);
  const xRaw = PLAN.bar_ts ? chart.timeScale().timeToCoordinate(PLAN.bar_ts / 1000) : null;
  const x0 = Math.max(0, Math.min(xRaw == null ? 0 : xRaw, right - 24));
  const yE = candleSeries.priceToCoordinate(PLAN.entry);
  const yS = candleSeries.priceToCoordinate(PLAN.stop);
  const yT = PLAN.target ? candleSeries.priceToCoordinate(PLAN.target) : null;
  const yF = PLAN.first ? candleSeries.priceToCoordinate(PLAN.first) : null;
  if (yE == null || yS == null) return;

  // Zona de riesgo (entrada→SL) y zona de beneficio (entrada→TP).
  const riskCol = 'rgba(248,113,113,.22)';
  const rewardCol = 'rgba(52,211,153,.17)';
  octx.save();
  octx.fillStyle = riskCol;
  octx.fillRect(x0, Math.min(yE, yS), right - x0, Math.abs(yS - yE));
  if (yT != null) {
    octx.fillStyle = rewardCol;
    octx.fillRect(x0, Math.min(yE, yT), right - x0, Math.abs(yT - yE));
  }
  const line = (y, color, dash) => {
    if (y == null) return;
    octx.strokeStyle = color; octx.lineWidth = 1.2;
    octx.setLineDash(dash || []);
    octx.beginPath(); octx.moveTo(x0, y); octx.lineTo(right, y); octx.stroke();
    octx.setLineDash([]);
  };
  line(yS, 'rgba(248,113,113,.9)', [4, 4]);
  line(yT, 'rgba(52,211,153,.9)', [4, 4]);
  if (yF != null && Math.abs(yF - yT) > 1) line(yF, 'rgba(134,239,172,.7)', [2, 3]);
  line(yE, '#22d3ee', []);

  // Marca temporal de la señal.
  octx.strokeStyle = 'rgba(34,211,238,.45)'; octx.lineWidth = 1;
  octx.setLineDash([2, 4]);
  octx.beginPath(); octx.moveTo(x0, Math.min(yE, yS, yT == null ? yE : yT));
  octx.lineTo(x0, Math.max(yE, yS, yT == null ? yE : yT)); octx.stroke();
  octx.setLineDash([]);

  // Etiquetas a la derecha, apiladas si los niveles están juntos.
  const prec = priceFmt(PLAN.entry).precision;
  const pct = v => ((v / PLAN.entry - 1) * 100).toFixed(2) + '%';
  const labels = [
    { y: yT, txt: `TP ${fmt(PLAN.target, prec)}`, sub: pct(PLAN.target), col: '#34d399' },
    { y: yF, txt: `1er ${fmt(PLAN.first, prec)}`, sub: pct(PLAN.first), col: '#86efac' },
    { y: yE, txt: `ENTRADA ${fmt(PLAN.entry, prec)}`, sub: pct(PLAN.entry), col: '#22d3ee' },
    { y: yS, txt: `SL ${fmt(PLAN.stop, prec)}`, sub: pct(PLAN.stop), col: '#f87171' },
  ].filter(x => x.y != null);
  labels.sort((a, b) => a.y - b.y);
  octx.font = '9px monospace'; octx.textBaseline = 'middle';
  let last = -99;
  for (const l of labels) {
    const top = Math.max(2, Math.max(l.y - 7, last + 15));
    if (top > h - 14) continue;
    octx.fillStyle = 'rgba(8,12,17,.90)';
    octx.fillRect(right - 148, top - 7, 146, 15);
    octx.strokeStyle = l.col; octx.lineWidth = 1;
    octx.strokeRect(right - 148, top - 7, 146, 15);
    octx.fillStyle = l.col; octx.textAlign = 'left';
    octx.fillText(l.txt, right - 143, top);
    octx.fillStyle = '#7d8b98'; octx.textAlign = 'right';
    octx.fillText(l.sub, right - 4, top);
    last = top;
  }
  octx.restore();
}

function drawRange57(w, h) {
  if (!RANGE57 || RANGE57.low == null || RANGE57.high == null) return;
  const low = Number(RANGE57.low), high = Number(RANGE57.high);
  if (!Number.isFinite(low) || !Number.isFinite(high) || high <= low) return;
  const y1 = candleSeries.priceToCoordinate(low);
  const y2 = candleSeries.priceToCoordinate(high);
  if (y1 == null || y2 == null) return;
  const right = Math.max(80, w - 58);
  const top = Math.min(y1, y2), bot = Math.max(y1, y2);
  octx.save();
  octx.fillStyle = 'rgba(148,163,184,.035)';
  octx.fillRect(0, top, right, bot - top);
  octx.strokeStyle = 'rgba(148,163,184,.75)';
  octx.lineWidth = 1.2; octx.setLineDash([4, 4]);
  octx.strokeRect(0, top, right, bot - top);
  octx.setLineDash([]);
  const ly = Math.max(12, top + 12);
  octx.fillStyle = 'rgba(8,12,17,.86)';
  octx.fillRect(5, ly - 9, 260, 16);
  octx.fillStyle = '#cbd5e1';
  octx.font = '8px monospace'; octx.textAlign = 'left'; octx.textBaseline = 'middle';
  octx.fillText(`RANGO ${RANGE57.lookback || ''}v · ${fmt(low,1)}–${fmt(high,1)} · S>L`, 10, ly);
  octx.restore();
}

function drawPlans57(w, h) {
  if (!PLAN57.length || PLAN57_SYMBOL !== symbol) return;
  const right = Math.max(80, w - 58);
  const labels = [];
  octx.save();

  for (const p of PLAN57) {
    const yE = candleSeries.priceToCoordinate(p.entry);
    const yS = candleSeries.priceToCoordinate(p.stop);
    const yT = candleSeries.priceToCoordinate(p.target);
    if (yE == null || yS == null || yT == null) continue;
    const isLimit = p.phase === 'pending';
    const isLong = p.side === 'LONG';
    const col = isLong ? '#22d3ee' : '#fbbf24';
    const z = p.zone || null;
    const zy1 = z && z.from ? candleSeries.priceToCoordinate(Number(z.from)) : null;
    const zy2 = z && z.to ? candleSeries.priceToCoordinate(Number(z.to)) : null;

    // Pool 100x seleccionado: banda tenue y borde punteado.
    if (zy1 != null && zy2 != null) {
      octx.fillStyle = isLong ? 'rgba(34,211,238,.075)' : 'rgba(251,191,36,.075)';
      octx.fillRect(0, Math.min(zy1, zy2), right, Math.abs(zy2 - zy1));
      octx.strokeStyle = isLong ? 'rgba(34,211,238,.30)' : 'rgba(251,191,36,.30)';
      octx.lineWidth = 1; octx.setLineDash([2, 5]);
      octx.strokeRect(0, Math.min(zy1, zy2), right, Math.abs(zy2 - zy1));
      octx.setLineDash([]);
    }

    // Riesgo/beneficio del plan.
    octx.fillStyle = 'rgba(248,113,113,.055)';
    octx.fillRect(0, Math.min(yE, yS), right, Math.abs(yS - yE));
    octx.fillStyle = 'rgba(52,211,153,.045)';
    octx.fillRect(0, Math.min(yE, yT), right, Math.abs(yT - yE));

    const line = (y, color, dash, width) => {
      octx.strokeStyle = color; octx.lineWidth = width || 1.1;
      octx.setLineDash(dash || []);
      octx.beginPath(); octx.moveTo(0, y); octx.lineTo(right, y); octx.stroke();
      octx.setLineDash([]);
    };
    line(yS, 'rgba(248,113,113,.9)', [4, 4]);
    line(yT, 'rgba(52,211,153,.9)', [4, 4]);
    line(yE, col, isLimit ? [7, 4] : [], 1.5);

    // Marca temporal de la señal, si esta temporalidad contiene esa vela.
    const ts = p.bar_ts ? Number(p.bar_ts) / 1000 : null;
    const xRaw = ts ? chart.timeScale().timeToCoordinate(ts) : null;
    if (xRaw != null && xRaw >= 0 && xRaw <= right) {
      const y1 = Math.min(yS, yT, yE), y2 = Math.max(yS, yT, yE);
      octx.strokeStyle = isLong ? 'rgba(34,211,238,.40)' : 'rgba(251,191,36,.40)';
      octx.lineWidth = 1; octx.setLineDash([2, 4]);
      octx.beginPath(); octx.moveTo(xRaw, y1); octx.lineTo(xRaw, y2); octx.stroke();
      octx.setLineDash([]);
    }

    const prec = priceFmt(p.entry).precision;
    const pct = v => ((v / p.entry - 1) * 100).toFixed(2) + '%';
    labels.push({ y: yE, txt: `${isLimit ? 'LÍMITE ' : ''}${p.side}`, sub: `${fmt(p.entry, prec)} · ${pct(p.entry)}`, col });
    labels.push({ y: yS, txt: `SL ${p.side}`, sub: `${fmt(p.stop, prec)} · ${pct(p.stop)}`, col: '#f87171' });
    labels.push({ y: yT, txt: `TP ${p.side}`, sub: `${fmt(p.target, prec)} · ${pct(p.target)}`, col: '#34d399' });
    if (z && z.from && z.to) {
      labels.push({ y: (zy1 + zy2) / 2, txt: `POOL 100x ${p.side}`,
                    sub: `${fmt(Number(z.from), prec)}–${fmt(Number(z.to), prec)}`,
                    col: isLong ? 'rgba(34,211,238,.9)' : 'rgba(251,191,36,.9)' });
    }
  }

  labels.sort((a, b) => a.y - b.y);
  octx.font = '9px monospace'; octx.textBaseline = 'middle';
  let last = -99;
  for (const l of labels) {
    const top = Math.max(2, Math.max(l.y - 7, last + 15));
    if (top > h - 14) continue;
    octx.fillStyle = 'rgba(8,12,17,.92)';
    octx.fillRect(5, top - 7, 188, 15);
    octx.strokeStyle = l.col; octx.lineWidth = 1;
    octx.strokeRect(5, top - 7, 188, 15);
    octx.fillStyle = l.col; octx.textAlign = 'left';
    octx.fillText(l.txt, 10, top);
    octx.fillStyle = '#93a4b4'; octx.textAlign = 'right';
    octx.fillText(l.sub, 190, top);
    last = top;
  }

  // Entrada ejecutada: marca exacta en la vela y el precio del fill.
  for (const p of PLAN57) {
    if (p.phase !== 'open' || !p.opened_ts) continue;
    const ts = Number(p.opened_ts) / 1000;
    if (!Number.isFinite(ts)) continue;
    let xE = chart.timeScale().timeToCoordinate(ts);
    if (xE == null) {
      let near = null;
      for (const c of candlesData) {
        if (c.time <= ts) near = c; else break;
      }
      if (!near) near = candlesData[0] || null;
      xE = near ? chart.timeScale().timeToCoordinate(near.time) : null;
    }
    const yE = candleSeries.priceToCoordinate(p.entry);
    if (xE == null || yE == null || xE < 0 || xE > w - 2) continue;
    const isLong = p.side === 'LONG';
    const col = isLong ? '#22d3ee' : '#fbbf24';
    const yS = candleSeries.priceToCoordinate(p.stop);
    const yT = candleSeries.priceToCoordinate(p.target);
    const y1 = Math.min(yE, yS == null ? yE : yS, yT == null ? yE : yT);
    const y2 = Math.max(yE, yS == null ? yE : yS, yT == null ? yE : yT);
    octx.strokeStyle = col; octx.lineWidth = 1.4; octx.setLineDash([]);
    octx.beginPath(); octx.moveTo(xE, y1); octx.lineTo(xE, y2); octx.stroke();
    octx.fillStyle = col;
    octx.beginPath(); octx.arc(xE, yE, 4.5, 0, Math.PI * 2); octx.fill();
    octx.strokeStyle = 'rgba(8,12,17,.9)'; octx.lineWidth = 1.5;
    octx.beginPath(); octx.arc(xE, yE, 4.5, 0, Math.PI * 2); octx.stroke();

    const bx = Math.max(30, Math.min(right - 30, xE));
    const by = Math.max(16, Math.min(h - 16, isLong ? yE + 24 : yE - 24));
    const time = new Date(Number(p.opened_ts)).toISOString().slice(11, 19);
    octx.fillStyle = 'rgba(8,12,17,.96)';
    octx.fillRect(bx - 30, by - 12, 60, 24);
    octx.strokeStyle = col; octx.lineWidth = 1.5;
    octx.strokeRect(bx - 30, by - 12, 60, 24);
    octx.fillStyle = col; octx.font = 'bold 13px monospace'; octx.textAlign = 'center';
    octx.textBaseline = 'middle'; octx.fillText(isLong ? 'L' : 'S', bx - 15, by);
    octx.fillStyle = '#93a4b4'; octx.font = '8px monospace'; octx.textAlign = 'left';
    octx.fillText(time, bx - 5, by);
  }
  octx.restore();
}

function drawOps(w, h) {
  if (!showOps || !OPS || OPS_SYMBOL !== symbol || !candlesData.length) return;
  const right = Math.max(80, w - 58);
  const firstT = candlesData[0].time, lastT = candlesData[candlesData.length - 1].time;
  const prec = priceFmt(candlesData[candlesData.length - 1].close).precision;
  const boxes = [];
  const free = b => !boxes.some(o => !(b.x2 < o.x1 || b.x1 > o.x2 || b.y2 < o.y1 || b.y1 > o.y2));
  octx.save();
  octx.lineJoin = 'round';

  const one = (o, isOpen) => {
    const long = String(o.side).toUpperCase() === 'LONG';
    const col = long ? '#22d3ee' : '#fbbf24';
    const t1 = Number(o.entry_ts) / 1000;
    const t2 = isOpen ? lastT : Number(o.exit_ts) / 1000;
    const pOut = Number(isOpen ? (o.mark || o.entry) : o.exit);
    if (!Number.isFinite(t1) || !Number.isFinite(t2) || !Number.isFinite(pOut)) return;
    if (t2 < firstT || t1 > lastT) return;                    // operación fuera de la vista
    const x1 = chart.timeScale().timeToCoordinate(barTime(t1));
    const x2 = chart.timeScale().timeToCoordinate(barTime(t2));
    const y1 = candleSeries.priceToCoordinate(Number(o.entry));
    const y2 = candleSeries.priceToCoordinate(pOut);
    if (x1 == null || x2 == null || y1 == null || y2 == null) return;
    const net = Number(o.net);
    const exitCol = isOpen ? '#94a3b8' : (net >= 0 ? '#34d399' : '#f87171');

    // La línea punteada de la ejecución: entrada → salida (hora y precio reales).
    octx.setLineDash([5, 4]);
    octx.strokeStyle = 'rgba(8,12,17,.75)'; octx.lineWidth = 3.2;
    octx.beginPath(); octx.moveTo(x1, y1); octx.lineTo(x2, y2); octx.stroke();
    octx.strokeStyle = col; octx.lineWidth = 1.5;
    octx.beginPath(); octx.moveTo(x1, y1); octx.lineTo(x2, y2); octx.stroke();
    octx.setLineDash([]);

    // Nodos: entrada (lado) y salida (resultado).
    const dot = (x, y, r, c2) => {
      octx.fillStyle = c2;
      octx.beginPath(); octx.arc(x, y, r, 0, Math.PI * 2); octx.fill();
      octx.strokeStyle = 'rgba(8,12,17,.9)'; octx.lineWidth = 1.2;
      octx.beginPath(); octx.arc(x, y, r, 0, Math.PI * 2); octx.stroke();
    };
    dot(x1, y1, 3.8, col);
    dot(x2, y2, 3.2, exitCol);

    // Etiquetas: fecha, hora, minuto y precio de ejecución.
    const label = (x, y, txt, c2, above) => {
      octx.font = '9px monospace'; octx.textBaseline = 'middle';
      const tw = octx.measureText(txt).width + 10;
      for (const up of (above ? [true, false] : [false, true])) {
        let bx = x + 7;
        if (bx + tw > right) bx = Math.max(2, x - 7 - tw);
        const by = up ? y - 16 : y + 4;
        const box = {x1: bx - 2, y1: by - 2, x2: bx + tw + 2, y2: by + 15};
        if (box.y1 < 19 || box.y2 > h - 2 || !free(box)) continue;
        boxes.push(box);
        octx.fillStyle = 'rgba(8,12,17,.93)';
        octx.fillRect(bx, by, tw, 13);
        octx.strokeStyle = c2; octx.lineWidth = 1;
        octx.strokeRect(bx, by, tw, 13);
        octx.fillStyle = c2; octx.textAlign = 'left';
        octx.fillText(txt, bx + 5, by + 6.5);
        return;
      }
    };

    if (x1 >= 4 && x1 <= right) {
      label(x1, y1, `${long ? 'L' : 'S'} · ${opStamp(o.entry_ts)} UTC · ${fmt(o.entry, prec)}`, col, !long);
    }
    if (isOpen) {
      const upnl = (pOut - Number(o.entry)) * Number(o.qty || 0) * (long ? 1 : -1);
      label(x2, y2, `${long ? 'L' : 'S'} EN CURSO · ${fmt(pOut, prec)} · ${upnl >= 0 ? '+' : ''}${fmt(upnl, 2)} USDT`,
            exitCol, long);
    } else {
      label(x2, y2, `${long ? 'L' : 'S'} SALIDA · ${opStamp(o.exit_ts)} UTC · ${fmt(o.exit, prec)} · ${net >= 0 ? '+' : ''}${fmt(net, 2)}`,
            exitCol, long);
    }
  };

  // Las más recientes primero: sus etiquetas tienen prioridad sobre las viejas.
  for (const o of (OPS.closed || []).slice().reverse()) one(o, false);
  for (const o of (OPS.open || [])) one(o, true);
  octx.restore();
}

function barTime(tsSec) {
  if (!candlesData.length || !Number.isFinite(tsSec)) return null;
  const first = candlesData[0].time, last = candlesData[candlesData.length - 1].time;
  if (tsSec <= first) return first;
  if (tsSec >= last) return last;
  let lo = 0, hi = candlesData.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (candlesData[mid].time <= tsSec) lo = mid; else hi = mid - 1;
  }
  return candlesData[lo].time;
}

function opStamp(ms) {
  const d = new Date(Number(ms)), p = n => String(n).padStart(2, '0');
  return `${p(d.getUTCDate())}-${p(d.getUTCMonth() + 1)} ${p(d.getUTCHours())}:${p(d.getUTCMinutes())}`;
}

function drawPlanSpark() {
  const c = $('planSpark');
  if (!c) return;
  const w = c.clientWidth, h = 78;
  if (!w) return;
  const r = devicePixelRatio || 1;
  c.width = w * r; c.height = h * r;
  const x = c.getContext('2d'); x.setTransform(r, 0, 0, r, 0, 0);
  x.clearRect(0, 0, w, h);
  x.fillStyle = '#56636f'; x.font = '8px monospace'; x.textAlign = 'center';
  if (!PLAN || !PLAN.valid) {
    x.fillText('sin operación abierta', w / 2, h / 2);
    return;
  }
  if (PLAN.symbol !== symbol || candlesData.length < 3) {
    x.fillText('abre ' + base(PLAN.symbol) + ' para ver el plan', w / 2, h / 2);
    return;
  }
  const cs = candlesData.slice(-120);
  const vals = cs.map(k => k.close);
  const levels = [PLAN.entry, PLAN.stop, PLAN.target, PLAN.first].filter(v => v > 0);
  const lo = Math.min(...vals, ...levels), hi = Math.max(...vals, ...levels);
  const pad = 7, span = hi - lo || 1;
  const X = i => 4 + i / Math.max(1, cs.length - 1) * (w - 8);
  const Y = v => pad + (hi - v) / span * (h - pad * 2);
  const yE = Y(PLAN.entry), yS = Y(PLAN.stop), yT = Y(PLAN.target);
  x.fillStyle = 'rgba(248,113,113,.13)';
  x.fillRect(0, Math.min(yE, yS), w, Math.abs(yS - yE));
  if (PLAN.target) {
    x.fillStyle = 'rgba(52,211,153,.11)';
    x.fillRect(0, Math.min(yE, yT), w, Math.abs(yT - yE));
  }
  x.beginPath();
  cs.forEach((k, i) => { const px = X(i), py = Y(k.close); i ? x.lineTo(px, py) : x.moveTo(px, py); });
  x.strokeStyle = '#22d3ee'; x.lineWidth = 1.2; x.stroke();
  x.lineTo(X(cs.length - 1), h); x.lineTo(4, h); x.closePath();
  x.fillStyle = 'rgba(34,211,238,.08)'; x.fill();
  const rail = (v, col, dash) => {
    if (!v) return;
    const y = Y(v); x.strokeStyle = col; x.setLineDash(dash); x.beginPath();
    x.moveTo(4, y); x.lineTo(w - 4, y); x.stroke(); x.setLineDash([]);
  };
  rail(PLAN.stop, 'rgba(248,113,113,.9)', [3, 3]);
  rail(PLAN.target, 'rgba(52,211,153,.9)', [3, 3]);
  rail(PLAN.entry, 'rgba(34,211,238,.95)', []);
  const lastPx = X(cs.length - 1), lastPy = Y(cs[cs.length - 1].close);
  x.fillStyle = '#22d3ee'; x.beginPath(); x.arc(lastPx, lastPy, 2.2, 0, 7); x.fill();
}

function renderPlan(p) {
  const body = $('planBody');
  if (!body) return;
  $('planTag').textContent = p && p.valid ? (p.phase === 'pending' ? 'PENDIENTE' : 'ABIERTA') : 'SIN OPERACIÓN';
  if (!p || !p.valid) {
    body.className = 'planbody empty';
    body.textContent = 'sin operación abierta · esperando señal';
    drawPlanSpark();
    return;
  }
  body.className = 'planbody';
  const prec = priceFmt(p.entry).precision;
  const px = v => v ? '$' + fmt(v, prec) : '—';
  const pct = v => v ? ((v / p.entry - 1) * 100).toFixed(2) + '%' : '—';
  const rows = [
    { k: 'tp', n: 'TP', v: p.target },
    { k: 'first', n: '1er', v: p.first },
    { k: 'entry', n: 'ENTRADA', v: p.entry },
    { k: 'sl', n: 'SL', v: p.stop },
  ].filter(r => r.v > 0 && !(r.k === 'first' && Math.abs(r.v - p.target) < 1e-9));
  rows.sort((a, b) => b.v - a.v);
  const html =
    `<div class="planhead"><span class="pside ${p.side === 1 ? 'long' : 'short'}">${p.side_label}</span>` +
    `<b>${base(p.symbol)}</b><span class="prr">R:R <b>${p.rr ? p.rr.toFixed(2) : '—'}</b></span></div>` +
    `<canvas id="planSpark" height="78"></canvas>` +
    `<div class="ladder">${rows.map(r => `<div class="lvl ${r.k}"><span>${r.n}</span><b>${px(r.v)}</b><i>${pct(r.v)}</i></div>`).join('')}</div>` +
    `<div class="planmeta"><span>riesgo <b>$${fmt(p.risk, 2)}</b></span>` +
    `<span>beneficio <b>$${fmt(p.reward, 2)}</b></span>` +
    `<span>${p.phase === 'pending' ? 'límite' : 'abierta'}</span></div>`;
  /* El HTML contiene el canvas del sparkline: reescribirlo cada 5 s destruía y
     recreaba el canvas (parpadeo). Se conserva el nodo y sólo se repinta. */
  if (body.__html !== html) {
    const keep = body.querySelector('#planSpark');
    body.__html = html;
    body.innerHTML = html;
    if (keep) {
      const fresh = body.querySelector('#planSpark');
      if (fresh && fresh !== keep) fresh.replaceWith(keep);
    }
  }
  drawPlanSpark();
}


function drawLiqProfile() {
  const c = $('liqProfile');
  if (!c) return;
  const w = c.clientWidth, h = 94;
  if (!w) return;
  const r = devicePixelRatio || 1;
  c.width = w * r; c.height = h * r;
  const x = c.getContext('2d'); x.setTransform(r, 0, 0, r, 0, 0);
  x.clearRect(0, 0, w, h);
  if (!LIQ || !LIQ.all) {
    x.fillStyle = '#56636f'; x.font = '9px monospace'; x.textAlign = 'center';
    x.fillText('sin mapa de liquidez', w / 2, h / 2);
    return;
  }
  const p = LIQ.price, range = p * 0.105, top = p + range, bot = p - range;
  const X = v => 4 + (v - bot) / (top - bot) * (w - 8);
  const grid = LIQ.grid || [];
  const max = Math.max(1, ...LIQ.all.long, ...LIQ.all.short);
  for (let i = 0; i < grid.length; i++) {
    const pr = grid[i];
    if (pr > top || pr < bot) continue;
    const below = pr < p;
    const v = below ? (LIQ.all.long[i] || 0) : (LIQ.all.short[i] || 0);
    if (!v) continue;
    const bh = Math.max(1, v / max * (h - 18));
    x.fillStyle = below ? 'rgba(248,113,113,.78)' : 'rgba(52,211,153,.78)';
    x.fillRect(X(pr), h - 9 - bh, 2, bh);
  }
  const xp = X(p);
  x.strokeStyle = '#22d3ee'; x.beginPath(); x.moveTo(xp, 2); x.lineTo(xp, h - 4); x.stroke();
  x.fillStyle = '#56636f'; x.font = '8px monospace'; x.textAlign = 'left';
  x.fillText('−10%', 4, h - 1); x.textAlign = 'right'; x.fillText('+10%', w - 4, h - 1);
}

async function loadLiquidity() {
  /* No se vacía el mapa antes de pedir el nuevo: el borrado+redibujado en dos
     pasos hacía parpadear el perfil de liquidez cada 10 s. */
  try {
    const d = await fetch(`/api/liquidity?symbol=${symbol}&interval=${interval}`, {cache: 'no-store'}).then(r => r.json());
    if (!d.ok) throw new Error(d.error || 'sin datos');
    poolLines.forEach(l => { try { candleSeries.removePriceLine(l); } catch (e) {} });
    poolLines = [];
    LIQ = d;
    const sq = d.squeeze || {};
    const sqc = $('sqChip');
    if (sqc) {
      if (sq.ratio == null) {
        sqc.textContent = 'IMÁN —';
        sqc.className = 'hftchip';
      } else {
        sqc.textContent = `IMÁN ${Number(sq.ratio).toFixed(1)}×`;
        sqc.title = `Imán de liquidez 100x (±3%): combustible arriba ${Math.round(sq.fuel_up || 0)} · abajo ${Math.round(sq.fuel_dn || 0)}` +
                    (sq.peak_up_pct != null ? ` · primer pico arriba +${sq.peak_up_pct}%` : '') +
                    `\nratio ${sq.ratio} · ` + (sq.ratio >= 1 ? 'pared de cortos arriba (riesgo para SHORT)' : 'pared de largos abajo (riesgo para LONG)');
        sqc.className = 'hftchip' + (sq.ratio >= 2 ? ' sqhot' : '');
      }
    }
    const zs = (d.zones || []).filter(z => liqTier === 'all' || String(z.tier) === liqTier);
    const age = d.ts ? Math.max(0, Math.round((Date.now() - d.ts) / 1000)) : null;
    $('liqmeta').textContent = `${d.symbol} · OI 5m · ${d.grid?.length || 0} cubos · ${d.zones?.length || 0} zonas · modelo propio` +
      (age == null ? '' : ` · hace ${age}s`);
    setList($('poolstrip'), zs.slice(0, 4).map(z =>
      `<span class="pool"><i style="background:${z.side === 'short' ? '#34d399' : '#f87171'}"></i>` +
      `${z.side === 'short' ? 'S' : 'L'}${z.tier}x ${liqLabel(z.from)}–${liqLabel(z.to)} · t${z.tiers || 1}</span>`).join('')
      || 'liquidez: sin zonas cercanas');
    $('pools').className = '';
    setList($('pools'), zs.length ? zs.slice(0, 7).map(z => {
      const col = z.side === 'short' ? 'var(--green)' : 'var(--red)';
      return `<div class="posrow"><span style="color:${col}">${z.side === 'short' ? 'corto' : 'largo'} · ${z.tier}x · t${z.tiers || 1}</span>` +
        `<b>${liqLabel(z.from)}–${liqLabel(z.to)}</b></div>`;
    }).join('') : '<div class="empty">sin zonas cercanas</div>');
    const shown = [];
    for (const z of zs.slice(0, 4)) {
      const mid = (z.from + z.to) / 2;
      if (shown.some(m => Math.abs(m - mid) < d.price * 0.002)) continue;
      const line = candleSeries.createPriceLine({
        price: mid,
        color: z.side === 'short' ? 'rgba(52,211,153,.42)' : 'rgba(248,113,113,.42)',
        lineWidth: 1, lineStyle: 2, axisLabelVisible: false,
        title: `${z.side === 'short' ? 'S' : 'L'}${z.tier}x`
      });
      poolLines.push(line); shown.push(mid);
    }
    drawOverlay(); drawLiqProfile();
  } catch (e) {
    if (LIQ) { $('liqmeta').textContent = 'liquidez: último mapa válido'; return; }
    $('liqmeta').textContent = 'liquidez no disponible';
    $('pools').className = 'empty';
    $('pools').__listSig = null;
    $('pools').textContent = 'mapa no disponible: ' + e.message;
    $('poolstrip').__listSig = null;
    $('poolstrip').textContent = 'liquidez: error';
    drawOverlay(); drawLiqProfile();
  }
}

function pnlColor(v) { return v > 0 ? 'var(--green)' : v < 0 ? 'var(--red)' : 'var(--mut)'; }

let SERVICE = {};

function renderService(o) {
  SERVICE = o.service || {};
  for (const bot of ['bot55', 'bot56', 'bot57']) {
    const tag = bot.slice(3);
    const out = SERVICE[bot] === 'out';
    const chip = $(`b${tag}svc`), card = $(`card${tag}`), btn = $(`b${tag}_svc`);
    if (chip) {
      chip.textContent = out ? 'FUERA DE SERVICIO' : 'EN SERVICIO';
      chip.className = 'svc ' + (out ? 'out' : 'on');
    }
    if (card) card.classList.toggle('out', out);
    if (btn) {
      btn.textContent = out ? 'Volver a servicio' : 'Fuera de servicio';
      btn.classList.toggle('in', out);
    }
    // Fuera de servicio: el servidor rechaza arrancar. Flatten y HALT siguen vivos
    // a propósito: cerrar una posición abierta nunca debe quedar bloqueado.
    for (const act of ['start', 'resume']) {
      const b = $(`b${tag}_${act}`);
      if (b) {
        b.disabled = out;
        b.title = out ? 'Bot fuera de servicio' : '';
      }
    }
  }
}

function renderOverview(o) {
  OVER = o;
  const q = (o.quotes || []).find(x => x.symbol === symbol);
  if (q) {
    $('symPrice').textContent = '$' + fmt(q.last, priceFmt(q.last).precision);
    $('symPrice').style.color = q.change >= 0 ? 'var(--green)' : 'var(--red)';
    $('symChg').textContent = (q.change >= 0 ? '+' : '') + q.change.toFixed(2) + '%';
    $('symChg').style.color = q.change >= 0 ? 'var(--green)' : 'var(--red)';
  }
  $('symName').textContent = symbol;
  $('clock').textContent = new Date(o.now).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit', second:'2-digit'});
  $('unread').textContent = o.alert_unread || 0;
  $('unread').hidden = !(o.alert_unread > 0);
  $('connTxt').textContent = 'datos';
  $('connDot').style.background = 'var(--green)';

  const wl = o.quotes || [];
  $('watchCount').textContent = wl.length;
  setList($('watchlist'), wl.map(x => {
    const ch = x.change;
    return `<div class="wrow ${x.symbol===symbol?'on':''}" data-sym="${x.symbol}">` +
      `<span class="wsym">${base(x.symbol)}</span>` +
      `<span class="wpx">${fmt(x.last, priceFmt(x.last).precision)}</span>` +
      `<span class="wchg" style="color:${ch>=0?'var(--green)':'var(--red)'}">${ch>=0?'+':''}${ch.toFixed(2)}%</span></div>`;
  }).join(''));
  document.querySelectorAll('.wrow').forEach(row => row.onclick = () => {
    symbol = row.dataset.sym;
    document.querySelectorAll('.wrow').forEach(r => r.classList.toggle('on', r.dataset.sym === symbol));
    lastDrawKey = ''; saveWorkspace(); syncTf(); loadChart(true);
    renderOverview(OVER);
  });

  const b55 = o.bot55 || {};
  $('b55dot').className = 'dot ' + (!b55.alive ? 'off' : b55.halted ? 'warn' : '');
  $('b55state').textContent = !b55.alive ? 'DETENIDO' : b55.halted ? 'HALT' : 'ACTIVO';
  $('b55state').style.color = !b55.alive ? 'var(--red)' : b55.halted ? 'var(--amber)' : 'var(--green)';
  const lim = b55.limits || {};
  $('b55eq').textContent = '$' + fmt(lim.equity_virtual || 500, 2);
  $('b55risk').textContent = ((lim.risk_pct || 0.004) * 100).toFixed(2) + '% · $' +
    fmt((lim.equity_virtual || 500) * (lim.risk_pct || 0.004), 2);
  const p55 = (b55.limits && b55.limits.ai)
    ? (b55.position ? 1 : 0)
    : (o.account?.positions || []).filter(p => (b55.symbols || []).map(s => s + 'USDT').includes(p.symbol)).length;
  $('b55pos').textContent = p55;
  $('b55scan').textContent = (b55.iso || '').slice(11,19) || '—';
  const s55 = (b55.signals || [])[0];
  $('b55sig').textContent = s55 ? `última: ${s55.symbol} ${s55.side===1?'LONG':s55.side===-1?'SHORT':'—'} · ${s55.reason||''}` : 'sin señal operativa reciente';

  const b56 = o.bot56 || {};
  PLAN = b56.plan || null;
  renderPlan(PLAN);
  drawOverlay();
  $('b56dot').className = 'dot ' + (b56.alive ? '' : 'off');
  $('b56state').textContent = b56.label || '—';
  $('b56state').style.color = b56.alive ? 'var(--txt)' : 'var(--red)';
  $('b56eq').textContent = '$' + fmt(b56.equity || 500, 2);
  const pnl = (b56.equity || 500) - (b56.initial || 500);
  $('b56pnl').textContent = (pnl>=0?'+':'') + '$' + fmt(pnl, 2);
  $('b56pnl').style.color = pnlColor(pnl);
  $('b56win').textContent = b56.n ? `${b56.wins}/${b56.n} · ${b56.winrate.toFixed(1)}%` : '—';
  const pos = b56.pos || {};
  $('b56pos').textContent = pos.phase === 'open' ? (pos.side===1?'LONG':'SHORT') + ' ' + fmt(pos.entry,1) : pos.phase === 'pending' ? 'PENDIENTE' : 'FLAT';
  $('b56sub').textContent = b56.last_scan ? `scan ${b56.last_scan.slice(11,19)} UTC · ${b56.n} cerradas` : 'sin latido';

  const b57 = o.bot57 || {};
  B57 = b57;
  const ps57 = b57.positions || [];
  const pd57 = b57.pending || [];
  const all57 = [...ps57.map(p => ({...p, kind: 'open'})), ...pd57.map(p => ({...p, kind: 'limit'}))];
  $('b57dot').className = 'dot ' + (!b57.alive ? 'off' : b57.halted ? 'warn' : '');
  $('b57state').textContent = !b57.alive ? 'DETENIDO' : b57.halted ? 'HALT' : (b57.hedge ? 'HEDGE' : 'ONE-WAY');
  $('b57state').style.color = !b57.alive ? 'var(--red)' : b57.halted ? 'var(--amber)' : 'var(--green)';
  $('b57pos').textContent = all57.length ? all57.map(p => `${p.side}${p.kind==='limit'?' LÍM':''} ${fmt(p.qty,4)}`).join(' · ') : 'FLAT';
  $('b57entry').textContent = all57.length ? all57.map(p => `${p.kind==='limit'?'L:':''}${fmt(p.entry, 1)}`).join(' · ') : '—';
  $('b57levels').textContent = all57.length ? all57.map(p => `${fmt(p.stop,1)} / ${fmt(p.target,1)}`).join(' · ') : '—';
  $('b57partial').textContent = ps57.length ? (ps57.some(p => p.partial) ? 'SÍ · BE' : 'NO') : '—';
  $('b57pnl').textContent = ps57.length ? (b57.upnl >= 0 ? '+' : '') + '$' + fmt(b57.upnl, 2) : '—';
  $('b57pnl').style.color = ps57.length ? pnlColor(b57.upnl) : 'var(--mut)';
  const mtf = b57.mtf || {};
  if (mtf.enabled && mtf.tfs) {
    const ar = {up: '↑', down: '↓', lateral: '→'};
    const chips = ['1m','15m','1h','4h','1d'].map(tf => {
      const s = (mtf.tfs || {})[tf] || {};
      return `${tf}<span style="opacity:.9">${ar[s.state] || '·'}</span>`;
    }).join(' ');
    const col = mtf.bias > 0 ? 'var(--green)' : mtf.bias < 0 ? 'var(--red)' : 'var(--mut)';
    const sc = (mtf.score > 0 ? '+' : '') + Number(mtf.score || 0).toFixed(2);
    setList($('b57mtf'), `<span style="color:${col}">${chips} · ${mtf.state} ${sc} · fácil: ${mtf.side}</span>`);
  } else {
    $('b57mtf').textContent = '—';
  }
  $('b57sub').textContent = b57.alive
    ? `últ ${fmt(b57.last,1)} · mark ${fmt(b57.mark,1)} · basis ${(b57.basis_pct||0)>=0?'+':''}${fmt(b57.basis_pct||0,3)}% vs real · ${pd57.length} límite(s) · ${ps57.length} abierta(s)`
    : 'BOT57 sin proceso';
  const exp = pd57.map(p => p.expires_ts || (p.created_ts ? p.created_ts + 30*60000 : 0)).filter(v => v > 0);
  if (exp.length) {
    const mins = Math.max(0, Math.round((Math.min(...exp) - Date.now()) / 60000));
    $('b57sub').textContent += ` · vence ${mins}m`;
  }
  PLAN57 = [
    ...ps57.map(p => ({...p, phase: 'open'})),
    ...pd57.map(p => ({...p, phase: 'pending'})),
  ];
  PLAN57_SYMBOL = b57.symbol || 'BTCUSDT';
  RANGE57 = b57.range || null;
  drawOverlay();
  renderService(o);

  const al = o.alerts || [];
  $('alerts').className = al.length ? '' : 'empty';
  setHTML($('alerts'), al.length ? al.slice(0,6).map(a => {
    const t = new Date(a.ts).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'});
    const side = a.side===1?'L':a.side===-1?'S':'—';
    return `<div class="alert"><span>${t}</span><span><b class="src">${a.src}</b> ${base(a.symbol)} ` +
      `<span class="${a.side===1?'s-long':'s-short'}">${side}</span> <b>${esc(a.reason||'')}</b></span>` +
      `<span>${a.entry?fmt(a.entry,1):''}</span></div>`;
  }).join('') : 'sin señales recientes');

  syncCtl('b55', !!b55.alive, !!b55.halted);
  syncCtl('b56', !!b56.alive, !!b56.halted);
  renderManual(b57);
  renderAudit(o.audit || []);
  if (view === 'alerts') loadAlerts();

  $('acctbal').textContent = '$' + fmt(o.account?.balance || 0, 2);
  $('acctpos').textContent = (o.account?.positions || []).length;
}

function syncCtl(prefix, alive, halted) {
  const start = $(prefix + '_start'), stop = $(prefix + '_stop'), halt = $(prefix + '_halt');
  if (!start) return;
  start.disabled = alive;
  stop.disabled = !alive;
  halt.textContent = halted ? 'Reanudar' : 'HALT';
  halt.dataset.action = halted ? 'resume' : 'halt';
}

/* ---- orden manual de BOT57: el botón solo encola; el bot ejecuta ---- */
function manualQty(notional) {
  const mark = Number(B57.mark || B57.last || 0);
  if (!(mark > 0)) return 0;
  // el exchange trunca a stepSize 0.001 BTC: el preview muestra lo que se envía, no lo que sale de dividir
  return Math.floor((notional / mark) * 1000) / 1000;
}

function manualDesc(kind, side, notional) {
  const c = B57.config || {};
  if (kind === 'close') {
    const p = (B57.positions || []).find(x => x.side === side) || {};
    return `Cierra ${side} ${fmt(p.qty, 4)} BTC a mercado, cancela su stop y su TP y registra el cierre en el ledger como manual. Irreversible.`;
  }
  const qty = manualQty(notional);
  const stopPct = Number(c.min_stop_pct || 0.5);
  const risk = notional * stopPct / 100;
  const eq = Number(c.equity || 500) || 500;
  return `MARKET ${side} por ${notional} USDT (~${qty.toFixed(4)} BTC @ ${fmt(Number(B57.mark || 0), 1)}). `
    + `BOT57 coloca stop y TP en el exchange en la misma pasada: nivel del mapa 100x si hay zona; `
    + `si no, stop ${stopPct}% y TP ${Number(c.min_rr || 2)}R. Si salta el stop se pierden ≈ ${risk.toFixed(2)} USDT `
    + `(${(risk / eq * 100).toFixed(2)}% del equity). Exige el bot en marcha y sin HALT.`;
}

function renderManual(b57) {
  const prev = $('b57manPrev');
  if (!prev) return;
  const notional = Number($('b57notional').value || 0);
  const mark = Number(b57.mark || b57.last || 0);
  prev.textContent = mark > 0 && notional > 0
    ? `${(Math.floor((notional / mark) * 1000) / 1000).toFixed(3)} BTC ≈ ${Math.round((Math.floor((notional / mark) * 1000) / 1000) * mark)} USDT @ ${fmt(mark, 1)}` : '—';
  const ps = b57.positions || [];
  const has = s => ps.some(p => String(p.side).toUpperCase() === s);
  const why = !b57.alive ? 'BOT57 está parado: arráncalo para que la orden nazca con stop y TP'
    : b57.halted ? 'HALT activo: reanúdalo para abrir, cerrar sigue disponible'
    : 'este lado ya tiene posición abierta';
  [['b57_long', 'LONG', 'open'], ['b57_short', 'SHORT', 'open'],
   ['b57_closeL', 'LONG', 'close'], ['b57_closeS', 'SHORT', 'close']].forEach(([id, s, kind]) => {
    const b = $(id);
    if (!b) return;
    const off = kind === 'open' ? (!b57.alive || !!b57.halted || has(s))
                                : (!b57.alive || !has(s));
    b.disabled = off;
    b.title = off ? why : (kind === 'open' ? `abrir ${s} a mercado` : `cerrar ${s} a mercado`);
  });
  const st = $('b57manState');
  const pend = b57.manual_pending, last = b57.manual;
  if (pend && pend.id) {
    st.style.color = 'var(--amber)';
    st.textContent = `⏳ ${pend.kind === 'open' ? 'entrada' : 'cierre'} ${pend.side} encolada (${pend.id}) · el bot la toma en el próximo ciclo`;
  } else if (last && last.ts) {
    const t = new Date(last.ts).toLocaleTimeString([], {hour: '2-digit', minute: '2-digit', second: '2-digit'});
    st.style.color = last.ok ? 'var(--green)' : 'var(--red)';
    st.textContent = `${last.ok ? '✔' : '✖'} ${t} · ${last.detail || ''}`;
  } else {
    st.style.color = 'var(--mut)';
    st.textContent = 'sin órdenes manuales todavía';
  }
}

function renderAudit(a) {
  const el = $('auditlog');
  if (!a.length) { el.className = 'empty'; el.textContent = 'sin acciones'; return; }
  el.className = '';
  setList(el, a.slice(0,5).map(x => {
    const t = new Date(x.ts).toLocaleTimeString([], {hour:'2-digit', minute:'2-digit'});
    return `<div class="auditrow"><span>${t}</span><span><b>${x.bot.toUpperCase()}</b> ${esc(x.action)} ` +
      `<span class="${x.ok?'ok':'bad'}">${x.ok?'ok':'error'}</span></span><span title="${esc(x.detail)}">${esc((x.detail||'').slice(0,26))}</span></div>`;
  }).join(''));
}

const ACTION_TEXT = {
  start: ['Iniciar', 'Arranca el loop en testnet. No abre una operación por sí solo: espera señal.'],
  stop: ['Parar', 'Detiene el proceso. Las posiciones abiertas conservan su stop en el exchange.'],
  halt: ['Activar HALT', 'Bloquea entradas nuevas. No cierra la posición abierta.'],
  resume: ['Reanudar', 'Quita el HALT y permite entradas nuevas en el próximo ciclo.'],
  flatten: ['Flatten', 'Cierra a mercado todas las posiciones del bot y cancela sus órdenes. Es irreversible.'],
  service_out: ['Fuera de servicio', 'Lo saca del servicio: escribe HALT, detiene el proceso y el DESK rechaza arrancarlo hasta que lo devuelvas a servicio.'],
  service_in: ['Volver a servicio', 'Permite otra vez arrancar y reanudar el bot. No lo arranca por sí solo.']
};

function openConfirm(bot, action, extra) {
  extra = extra || {};
  pendingAction = {bot, action, ...extra};
  let title, desc;
  if (String(action).startsWith('manual_')) {
    const kind = action === 'manual_open' ? 'open' : 'close';
    title = (kind === 'open' ? 'Entrada manual' : 'Cierre manual') + ' ' + extra.side;
    desc = manualDesc(kind, extra.side, extra.notional);
    bot = 'BOT57';
  } else {
    const t = ACTION_TEXT[action] || [action, ''];
    title = t[0];
    desc = t[1];
  }
  $('mtitle').textContent = title + ' · ' + String(bot).toUpperCase();
  $('mdesc').textContent = desc;
  $('mconfirm').value = '';
  $('mgo').disabled = true;
  $('merror').textContent = '';
  $('modal').hidden = false;
  setTimeout(() => $('mconfirm').focus(), 50);
}

function closeModal() { $('modal').hidden = true; pendingAction = null; }

async function executeAction() {
  if (!pendingAction) return;
  const {bot, action, side, notional} = pendingAction;
  const confirm = $('mconfirm').value.trim().toUpperCase();
  if (confirm !== 'CONFIRMAR') { $('merror').textContent = 'Debes escribir CONFIRMAR'; return; }
  $('mgo').disabled = true;
  const manual = String(action).startsWith('manual_');
  try {
    const r = await fetch(manual ? '/api/manual' : '/api/control', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify(manual
        ? {kind: action === 'manual_open' ? 'open' : 'close', side, notional, confirm}
        : {bot, action, confirm})});
    const d = await r.json();
    if (!d.ok) throw new Error(d.error || 'rechazado');
    closeModal();
    toast(d.detail || 'ok');
    await refreshOverview();
  } catch (e) {
    $('merror').textContent = e.message;
    $('mgo').disabled = false;
  }
}

function toast(msg) {
  const t = $('toast');
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(toast._t);
  toast._t = setTimeout(() => { t.hidden = true; }, 5000);
}

function switchView(v) {
  view = v;
  $('chartView').hidden = v !== 'chart';
  $('pnlView').hidden = v !== 'pnl';
  $('alertsView').hidden = v !== 'alerts';
  document.querySelectorAll('.vbtn').forEach(b => b.classList.toggle('on', b.dataset.view === v));
  $('tfbar').style.display = v === 'chart' ? 'flex' : 'none';
  if (v === 'chart') resize();
  if (v === 'pnl') loadPnl();
  if (v === 'alerts') loadAlerts();
}

async function loadPnl() {
  try {
    const bot = $('pnlBot').value, days = $('pnlDays').value;
    PNL = await fetch(`/api/pnl?bot=${bot}&days=${days}`, {cache:'no-store'}).then(r => r.json());
    const s = PNL.summary || {};
    const stats = [
      ['PnL realizado', (s.pnl >= 0 ? '+' : '') + '$' + fmt(s.pnl || 0, 2), (s.pnl >= 0 ? 'var(--green)' : 'var(--red)'), 'USDT · '+PNL.days+'d'],
      ['Operaciones', s.n || 0, 'var(--txt)', `${s.wins || 0} ganadas`],
      ['Acierto', (s.n ? (s.winrate || 0).toFixed(1)+'%' : '—'), 'var(--txt)', 'cerradas'],
      ['Profit factor', (s.n ? (s.pf >= 99 ? '∞' : (s.pf || 0).toFixed(2)) : '—'), 'var(--txt)', 'bruto'],
      ['Max drawdown', (s.maxdd || 0).toFixed(1)+'%', 'var(--amber)', 'sobre ' + fmt(s.initial || 500, 0)]
    ];
    if (s.open_pnl !== null && s.open_pnl !== undefined) {
      stats.splice(1, 0, ['PnL abierto', (s.open_pnl >= 0 ? '+' : '') + '$' + fmt(s.open_pnl || 0, 2),
        (s.open_pnl >= 0 ? 'var(--green)' : 'var(--red)'), 'posiciones vivas']);
    }
    $('pnlSummary').innerHTML = stats.map(([l,v,c,sub]) => `<div class="pstat"><div class="l">${l}</div><div class="v" style="color:${c}">${v}</div><div class="s">${sub}</div></div>`).join('');
    const tbody = $('pnlTrades').querySelector('tbody');
    const openRow = PNL.open ? (() => {
      const t = PNL.open;
      const side = t.side === 1 ? 'LONG' : 'SHORT';
      const col = t.pnl >= 0 ? 'var(--green)' : 'var(--red)';
      return `<tr style="background:rgba(61,220,151,.06)"><td>${new Date(t.ts).toLocaleString([], {month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit'})}</td>` +
        `<td>${base(t.symbol || '')}</td><td style="color:${t.side===1?'var(--green)':'var(--red)'}">${side}</td>` +
        `<td>${fmt(t.entry, 1)}</td><td>en curso</td><td style="color:${col}">${money(t.pnl)}</td>` +
        `<td style="color:var(--amber)">ABIERTA · SL ${fmt(t.sl,1)} · TP ${fmt(t.tp,1)}</td></tr>`;
    })() : '';
    const closedRows = PNL.trades && PNL.trades.length ? PNL.trades.map(t => {
      const side = t.side === 1 ? 'LONG' : 'SHORT';
      const col = t.pnl >= 0 ? 'var(--green)' : 'var(--red)';
      return `<tr><td>${new Date(t.ts).toLocaleString([], {month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit'})}</td>` +
        `<td>${base(t.symbol || '')}</td><td style="color:${t.side===1?'var(--green)':'var(--red)'}">${side}</td>` +
        `<td>${fmt(t.entry, 1)}</td><td>${fmt(t.exit, 1)}</td><td style="color:${col}">${money(t.pnl)}</td><td>${esc(t.reason || '')}</td></tr>`;
    }).join('') : '';
    tbody.innerHTML = openRow + closedRows ||
      '<tr><td colspan="7" style="color:#5f6b77">sin operaciones cerradas en el periodo</td></tr>';
    drawPnl();
  } catch (e) {
    $('pnlSummary').innerHTML = `<div class="pstat"><div class="l">error</div><div class="v" style="color:var(--red)">—</div><div class="s">${esc(e.message)}</div></div>`;
  }
}

function drawPnl() {
  const c = $('pnlChart');
  const w = c.clientWidth, h = 250;
  if (!w) return;
  const r = devicePixelRatio || 1;
  c.width = w * r; c.height = h * r;
  const x = c.getContext('2d'); x.scale(r, r); x.clearRect(0, 0, w, h);
  const d = PNL && PNL.daily || [];
  x.font = '10px monospace';
  if (!d.length) {
    x.fillStyle = '#5f6b77'; x.textAlign = 'center';
    x.fillText('sin PnL cerrado todavía', w / 2, h / 2);
    return;
  }
  const maxAbs = Math.max(1, ...d.map(v => Math.abs(v.pnl)));
  const zero = h / 2, bw = Math.max(2, (w - 50) / d.length - 2);
  for (let i = 0; i < d.length; i++) {
    const val = d[i].pnl, bh = Math.abs(val) / maxAbs * (h / 2 - 22);
    const bx = 42 + i * ((w - 50) / d.length);
    x.fillStyle = val >= 0 ? 'rgba(52,211,153,.7)' : 'rgba(248,113,113,.7)';
    x.fillRect(bx, val >= 0 ? zero - bh : zero, bw, Math.max(bh, 1));
  }
  x.strokeStyle = '#1b2530'; x.beginPath(); x.moveTo(40, zero); x.lineTo(w - 8, zero); x.stroke();
  x.fillStyle = '#5f6b77'; x.textAlign = 'left';
  x.fillText('+$' + fmt(maxAbs, 2), 4, 14);
  x.fillText('-$' + fmt(maxAbs, 2), 4, h - 8);
  x.fillText(d[0].date, 42, h - 2);
  x.textAlign = 'right'; x.fillText(d[d.length-1].date, w - 8, h - 2);
}

async function loadAlerts() {
  try {
    const d = await fetch('/api/alerts?limit=100', {cache:'no-store'}).then(r => r.json());
    const rows = d.alerts || [];
    const page = $('alertsPage');
    page.innerHTML = rows.length ? rows.map(a => {
      const t = new Date(a.ts).toLocaleString([], {month:'2-digit', day:'2-digit', hour:'2-digit', minute:'2-digit'});
      return `<div class="alertitem ${a.read?'read':''}"><span class="lv ${a.level}">${a.level}</span>` +
        `<span>${a.source}<br>${t}</span><div><b>${esc(a.title)}</b><small>${esc(a.detail)}</small></div></div>`;
    }).join('') : 'sin alertas todavía';
    $('unread').textContent = d.unread || 0;
    $('unread').hidden = !(d.unread > 0);
  } catch (e) { $('alertsPage').textContent = 'error: ' + e.message; }
}

async function markRead() {
  try {
    await fetch('/api/alerts/read', {method:'POST', headers:{'Content-Type':'application/json'},
      body: JSON.stringify({all:true})});
    await loadAlerts();
    await refreshOverview();
  } catch (e) { toast('no se pudo marcar: ' + e.message); }
}


async function refreshOverview() {
  /* Sin esto, un /api/overview lento (>5 s) se solapa con el siguiente tick y
     las respuestas llegan desordenadas: el DOM se repinta en oleadas = titileo. */
  if (refreshOverview._busy) return;
  refreshOverview._busy = true;
  try {
    const o = await fetch('/api/overview', {cache: 'no-store'}).then(r => r.json());
    renderOverview(o);
  } catch (e) {
    $('connTxt').textContent = 'sin conexión';
    $('connDot').style.background = 'var(--red)';
  } finally {
    refreshOverview._busy = false;
  }
}

document.querySelectorAll('.tf').forEach(btn => { btn.classList.toggle('on', btn.dataset.tf === interval); btn.onclick = () => {
  interval = btn.dataset.tf;
  document.querySelectorAll('.tf').forEach(b => b.classList.toggle('on', b === btn));
  lastDrawKey = ''; saveWorkspace(); loadChart(true);
}; });


document.querySelectorAll('.ctl[data-bot]').forEach(btn => btn.onclick = () => openConfirm(btn.dataset.bot, btn.dataset.action));
/* Orden manual BOT57: los cuatro botones solo abren el modal de CONFIRMAR. */
document.querySelectorAll('.ctl[data-man]').forEach(btn => btn.onclick = () => {
  const notional = Number($('b57notional').value || 0);
  openConfirm('bot57', 'manual_' + btn.dataset.man,
              {side: btn.dataset.side, notional});
});
if ($('b57notional')) $('b57notional').oninput = () => renderManual(B57);
$('mcancel').onclick = closeModal;
$('mgo').onclick = executeAction;
$('mconfirm').oninput = () => { $('mgo').disabled = $('mconfirm').value.trim().toUpperCase() !== 'CONFIRMAR'; };
$('mconfirm').onkeydown = e => { if (e.key === 'Enter' && !$('mgo').disabled) executeAction(); };

/* Botón "Fuera de servicio": la acción depende del estado vigente, no del HTML. */
document.querySelectorAll('.ctl[data-svc]').forEach(btn => btn.onclick = () => {
  const bot = btn.dataset.bot;
  openConfirm(bot, SERVICE[bot] === 'out' ? 'service_in' : 'service_out');
});

/* Plegar (–) y maximizar (⛶) cada tarjeta de bot; el plegado se recuerda. */
const CARDSTATE = (() => {
  try { return JSON.parse(localStorage.getItem('desk.cards') || '{}'); } catch { return {}; }
})();

function applyCardState(card) {
  card.classList.toggle('min', !!CARDSTATE[card.id]);
  card.querySelector('[data-cardact="min"]').textContent = CARDSTATE[card.id] ? '+' : '–';
}

document.querySelectorAll('.card.bot').forEach(card => {
  applyCardState(card);
  card.querySelectorAll('[data-cardact]').forEach(btn => btn.onclick = ev => {
    ev.stopPropagation();
    const id = btn.dataset.card, el = $(id);
    if (btn.dataset.cardact === 'min') {
      CARDSTATE[id] = !CARDSTATE[id];
      localStorage.setItem('desk.cards', JSON.stringify(CARDSTATE));
      applyCardState(el);
    } else {
      const already = el.classList.contains('max');
      document.querySelectorAll('.card.bot.max').forEach(x => x.classList.remove('max'));
      if (!already) el.classList.add('max');
      el.scrollIntoView({block: 'nearest'});
    }
  });
});

document.addEventListener('keydown', e => {
  if (e.key === 'Escape') document.querySelectorAll('.card.bot.max').forEach(x => x.classList.remove('max'));
});
$('modal').onclick = e => { if (e.target === $('modal')) closeModal(); };



const BUILTIN_TPL = {
  scalp: {symbol:'BTCUSDT', interval:'5m', ema:true, don:false, label:'BTC scalp 5m'},
  liquidez: {symbol:'BTCUSDT', interval:'15m', ema:false, don:true, label:'BTC liquidez 15m'},
  swing: {symbol:'ETHUSDT', interval:'4h', ema:true, don:true, label:'ETH swing 4h'},
  xrp: {symbol:'XRPUSDT', interval:'1h', ema:true, don:true, label:'XRP 1h'}
};

function allTemplates() {
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem('desk.templates') || '{}'); } catch (e) {}
  return {...BUILTIN_TPL, ...saved};
}
function saveWorkspace() {
  localStorage.setItem('desk.workspace', JSON.stringify({symbol, interval, viewBars, ema:showEma, don:showDon, layout, secondaries: secondaries.map(s => ({symbol:s.symbol, interval:s.interval})), liq:showLiq, liqTier, liqUnit, ops:showOps}));
}
function syncTf() {
  document.querySelectorAll('.tf').forEach(b => b.classList.toggle('on', b.dataset.tf === interval));
}
function renderTemplates() {
  const sel = $('tplSel'), cur = sel.value;
  const t = allTemplates();
  sel.innerHTML = '<option value="">Plantilla…</option>' + Object.keys(t).map(k =>
    `<option value="${k}">${esc(t[k].label || k)}</option>`).join('');
  if (cur && t[cur]) sel.value = cur;
}
function applyTemplate(name) {
  const t = allTemplates()[name];
  if (!t) return;
  symbol = t.symbol; interval = t.interval;
  showEma = t.ema !== false; showDon = t.don !== false;
  lastDrawKey = '';
  syncTf(); applyIndicators(); saveWorkspace();
  loadChart(true);
  $('tplSel').value = '';
}
function saveCurrentTemplate() {
  const name = (prompt('Nombre de la plantilla:') || '').trim();
  if (!name) return;
  let saved = {};
  try { saved = JSON.parse(localStorage.getItem('desk.templates') || '{}'); } catch (e) {}
  saved[name.toLowerCase().replace(/\s+/g, '-')] = {symbol, interval, ema:showEma, don:showDon, label:name};
  localStorage.setItem('desk.templates', JSON.stringify(saved));
  renderTemplates();
  toast('Plantilla guardada: ' + name);
}

document.querySelectorAll('.vbtn').forEach(b => b.onclick = () => switchView(b.dataset.view));
$('bellBtn').onclick = () => switchView('alerts');
$('pnlBot').onchange = loadPnl;
$('pnlDays').onchange = loadPnl;
$('markRead').onclick = markRead;
document.querySelectorAll('.drawbtn').forEach(b => b.onclick = () => setTool(b.dataset.tool));
$('drawClear').onclick = () => { drawings = []; pendingDraw = null; saveDrawings(); drawOverlay(); setTool('cursor'); };
$('indEma').onclick = () => { showEma = !showEma; applyIndicators(); saveWorkspace(); };
$('indDon').onclick = () => { showDon = !showDon; applyIndicators(); saveWorkspace(); };
$('opsToggle').onclick = () => { showOps = !showOps; $('opsToggle').classList.toggle('on', showOps); saveWorkspace(); drawOverlay(); };
$('liqToggle').onclick = () => {
  showLiq = !showLiq;
  $('liqToggle').classList.toggle('on', showLiq);
  drawOverlay();
};
$('liqTier').onchange = () => { liqTier = $('liqTier').value; loadLiquidity(); if (showHeat) loadHeat(true); };
$('liqUnit').onclick = () => {
  liqUnit = liqUnit === '#' ? '%' : '#';
  $('liqUnit').textContent = liqUnit;
  loadLiquidity();
};
$('heatToggle').onclick = () => {
  showHeat = !showHeat;
  $('heatToggle').classList.toggle('on', showHeat);
  if (showHeat) loadHeat(true); else drawOverlay();
};
$('tplSel').onchange = e => { if (e.target.value) applyTemplate(e.target.value); };
$('tplSave').onclick = saveCurrentTemplate;
document.querySelectorAll('.layoutbtn').forEach(b => b.onclick = () => setLayout(b.dataset.layout));

/* ---------------- paneles laterales plegables + maximizar gráficos ---------------- */
const PANEL_KEY = 'desk.panels';
let panels = {watch: true, right: true};
try { panels = Object.assign(panels, JSON.parse(localStorage.getItem(PANEL_KEY) || '{}')); } catch (e) {}

function applyPanels() {
  const shell = document.querySelector('.shell');
  shell.classList.toggle('hide-watch', !panels.watch);
  shell.classList.toggle('hide-right', !panels.right);
  $('watchShow').classList.toggle('show', !panels.watch);
  $('rightShow').classList.toggle('show', !panels.right);
  try { localStorage.setItem(PANEL_KEY, JSON.stringify(panels)); } catch (e) {}
  resize(); drawLiqProfile(); if (view === 'pnl') drawPnl();
  requestAnimationFrame(() => { resize(); drawLiqProfile(); });
}
function toggleWatch() { panels.watch = !panels.watch; applyPanels(); }
function toggleRight() { panels.right = !panels.right; applyPanels(); }

function toggleMax(el) {
  if (!el) return;
  const on = el.classList.toggle('maxed');
  const btn = el.id === 'chartView' ? $('maxBtn') : el.querySelector('.maxbtn');
  if (btn) btn.classList.toggle('on', on);
  resize(); drawLiqProfile(); if (view === 'pnl') drawPnl();
  requestAnimationFrame(() => { resize(); drawLiqProfile(); });
}
function unmaxAll() {
  document.querySelectorAll('.maxed').forEach(el => {
    el.classList.remove('maxed');
    const btn = el.id === 'chartView' ? $('maxBtn') : el.querySelector('.maxbtn');
    if (btn) btn.classList.remove('on');
  });
  resize();
  requestAnimationFrame(resize);
}

$('watchHide').onclick = toggleWatch;
$('watchShow').onclick = toggleWatch;
$('rightHide').onclick = toggleRight;
$('rightShow').onclick = toggleRight;
$('maxBtn').onclick = () => toggleMax($('chartView'));
applyPanels();

document.addEventListener('keydown', e => {
  if (e.ctrlKey || e.metaKey || e.altKey) return;
  const tag = (e.target && e.target.tagName) || '';
  if (tag === 'INPUT' || tag === 'SELECT' || tag === 'TEXTAREA') return;
  if (e.key === '[') { e.preventDefault(); toggleWatch(); }
  else if (e.key === ']') { e.preventDefault(); toggleRight(); }
  else if (e.key === 'f' || e.key === 'F') { e.preventDefault(); toggleMax($('chartView')); }
  else if (e.key === 'Escape') { unmaxAll(); }
});


renderTemplates();
syncTf();
$('liqTier').value = liqTier;
$('liqUnit').textContent = liqUnit;
$('liqToggle').classList.toggle('on', showLiq);
$('opsToggle').classList.toggle('on', showOps);
if (QP.get('layout')) layout = QP.get('layout');
setLayout(layout);

window.addEventListener('resize', () => { if (view === 'pnl') drawPnl(); drawLiqProfile(); });

if (QP.get('view')) switchView(QP.get('view'));

(async () => {
  resize();
  await refreshOverview();
  await loadChart(true);
  setInterval(refreshOverview, 5000);
  setInterval(() => {
    /* Igual que el overview: no solapar dos cargas del gráfico. */
    if (loadChart._busy) return;
    loadChart._busy = true;
    loadChart(false).finally(() => { loadChart._busy = false; });
  }, 10000);
})();