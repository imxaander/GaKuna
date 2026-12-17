(() => {
  if (!['localhost','127.0.0.1'].includes(location.hostname)) return;
  const panel = document.getElementById('baseline-panel');
  const field = name => document.getElementById('base-' + name);
  const files = field('files');
  panel.hidden = false;
  function link() {
    field('download').hidden = !files.value;
    field('download').href = '/api/baseline/' + encodeURIComponent(files.value);
  }
  files.onchange = link;
  let revision = 0;
  async function refresh() {
    const ticket = ++revision;
    try {
      const response = await fetch('/api/baseline', {cache:'no-store'});
      if (!response.ok) throw new Error('Cannot read baseline status.');
      const state = await response.json();
      if (ticket !== revision) return;
      field('status').textContent = state.message + (state.active ? ' · ' + state.active : '');
      field('start').disabled = Boolean(state.active);
      field('stop').disabled = field('pair').disabled = !state.active;
      if (JSON.stringify([...files.options].map(o => o.value)) !== JSON.stringify(state.files)) {
        const old = files.value;
        files.replaceChildren(...state.files.map(name => new Option(name, name)));
        if (state.active) files.value = state.active;
        else if (state.files.includes(old)) files.value = old;
        link();
      }
    } catch (error) { field('status').textContent = error.message; }
  }
  for (const action of ['start','stop','pair']) {
    field(action).onclick = async () => {
      field(action).disabled = true;
      field('feedback').textContent = '';
      try {
        const data = {action, label:field('label').value.trim(), node:field('node').value,
                      value:field('value').valueAsNumber, rh:field('rh').valueAsNumber};
        const res = await fetch('/api/baseline', {method:'POST', body:JSON.stringify(data),
          headers:{'Content-Type':'application/json','X-GaKuna-Baseline':'1'}});
        const result = await res.json();
        if (!res.ok) throw new Error(result.error || 'Request failed.');
        if (action === 'pair') {
          field('feedback').textContent = 'Saved. DHT22 minus reference = ' + result.error_c + ' °C' +
            (result.humidity_error_pp == null ? '' : ' · RH difference ' + result.humidity_error_pp + ' percentage points');
          field('value').value = '';
          field('rh').value = '';
        }
      } catch (error) { field('feedback').textContent = error.message; }
      finally { await refresh(); }
    };
  }
  panel.ontoggle = () => { if (panel.open) refresh(); };
  setInterval(() => { if (panel.open) refresh(); }, 5000);
})();
