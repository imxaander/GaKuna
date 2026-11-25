/* Display-only simulated routing; this module never sends device commands. */
const GakunaSimulation = (() => {
  function create(graph, onChange) {
    const enabled = document.getElementById('simulation-enabled');
    const inputs = document.getElementById('simulation-inputs');
    const status = document.getElementById('simulation-status');
    let result = null;
    let message = 'Simulation disabled.';
    let revision = 0;
    let timer;

    function update(messageText) {
      message = messageText;
      status.textContent = message;
      onChange();
    }

    function snapshot() {
      const timestamp = Date.now() / 1000;
      const nodes = {};
      const segments = {};
      inputs.querySelectorAll('[data-sim-node]').forEach(input => {
        if (!input.validity.valid) {
          throw new Error('Enter temperatures within the displayed input ranges.');
        }
        const id = input.dataset.simNode;
        if (!nodes[id]) nodes[id] = {};
        if (input.value !== '') {
          nodes[id][input.dataset.simSource] = { value: Number(input.value), timestamp };
        }
      });
      inputs.querySelectorAll('[data-sim-segment]').forEach(input => {
        segments[input.dataset.simSegment] = input.value;
      });
      return { timestamp, source: 'simulated', nodes, segments };
    }

    async function calculate(currentRevision) {
      try {
        const response = await fetch('/api/prototype/simulated-routes', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(snapshot())
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || `Server error (${response.status}).`);
        if (data.graph_version !== graph.version || data.source !== 'simulated' ||
            !data.routes || !data.edges || !data.heatmap) {
          throw new Error('Unexpected routing response or graph version.');
        }
        if (currentRevision !== revision || !enabled.checked) return;
        result = data;
        update(`Simulated routes calculated (${data.algorithm_version}). No device commands sent.`);
      } catch (error) {
        if (currentRevision !== revision || !enabled.checked) return;
        result = null;
        update(`Simulation error: ${error.message}`);
      }
    }

    function schedule() {
      revision += 1;
      clearTimeout(timer);
      result = null;
      inputs.disabled = !enabled.checked;
      if (!enabled.checked) {
        update('Simulation disabled.');
        return;
      }
      update('Calculating simulated routes...');
      const currentRevision = revision;
      timer = setTimeout(() => calculate(currentRevision), 250);
    }

    enabled.addEventListener('change', schedule);
    inputs.addEventListener('input', schedule);
    return {
      enabled: () => enabled.checked,
      result: () => result,
      message: () => message
    };
  }
  return { create };
})();

const GakunaLive = (() => {
  function create(graph, isActive, onChange) {
    const status = document.getElementById('live-routing-status');
    let result = null;
    let expiresAt = 0;
    let revision = 0;
    let timer;
    let controller;

    function current() {
      if (result && performance.now() >= expiresAt) {
        result = null;
        status.textContent = 'Live estimate expired; waiting for fresh data.';
      }
      return result;
    }

    async function poll(currentRevision) {
      const started = performance.now();
      const requestController = new AbortController();
      controller = requestController;
      const timeout = setTimeout(() => requestController.abort(), 3000);
      try {
        const response = await fetch('/api/prototype/live-routes', {
          cache: 'no-store',
          signal: requestController.signal
        });
        if (!response.ok) throw new Error(`Server error (${response.status}).`);
        const data = await response.json();
        if (data.graph_version !== graph.version || data.source !== 'live' ||
            !data.routes || !data.heatmap || !Number.isFinite(data.valid_for_seconds)) {
          throw new Error('Unexpected live routing response or graph version.');
        }
        if (currentRevision !== revision || !isActive()) return;
        const remaining = data.valid_for_seconds * 1000 - (performance.now() - started);
        result = remaining > 0 ? data : null;
        expiresAt = performance.now() + Math.max(0, remaining);
        status.textContent = result
          ? 'Live estimate updated. Segment accessibility is unknown; no device commands sent.'
          : 'Live estimate expired; waiting for fresh data.';
        onChange();
      } catch (error) {
        if (currentRevision !== revision || !isActive()) return;
        result = null;
        status.textContent = `Live estimate unavailable: ${error.message}`;
        onChange();
      } finally {
        clearTimeout(timeout);
        if (currentRevision === revision && isActive()) {
          timer = setTimeout(() => poll(currentRevision), 1000);
        }
      }
    }

    function refresh() {
      revision += 1;
      clearTimeout(timer);
      if (controller) controller.abort();
      result = null;
      if (isActive()) {
        status.textContent = 'Loading live estimate...';
        poll(revision);
      } else {
        status.textContent = 'Live routing and heatmap inactive.';
      }
      onChange();
    }
    return { refresh, result: current, message: () => status.textContent };
  }
  return { create };
})();
