function fillEnv(sel, accId, envs, label) {
  if (!sel) return false;
  const list = envs[accId] || [];
  const cur = sel.dataset.selected || sel.value;
  sel.innerHTML = '<option value="">' + (label || 'Sin sobre') + '</option>' +
    list.map(e => `<option value="${e.id}" ${String(e.id) === String(cur) ? 'selected' : ''}>${e.name}</option>`).join('');
  return list.length > 0;
}
function txForm(ENV, CUR) {
  const f = document.getElementById('txform'); if (!f) return;
  const acc = f.querySelector('#acc'), toacc = f.querySelector('#toacc');
  function upd() {
    const kind = f.querySelector('input[name=kind]:checked').value;
    document.getElementById('xfer').style.display = kind === 'transferencia' ? '' : 'none';
    document.getElementById('acclabel').textContent = kind === 'transferencia' ? 'Desde la cuenta' : 'Cuenta';
    document.getElementById('envbox').style.display = fillEnv(f.querySelector('#env'), acc.value, ENV) ? '' : 'none';
    document.getElementById('toenvbox').style.display = fillEnv(f.querySelector('#toenv'), toacc.value, ENV) ? '' : 'none';
    const diff = toacc.value && CUR[acc.value] !== CUR[toacc.value];
    document.getElementById('toamtbox').style.display = diff ? '' : 'none';
    document.getElementById('tocur').textContent = diff ? '(' + CUR[toacc.value] + ')' : '';
  }
  f.addEventListener('change', e => { if (e.target.tagName === 'SELECT' && e.target.id.includes('env')) e.target.dataset.selected = e.target.value; upd(); });
  upd();
}
if ('serviceWorker' in navigator) navigator.serviceWorker.register('/sw.js').catch(() => {});

// Formato de montos: 50,000.00
function fmtNum(v) { return Number(v).toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2}); }
document.addEventListener('focusout', e => {
  const el = e.target;
  if (el.tagName !== 'INPUT' || el.getAttribute('inputmode') !== 'decimal') return;
  if (/rate/.test(el.name || '') || el.id === 'rate' || el.classList.contains('lrate')) return;  // las tasas no
  const raw = el.value.trim(); if (!raw) return;
  const n = parseFloat(raw.replace(/,/g, ''));
  if (!isNaN(n)) { el.value = fmtNum(n); el.dispatchEvent(new Event('input', {bubbles: true})); }
});

// Reglas en vivo: al escribir la descripción se elige la categoría (también con coincidencias parciales)
function normTxt(s) { return (s || '').normalize('NFD').replace(/[\u0300-\u036f]/g, '').toUpperCase().replace(/\s+/g, ' ').trim(); }
function wordsOf(s) { return normTxt(s).split(/[^A-Z0-9]+/).filter(w => w.length >= 3); }
function lev(a, b) {
  const m = a.length, n = b.length, d = Array.from({length: m + 1}, (_, i) => [i]);
  for (let j = 1; j <= n; j++) d[0][j] = j;
  for (let i = 1; i <= m; i++) for (let j = 1; j <= n; j++)
    d[i][j] = Math.min(d[i - 1][j] + 1, d[i][j - 1] + 1, d[i - 1][j - 1] + (a[i - 1] === b[j - 1] ? 0 : 1));
  return d[m][n];
}
function similar(a, b) {
  if (a === b) return true;
  if (Math.min(a.length, b.length) < 4) return false;
  if (a.startsWith(b) || b.startsWith(a)) return true;
  if (Math.min(a.length, b.length) < 5) return false;
  return 1 - lev(a, b) / Math.max(a.length, b.length) >= 0.8;
}
function matchScore(desc, kw) {
  const d = normTxt(desc), k = normTxt(kw);
  if (!d || !k) return 0;
  if (d.includes(k)) return 1;
  if (d.length >= 4 && k.includes(d)) return 0.9;
  if (d.replace(/ /g, '').includes(k.replace(/ /g, ''))) return 0.9;
  // todas las palabras de la regla deben aparecer (con errores pequeños)
  const kws = k.split(/[^A-Z0-9]+/).filter(w => w.length >= 3), dws = wordsOf(d);
  if (kws.some(w => w.length >= 4) && dws.length && kws.every(w => dws.some(dw => similar(dw, w)))) return 0.8;
  return 0;
}
function bestMatch(list, desc) {
  let best = null, bs = 0;
  for (const r of list) { const s = matchScore(desc, r.kw); if (s > bs) { best = r; bs = s; if (s === 1) break; } }
  return best ? {r: best, s: bs} : null;
}
function ruleFor(rules, desc) { const m = bestMatch(rules, desc); return m && m.r; }
function ruleAuto(descEl, catEl, rules, hintEl, locked, hist) {
  if (!descEl || !catEl) return;
  let manual = locked;
  const base = 'Se elige sola según tus reglas y lo que ya registraste.';
  if (hintEl && !locked) hintEl.textContent = base;
  catEl.addEventListener('change', () => { manual = !!catEl.value; if (hintEl) hintEl.textContent = manual ? 'Categoría elegida a mano.' : base; });
  descEl.addEventListener('input', () => {
    if (manual) return;
    const a = bestMatch(rules, descEl.value), b = bestMatch(hist || [], descEl.value);
    const pick = a && (!b || a.s >= b.s) ? {m: a, how: 'la regla'} : (b ? {m: b, how: 'un movimiento anterior'} : null);
    catEl.value = pick ? pick.m.r.c : '';
    if (hintEl) hintEl.textContent = pick ? `Categoría elegida por ${pick.how} «${pick.m.r.kw}». Puedes cambiarla.` : base;
  });
}

// 'PAGO TC AMERICAN EXPRESS' -> 'Pago TC American Express' (igual que en el servidor)
const KEEP_UP = new Set(['TC','USD','DOP','RD$','US$','AR','CR','DR','GESOP','TV','CCN','BHD','APAP','ATM','ID']);
const SMALLW = new Set(['de','del','la','las','el','los','y','a','en','por','para','con']);
function smartTitle(s) {
  if (!s || s !== s.toUpperCase() || !/[A-ZÁÉÍÓÚÑ]/.test(s)) return s;
  return s.split(' ').map((w, i) => {
    const core = w.replace(/[^\wÁÉÍÓÚÑÜ$]/g, '');
    if (KEEP_UP.has(core.toUpperCase()) || (/\d/.test(core) && !/^\d+(ERA|DA|RA|DO|TO|VO|NO)\.?$/.test(core))) return w;
    const low = w.toLowerCase();
    if (/^\d+(ERA|DA|RA|DO|TO|VO|NO)$/.test(core.toUpperCase())) return low;
    if (i && SMALLW.has(core.toLowerCase())) return low;
    const m = low.search(/[a-záéíóúñü]/);
    return m < 0 ? low : low.slice(0, m) + low[m].toUpperCase() + low.slice(m + 1);
  }).join(' ');
}
