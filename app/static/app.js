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
