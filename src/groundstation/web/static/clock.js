(() => {
  const display = document.getElementById('station-time');
  const status = document.getElementById('clock-status');
  const panel = document.getElementById('clock-panel');
  const error = document.getElementById('clock-client-error');
  const form = document.getElementById('clock-sync');
  let anchor = null;
  let syncing = false;

  async function update() {
    if (syncing) return;
    try {
      const response = await fetch('/api/time', {cache: 'no-store'});
      if (!response.ok) throw new Error('Station time unavailable');
      const clock = await response.json();
      anchor = {value: clock.unix_ms, at: performance.now()};
      status.textContent = `${clock.source || 'Unverified'} · ${clock.reason}`;
      panel.className = clock.trusted ? 'notice' : 'error';
      error.textContent = '';
    } catch (exc) {
      anchor = null;
      panel.className = 'error';
      error.textContent = 'Cannot refresh station clock. Displayed time may be stale.';
    }
  }

  setInterval(() => {
    if (anchor && performance.now() - anchor.at < 10000) {
      const value = new Date(anchor.value + performance.now() - anchor.at);
      if (Number.isFinite(value.getTime())) display.textContent = value.toISOString();
    }
  }, 250);
  setInterval(update, 5000);
  update();

  form?.addEventListener('submit', async event => {
    event.preventDefault();
    if (syncing) return;
    if (!confirm('Set the Raspberry Pi system clock from this computer? Check your computer time first. Queued passes will be cleared.')) return;
    syncing = true;
    form.querySelector('button').disabled = true;
    // Avoid the dashboard's automatic reload interrupting the synchronization request.
    document.querySelector('meta[http-equiv="refresh"]')?.remove();
    try {
      const started = performance.now();
      const response = await fetch('/api/time/challenge', {cache: 'no-store'});
      if (!response.ok) throw new Error('Cannot prepare time synchronization');
      const payload = await response.json();
      if (performance.now() - started > 2000) throw new Error('Connection too slow for clock synchronization; try again');
      const body = new URLSearchParams(new FormData(form));
      body.set('challenge', payload.challenge);
      body.set('unix_ms', String(Date.now()));
      const result = await fetch(form.action, {method: 'POST', body});
      if (!result.ok) throw new Error('Time synchronization failed; reload the page and check permissions');
      window.location.assign(result.url);
    } catch (exc) {
      error.textContent = exc.message;
      syncing = false;
      form.querySelector('button').disabled = false;
    }
  });
})();
