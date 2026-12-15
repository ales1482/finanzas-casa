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

// Reglas en vivo: al escribir la descripción se elige la categoría
function normTxt(s) { return (s || '').normalize('NFD').replace(/[̀-ͯ]/g, '').toUpperCase().replace(/\s+/g, ' ').trim(); }
function ruleFor(rules, desc) { const d = normTxt(desc); return rules.find(r => r.k && d.includes(r.k)); }
function ruleAuto(descEl, catEl, rules, hintEl, locked) {
  if (!descEl || !catEl) return;
  let manual = locked;
  catEl.addEventListener('change', () => { manual = !!catEl.value; });
  descEl.addEventListener('input', () => {
    if (manual) return;
    const r = ruleFor(rules, descEl.value);
    catEl.value = r ? r.c : '';
    if (hintEl) hintEl.textContent = r ? `Categoría elegida por la regla «${r.kw}». Puedes cambiarla.` : 'Se elige sola según las reglas al escribir la descripción.';
  });
}
