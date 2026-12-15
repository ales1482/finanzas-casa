// Gráficos SVG livianos (sin librerías). Colores validados: --c-in #2b8a68, --c-out #c2410c.
const CH = {
  in: '#2b8a68', out: '#c2410c', ref: '#8a877f', grid: '#ecebe7', text: '#6b6b6b', ink: '#141414',
};
function chFmt(v, cur) { const s = Math.abs(v) >= 1e6 ? (v / 1e6).toFixed(1) + 'M' : Math.abs(v) >= 1e3 ? Math.round(v / 1e3) + 'k' : Math.round(v); return (cur ? cur + ' ' : '') + s; }
function chMoney(cents, cur) { return (cur || 'RD$') + ' ' + (cents / 100).toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2}); }
function chEmpty(el, msg) { el.innerHTML = `<div class="ch-empty">${msg}</div>`; }
function chTip(el) {
  let t = el.querySelector('.ch-tip');
  if (!t) { t = document.createElement('div'); t.className = 'ch-tip'; el.appendChild(t); }
  return {
    show(html, x, y) { t.innerHTML = html; t.style.display = 'block';
      const w = el.clientWidth, tw = t.offsetWidth; t.style.left = Math.min(Math.max(x - tw / 2, 0), w - tw) + 'px'; t.style.top = Math.max(y - t.offsetHeight - 10, 0) + 'px'; },
    hide() { t.style.display = 'none'; }
  };
}
function niceMax(v) { if (v <= 0) return 1; const p = Math.pow(10, Math.floor(Math.log10(v))); const n = v / p; return (n <= 1 ? 1 : n <= 2 ? 2 : n <= 5 ? 5 : 10) * p; }
function axisRange(vals) {
  let lo = Math.min(0, ...vals), hi = Math.max(0, ...vals);
  if (hi === lo) hi = lo + 1;
  const step = niceMax((hi - lo) / 4); lo = Math.floor(lo / step) * step; hi = Math.ceil(hi / step) * step;
  return {lo, hi, step};
}
function svgEl(w, h) { return `<svg viewBox="0 0 ${w} ${h}" width="100%" height="${h}" role="img">`; }
function gridY(W, H, P, r, toY, cur) {
  let s = '';
  for (let v = r.lo; v <= r.hi + 1e-9; v += r.step) {
    const y = toY(v);
    s += `<line x1="${P.l}" x2="${W - P.r}" y1="${y}" y2="${y}" stroke="${v === 0 ? '#d6d4ce' : CH.grid}"/>`;
    s += `<text x="${P.l - 8}" y="${y + 4}" text-anchor="end" font-size="11" fill="${CH.text}">${chFmt(v / 100)}</text>`;
  }
  return s;
}

// Línea con área suave; crosshair + tooltip
function lineChart(el, labels, values, cur, color) {
  if (!values.length || values.every(v => v === 0)) return chEmpty(el, 'Todavía no hay historial. Se irá llenando mes a mes.');
  color = color || CH.in;
  const W = Math.max(el.clientWidth, 280), H = 220, P = {l: 52, r: 14, t: 14, b: 28};
  const r = axisRange(values), n = values.length;
  const toX = i => P.l + (n === 1 ? (W - P.l - P.r) / 2 : i * (W - P.l - P.r) / (n - 1));
  const toY = v => P.t + (r.hi - v) * (H - P.t - P.b) / (r.hi - r.lo);
  let s = svgEl(W, H) + gridY(W, H, P, r, toY);
  const pts = values.map((v, i) => [toX(i), toY(v)]);
  s += `<path d="M${pts[0][0]},${toY(0)} ${pts.map(p => 'L' + p.join(',')).join(' ')} L${pts[n - 1][0]},${toY(0)} Z" fill="${color}" opacity=".08"/>`;
  s += `<path d="${pts.map((p, i) => (i ? 'L' : 'M') + p.join(',')).join(' ')}" fill="none" stroke="${color}" stroke-width="2" stroke-linejoin="round"/>`;
  const every = Math.ceil(n / 8);
  labels.forEach((l, i) => { if (i % every === 0 || i === n - 1) s += `<text x="${toX(i)}" y="${H - 8}" text-anchor="${n > 1 && i === n - 1 ? 'end' : (n > 1 && i === 0 ? 'start' : 'middle')}" font-size="11" fill="${CH.text}">${l}</text>`; });
  s += `<line class="ch-cross" x1="0" x2="0" y1="${P.t}" y2="${H - P.b}" stroke="#bdbab2" stroke-dasharray="3 3" style="display:none"/>`;
  s += `<circle class="ch-dot" r="5" fill="${color}" stroke="#fff" stroke-width="2" style="display:none"/>`;
  s += `<rect x="${P.l}" y="0" width="${W - P.l - P.r}" height="${H}" fill="transparent" class="ch-hit"/></svg>`;
  el.innerHTML = s;
  const svg = el.querySelector('svg'), tip = chTip(el), cross = el.querySelector('.ch-cross'), dot = el.querySelector('.ch-dot');
  el.querySelector('.ch-hit').addEventListener('mousemove', ev => {
    const bx = svg.getBoundingClientRect(), x = (ev.clientX - bx.left) * W / bx.width;
    const i = Math.max(0, Math.min(n - 1, Math.round((x - P.l) / ((W - P.l - P.r) / Math.max(1, n - 1)))));
    cross.setAttribute('x1', pts[i][0]); cross.setAttribute('x2', pts[i][0]); cross.style.display = '';
    dot.setAttribute('cx', pts[i][0]); dot.setAttribute('cy', pts[i][1]); dot.style.display = '';
    tip.show(`<b>${labels[i]}</b><br>${chMoney(values[i], cur)}`, pts[i][0] * bx.width / W, pts[i][1] * bx.height / H);
  });
  el.querySelector('.ch-hit').addEventListener('mouseleave', () => { tip.hide(); cross.style.display = 'none'; dot.style.display = 'none'; });
}

// Barras horizontales (magnitud por categoría), una sola serie
function hBars(el, items) {
  if (!items.length) return chEmpty(el, 'Sin gastos registrados en este mes.');
  const max = Math.max(...items.map(i => i.value)), tot = items.reduce((a, i) => a + i.value, 0);
  el.innerHTML = '<div class="hbars">' + items.map(i => `
    <div class="hb" data-tip="<b>${i.name}</b><br>${chMoney(i.value)} · ${Math.round(i.value * 100 / tot)}% del gasto">
      <div class="hb-l">${i.name}</div>
      <div class="hb-track"><i style="width:${Math.max(1, i.value * 100 / max)}%;background:${CH.in}"></i></div>
      <div class="hb-v num">${chFmt(i.value / 100)}</div></div>`).join('') + '</div>';
  bindTips(el);
}

// Progreso del presupuesto: barra real sobre pista de presupuesto
function progressBars(el, items) {
  if (!items.length) return chEmpty(el, 'No hay presupuesto para este mes.');
  el.innerHTML = '<div class="hbars">' + items.map(i => {
    const pct = i.planned ? i.actual * 100 / i.planned : (i.actual > 0 ? 100 : 0), over = pct > 100;
    return `<div class="hb" data-tip="<b>${i.name}</b><br>Real ${chMoney(i.actual)}<br>Presupuesto ${chMoney(i.planned)}<br>${over ? 'Excedido ' + chMoney(i.actual - i.planned) : 'Disponible ' + chMoney(i.planned - i.actual)}">
      <div class="hb-l">${i.name}</div>
      <div class="hb-track"><i style="width:${Math.min(100, Math.max(pct, 1))}%;background:${over ? CH.out : CH.in}"></i></div>
      <div class="hb-v num ${over ? 'neg' : ''}">${Math.round(pct)}%${over ? ' ▲' : ''}</div></div>`;
  }).join('') + '</div>';
  bindTips(el);
}

// Barras agrupadas por mes (+ línea de referencia opcional)
function groupedBars(el, labels, series, ref) {
  const all = series.flatMap(s => s.values).concat(ref ? ref.values : []);
  if (!all.length || all.every(v => v === 0)) return chEmpty(el, 'Todavía no hay datos.');
  const W = Math.max(el.clientWidth, 280), H = 230, P = {l: 52, r: 10, t: 14, b: 28};
  const r = axisRange(all), n = labels.length, k = series.length;
  const band = (W - P.l - P.r) / n, bw = Math.min(26, (band * 0.7) / k);
  const toY = v => P.t + (r.hi - v) * (H - P.t - P.b) / (r.hi - r.lo);
  let s = svgEl(W, H) + gridY(W, H, P, r, toY);
  labels.forEach((l, i) => {
    const cx = P.l + band * (i + .5), x0 = cx - (k * bw + (k - 1) * 2) / 2;
    series.forEach((se, j) => {
      const v = se.values[i], y = toY(Math.max(v, 0)), h = Math.abs(toY(v) - toY(0)), x = x0 + j * (bw + 2);
      s += `<path d="${roundTop(x, y, bw, h)}" fill="${se.color}"/>`;
    });
    s += `<text x="${cx}" y="${H - 8}" text-anchor="middle" font-size="11" fill="${CH.text}">${l}</text>`;
    s += `<rect class="ch-band" data-i="${i}" x="${P.l + band * i}" y="${P.t}" width="${band}" height="${H - P.t - P.b}" fill="transparent"/>`;
  });
  if (ref) {
    const pts = ref.values.map((v, i) => [P.l + band * (i + .5), toY(v)]);
    s += `<path d="${pts.map((p, i) => (i ? 'L' : 'M') + p.join(',')).join(' ')}" fill="none" stroke="${CH.ref}" stroke-width="2" stroke-dasharray="5 4"/>`;
    pts.forEach(p => s += `<circle cx="${p[0]}" cy="${p[1]}" r="3.5" fill="#fff" stroke="${CH.ref}" stroke-width="2"/>`);
  }
  el.innerHTML = s + '</svg>';
  const tip = chTip(el), svg = el.querySelector('svg');
  el.querySelectorAll('.ch-band').forEach(b => {
    b.addEventListener('mousemove', ev => {
      const i = +b.dataset.i, bx = svg.getBoundingClientRect(), er = el.getBoundingClientRect();
      let h = `<b>${labels[i]}</b>`;
      series.forEach(se => h += `<br><span class="sw" style="background:${se.color}"></span>${se.name}: ${chMoney(se.values[i])}`);
      if (ref) h += `<br><span class="sw ref"></span>${ref.name}: ${chMoney(ref.values[i])}`;
      tip.show(h, ev.clientX - er.left, ev.clientY - er.top);
    });
    b.addEventListener('mouseleave', () => tip.hide());
  });
}
function roundTop(x, y, w, h) {
  if (h <= 0) return '';
  const r = Math.min(4, w / 2, h);
  return `M${x},${y + h} L${x},${y + r} Q${x},${y} ${x + r},${y} L${x + w - r},${y} Q${x + w},${y} ${x + w},${y + r} L${x + w},${y + h} Z`;
}
function bindTips(el) {
  const tip = chTip(el);
  el.querySelectorAll('[data-tip]').forEach(r => {
    r.addEventListener('mousemove', ev => { const er = el.getBoundingClientRect(); tip.show(r.dataset.tip, ev.clientX - er.left, ev.clientY - er.top); });
    r.addEventListener('mouseleave', () => tip.hide());
  });
}
