/* Display-only simulated routing; this module never sends device commands. */
const GakunaSimulation = (() => {
  function create(graph, onChange, graphSign) {
    const enabled = document.getElementById('simulation-enabled');
    const inputs = document.getElementById('simulation-inputs');
    const status = document.getElementById('simulation-status');
    const cameraMode = document.getElementById('simulation-cameras-enabled');
    const cameraSummary = document.getElementById('camera-simulation-summary');
    const nameInput = document.getElementById('recording-name');
    const startButton = document.getElementById('recording-start');
    const stopButton = document.getElementById('recording-stop');
    const recordings = document.getElementById('recording-list');
    const refreshButton = document.getElementById('recording-refresh');
    const replayButton = document.getElementById('recording-replay');
    const exitButton = document.getElementById('recording-exit');
    const exportLink = document.getElementById('recording-export');
    const recordingStatus = document.getElementById('recording-status');
    const replaySnapshot = document.getElementById('replay-snapshot');
    const replaySnapshotContent = document.getElementById('replay-snapshot-content');
    let result = null;
    let latest = null;
    const compare = document.getElementById('ppo-run');
    const download = document.getElementById('ppo-export');
    const panel = document.getElementById('ppo-results');
    let report = null;
    const algorithm = document.getElementById('sim-algorithm');
    const summary = document.getElementById('v5-summary');
    const pin = document.getElementById('v61-pin');
    const clearBaseline = document.getElementById('v61-clear');
    let baseline = null;
    const decisions = JSON.parse(document.getElementById('decision-cases').textContent);
    const decisionButtons = document.querySelectorAll('[data-decision]');
    const detail = document.getElementById('decision-detail');
    let phase = 1;
    const decisionCase = () => decisions.find(c => c.id === preset.value);
    pin.onclick = () => {
      if (!latest || !report?.v61) return;
      baseline = latest.snapshot;
      showComparison();
    };
    clearBaseline.onclick = () => {
      baseline = null;
      schedule();
    };
    function showComparison() {
      const final = algorithm.value === 'v61';
      const plan = final ? report?.v61 : report?.v5;
      const label = final ? 'PPO V6.1' : 'PPO V5';
      document.getElementById('v61-tools').hidden = !final || !enabled.checked || !!replay || !!decisionCase();
      pin.disabled = !final || !plan || !!baseline;
      clearBaseline.disabled = !baseline;
      document.getElementById('v61-status').textContent = final && report && !plan ?
        'V6.1 unavailable. Check the checkpoint and server log.' : baseline ?
        'Starting conditions pinned. Edit a temperature or passage to compare. Heat trends use samples up to 10 s apart.' :
        'Single observation. Pin a starting point to test a change.';
      summary.hidden = !plan || !['v61','v5','v5ref','graph'].includes(algorithm.value);
      summary.replaceChildren();
      if (summary.hidden) return;
      const note = document.createElement('p');
      note.textContent = label + ' · seed ' + plan.seed + ' · ' +
        (plan.exact ? 'All actions match the sign reference.' :
          plan.accepted ? 'Exit and STOP outcomes match. Directions differ.' :
            'Rejected by the sign reference. Original proposal shown.') +
        (plan.ambient_nodes.length ? ' Provisional DHT22 fallback at nodes ' +
          plan.ambient_nodes.map(id => id.slice(-2)).join(', ') + '. Surface heat unknown.' : '');
      if (final) note.textContent += ' Simulated estimates only. Times use the 14 s Node 11 reference. DOWN represents the middle stairs and has no dedicated arrow.';
      const table = document.createElement('table');
      table.setAttribute('aria-label','Simulated directions by starting node');
      function row(label, values, header=false) {
        const tr = table.insertRow();
        [label, ...values].forEach((value,i) => {
          const cell = document.createElement(header || !i ? 'th' : 'td');
          cell.textContent = value;
          if (i && label.startsWith('PPO ') && value !== plan.reference[i-1]) cell.className = 'different';
          tr.append(cell);
        });
      }
      row('Node',plan.nodes.map(id => id.slice(-2)),true);
      if (final && plan.previous) row('Before change',plan.previous);
      row(label,plan.proposal);
      if (final) {
        row('Outcome',plan.states);
        for (const [name,key] of [['Travel (s)','travel_s'],['Exposure (score-s)','exposure_score_s']])
          row(name,plan.nodes.map(id => plan.proposal_travel[id][key]?.toFixed(2) ?? '—'));
      }
      row('Sign reference',plan.reference);
      row('Graph preview',plan.nodes.map(id => graphSign(id,result.routes[id]) || 'Withheld'));
      summary.append(note,table);
    }
    let comparisonState = '';
    function selectedResult() {
      const mode = algorithm.value;
      if (!result || replay || mode === 'graph') return result;
      if (!report) return null;
      const routes = {};
      const v5 = mode === 'v5' || mode === 'v5ref' || mode === 'v61';
      const joint = v5 || mode === 'raw' || mode === 'checked';
      const plan = mode === 'v61' ? report.v61 : v5 ? report.v5 : report.coordinated;
      const fallback = mode === 'checked' && !plan?.accepted;
      const reference = fallback || mode === 'v5ref';
      for (const [id, pair] of Object.entries(report.rows)) {
        if (joint && !plan || !joint && !pair[mode]) return null;
        const index = plan?.nodes.indexOf(id);
        const points = joint ? (reference ? plan.reference_paths : plan.proposal_paths)[id] : pair[mode].points;
        const outcome = joint ? (reference ? plan.reference_states : plan.states)[index] : pair[mode].outcome;
        const uncertain = points.slice(1).filter((b, i) => {
          const key = [points[i], b].sort().join('|');
          return mode === 'v61' ? plan.edges[key].uncertain || plan.edges[key].provisional : result.edges[key].uncertain;
        }).length;
        const status = outcome === 'exit' && !uncertain ? 'prototype' :
          outcome === 'stop' ? 'no_route' : 'provisional';
        routes[id] = {points, outcome, status, uncertain_edges:uncertain,
          action: joint ? (reference ? plan.reference : plan.proposal)[index] : null};
      }
      return {...result, routes, fallback, ambient:v5 && plan.ambient_nodes.length > 0,
        decisionPhase:decisionCase() ? (phase ? 'After +5 s' : 'Before') : '',
        rejected:joint && !reference && !plan.accepted};
    }
    algorithm.onchange = () => {
      showComparison();
      if (latest && !report && !compare.disabled && algorithm.value !== 'graph') compare.click();
      onChange();
    };

    function resetComparison() {
      compare.disabled = download.disabled = true;
      report = null;
      showComparison();
      comparisonState = '';
      panel.replaceChildren();
    }

    download.onclick = () => {
      if (!report) return;
      const link = document.createElement('a');
      link.href = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], {type:'application/json'}));
      link.download = 'gakuna-comparison-' + report.snapshot.timestamp + '.json';
      link.click();
      setTimeout(() => URL.revokeObjectURL(link.href), 1000);
    };

    compare.onclick = async () => {
      const frame = latest;
      if (!frame) return;
      resetComparison();
      comparisonState = 'Computing PPO...';
      onChange();
      panel.textContent = 'Running PPO…';
      try {
        const response = await fetch('/api/prototype/ppo-comparison', {
          method:'POST', headers:{'Content-Type':'application/json'}, body:JSON.stringify(
            baseline && baseline !== frame.snapshot ? {...frame.snapshot,v61_previous:baseline} : frame.snapshot)
        });
        const data = await response.json();
        if (latest !== frame) return;
        if (!response.ok) throw new Error(data.error);
        const profile = data.travel_profile;
        panel.textContent = (profile.basis === 'illustrative' ? 'Illustrative distances and speeds. ' : 'Field inputs. ') +
          'Single traveler, hall ' + profile.hall_mps + ' m/s, stairs ' + profile.stairs_mps +
          ' m/s. Conditional times assume unknown links are open. Exposure requires full heat coverage. ' +
          'Rollout measures computation only.';
        const plan = data.coordinated;
        const ambientPlan = data.ambient_comparison;
        if (ambientPlan) {
          const note = document.createElement('p');
          note.textContent = 'DHT22 fallback experiment · ' + ambientPlan.candidate_starts +
            ' of 5 starts have provisional paths. Surface heat remains unknown at ' +
            ambientPlan.ambient_nodes.join(', ').replaceAll('node_', '') +
            '. Excluded from sign control and the verified plan.';
          panel.append(note);
        }
        if (plan) {
          const heading = document.createElement('h4');
          heading.textContent = 'V3 pilot B · five signs together';
          panel.append(heading);
          const note = document.createElement('p');
          note.textContent = 'Experimental policy repeated one plan across 40 test cases. ' +
            (plan.accepted ? 'Proposal matches reference coverage.' :
            'Proposal rejected. Reference shown as fallback.') +
            ' STOP means guidance withheld. DOWN is a simulated action only. No hardware commands.';
          panel.append(note);
          plan.nodes.forEach((node, i) => {
            const line = document.createElement('p');
            line.textContent = 'Node ' + node.slice(-2) + ' · V3 ' + plan.proposal[i] +
              ' (' + plan.states[i] + ') · reference ' + plan.reference[i] +
              ' · selected ' + plan.selected[i];
            panel.append(line);
          });
        }
        for (const [start, pair] of Object.entries(data.rows)) {
          const heading = document.createElement('h4');
          heading.textContent = 'Node ' + start.slice(-2);
          heading.className = 'individual-start';
          panel.append(heading);
          for (const [label, r] of [['PPO V1', pair.ppo], ['PPO V2', pair.v2], ['Graph', pair.graph]]) {
            const line = document.createElement('p');
            if (!r) {
              line.textContent = label + ' checkpoint unavailable';
              panel.append(line);
              continue;
            }
            const travel = r.travel_s == null ? 'no completed route' :
              r.travel_status + ' travel ' + r.travel_s.toFixed(2) + ' s | exposure ' +
              (r.exposure_score_s == null ? 'unavailable' : r.exposure_score_s.toFixed(2) + ' score-s') +
              ' | heat coverage ' + (100 * r.heat_time_fraction).toFixed(1) + '%';
            line.textContent = label + ' | ' + r.outcome + ' | ' + travel +
              ' | length ' + r.length.toFixed(2) + ' model units | ' + r.uncertain + ' uncertain links' +
              (r.rollout_ms == null ? '' : ' | rollout ' + r.rollout_ms.toFixed(1) + ' ms');
            line.append(document.createElement('br'), r.points.join(' → ').replaceAll('_', ' '));
            panel.append(line);
          }
        }
        report = {snapshot:frame.snapshot, ...data};
        if (decisionCase()) report.decision = {id:preset.value, phase:phase ? 'after' : 'before'};
        showComparison();
        comparisonState = 'Checkpoint unavailable';
        download.disabled = false;
      } catch (error) {
        if (latest === frame) comparisonState = panel.textContent = error.message;
      } finally {
        if (latest === frame) { compare.disabled = false; onChange(); }
      }
    };
    let message = 'Simulation disabled.';
    let revision = 0;
    let timer = null;
    let work = null;
    let recording = null;
    let replay = null;
    let replayTimer = null;
    let busy = false;
    let hardwareLock = false;

    async function requestJson(url, options) {
      const response = await fetch(url, options);
      const data = await response.json();
      if (!response.ok) throw new Error(data.error || `Server error (${response.status}).`);
      return data;
    }

    function postJson(url, data) {
      return requestJson(url, {
        method: 'POST', headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(data)
      });
    }

    function controls() {
      const locked = busy || !!recording || !!replay;
      startButton.disabled = locked || !enabled.checked || !latest;
      stopButton.disabled = busy || !recording;
      replayButton.disabled = hardwareLock || locked || !recordings.value;
      refreshButton.disabled = locked;
      recordings.disabled = locked;
      nameInput.disabled = locked;
      exitButton.disabled = busy || !replay;
      enabled.disabled = locked || (hardwareLock && !enabled.checked);
      inputs.hidden = !!replay;
      inputs.disabled = busy || !!replay || !enabled.checked;
      exportLink.hidden = !recordings.value;
      if (recordings.value) exportLink.href = `/api/prototype/recordings/${recordings.value}?download=1`;
      replaySnapshot.hidden = !replay;
      algorithm.disabled = !!replay || !enabled.checked;
      preset.disabled = inputs.disabled;
      custom.disabled = inputs.disabled || hardwareLock;
      custom.hidden = !!replay;
      decisionButtons.forEach(btn => {
        btn.disabled = inputs.disabled;
        btn.setAttribute('aria-pressed',String(btn.dataset.decision === preset.value));
      });
      if (detail) detail.hidden = !decisionCase() || inputs.disabled;
      inventory.disabled = inputs.disabled;
      syncCustom();
      syncDemoTable();
    }

    function update(messageText) {
      message = messageText;
      status.textContent = message;
      if (!enabled.checked || (replay ? !result?.camera_simulation : !cameraMode.checked)) {
        cameraSummary.textContent = 'Synthetic camera observations inactive.';
      } else if (!result) {
        cameraSummary.textContent = 'Waiting for synthetic camera results.';
      } else {
        const segments = Object.entries(result.camera_simulation.segments);
        cameraSummary.textContent = segments.length
          ? 'Synthetic segment states: ' + segments.map(([id, state]) =>
            `${id.replace(/_/g, ' ').replace('|', ' ↔ ')}: ${state.toUpperCase()}`).join(' · ')
          : 'No simulated camera coverage.';
        if (result.camera_simulation.segments['floor1_exit|floor1_hall_mid'] !== 'clear') {
          cameraSummary.textContent += ' PPO V5 and V6.1 need a clear path through the exit. Try the Node 21 camera route preset.';
        }
      }
      onChange();
      controls();
    }

    const mapReport = document.getElementById('map-report');
    const reports = {};
    const demos = JSON.parse(document.getElementById('unity-demos').textContent);
    const preset = document.getElementById('sim-quick');
    const note = document.getElementById('preset-note');
    const custom = document.getElementById('sim-custom');
    const help = document.getElementById('sim-help');
    const heatTarget = document.getElementById('sim-heat-target');
    const linkControls = custom.querySelectorAll('[data-quick-link]');
    const inventory = document.getElementById('sim-inventory');
    inventory.onclick = () => {
      baseline = null;
      inputs.querySelectorAll('[data-air-only]').forEach(box => {
        box.checked = box.defaultChecked;
      });
      preset.value = '';
      schedule();
    };
    const left = 'floor1_left_stairs|floor2_left_stairs';
    const cameraRoute = ['floor2_left_stairs|node_21', left, 'floor1_left_stairs|node_11',
      'floor1_hall_mid|node_11', 'floor1_exit|floor1_hall_mid'];
    const middle = 'floor1_mid_stairs|floor2_mid_stairs';
    const right = 'floor1_right_stairs|floor2_right_stairs';
    // Each case resets every input. Temperature pairs are air and surface in Celsius.
    const validationCases = [
      {name:'All passages open', start:21},
      {name:'Hot left side', start:21, temps:{11:[45,80],21:[45,80]}},
      {name:'Left stairs blocked', start:21, links:{[left]:'blocked'}},
      {name:'Left stairs unknown', start:21, links:{[left]:'unknown'}},
      {name:'Missing surface reading', start:22, temps:{22:[25,null]}},
      {name:'Exit blocked', start:21, links:{'floor1_exit|floor1_hall_mid':'blocked'}},
      {name:'Only left stairs open', start:23, links:{[middle]:'blocked',[right]:'blocked'}},
      {name:'Right approach unknown', start:23, links:{'floor2_right_stairs|node_23':'unknown'}},
      {name:'Heat and missing data', start:23, temps:{12:[40,64],23:[34,null]}},
      {name:'Middle stairs blocked', start:22, links:{[middle]:'blocked'}},
      {name:'Heat and limited access', start:23, temps:{11:[35,60],21:[39,65]}, links:{[middle]:'unknown',[right]:'blocked'}},
      {name:'Clear report', start:21, camera:'CLEAR'},
      {name:'Blockage report', start:21, camera:'BLOCKAGE'},
      {name:'Fire report', start:21, camera:'FIRE'},
      {name:'Conflicting reports', start:21, camera:'CLEAR,BLOCKAGE'},
      {name:'Expired blockage', start:21, camera:'stale'}
    ];
    function addScenarios(select) {
      select.append(new Option('Node 21 camera route · PPO V6.1', 'camera-route'));
      if (decisions.length) {
        const group = document.createElement('optgroup');
        group.label = 'Decision presets · PPO V6.1';
        decisions.forEach(c => group.append(new Option(c.id+' · '+c.name, c.id)));
        select.append(group);
      }
      const group = document.createElement('optgroup');
      group.label = 'Validation (resets to graph)';
      validationCases.forEach(({name}, i) => {
        const number = String(i+1).padStart(2,'0');
        group.append(new Option('Case '+number+' - '+name, 'case-'+number));
      });
      select.append(group);
    }
    addScenarios(preset);

    function loadValidation(test) {
      const start = document.getElementById('sim-start');
      if (!test.custom) {
        algorithm.value = test.coverage ? 'v61' : 'graph';
        start.value = 'node_'+test.start;
        start.dispatchEvent(new Event('change'));
      }
      const timestamp = Date.now()/1000;
      const nodes = {}, segments = {};
      inputs.querySelectorAll('[data-sim-node]').forEach(field => {
        const id = field.dataset.simNode;
        const [air,thermal] = test.temps?.[id.slice(-2)] ?? [25,30];
        nodes[id] = {air:{value:air,timestamp}, thermal:{value:thermal,timestamp}};
      });
      inputs.querySelectorAll('[data-sim-segment]').forEach(field => {
        const key = field.dataset.simSegment;
        segments[key] = test.links?.[key] ?? 'clear';
      });
      inputs.querySelectorAll('[data-sim-camera]').forEach((row,i) => {
        const segment = test.coverage?.[i] ?? (i===0 && test.camera ? left : '');
        row.querySelector('[data-sim-camera-segment]').value = segment;
        row.querySelector('[data-sim-camera-observation]').value = segment ? test.camera : 'unknown';
      });
      loadDemo({snapshot:{timestamp,nodes,segments}}, Boolean(test.camera));
    }
    // Keep the full editor as the single source of truth for the route request.
    const shortLinks = {left, middle, right, exit:'floor1_exit|floor1_hall_mid'};
    const segments = [...inputs.querySelectorAll('[data-sim-segment]')];
    const readings = [...inputs.querySelectorAll('[data-sim-node]')];
    const segmentFor = select => segments.find(s => s.dataset.simSegment === shortLinks[select.dataset.quickLink]);
    for (const select of linkControls) {
      const field = segmentFor(select);
      for (const option of field.options) {
        select.add(new Option(option.value === 'clear' ? 'Clear' :
          option.value === 'elevated' ? 'Heat closure' : option.text, option.value));
      }
      select.onchange = () => {
        if (cameraMode.checked || custom.disabled) return;
        field.value = select.value;
        field.dispatchEvent(new Event('input', {bubbles:true}));
      };
    }

    // The compact controls edit the same fields used by presets and recordings.
    const demoTable = document.querySelector('#demo-table tbody');
    const cameraToggle = document.getElementById('demo-cameras');
    const resetAll = document.getElementById('demo-reset');
    const run = document.getElementById('demo-run');
    const demoRows = ['11','12','21','22','23'].map((number,index) => {
      const id = 'node_'+number;
      const row = demoTable.insertRow();
      row.insertCell().textContent = number+' / Cam '+(index+1);
      const camera = inputs.querySelector('[data-sim-camera="'+(index+1)+'"]');
      const sources = ['air','thermal'].map(key =>
        readings.find(f => f.dataset.simNode===id && f.dataset.simSource===key));
      sources.push(...camera.querySelectorAll('select'));
      const fields = sources.map((source,i) => {
        const field = source.cloneNode(true);
        for (const key of Object.keys(field.dataset)) delete field.dataset[key];
        field.setAttribute('aria-label', 'Node '+number+' '+['air','thermal','coverage','detection'][i]);
        if (i===2) {
          for (const option of field.options) {
            option.text = ({[left]:'Left stairs',[middle]:'Middle stairs',[right]:'Right stairs',
              [shortLinks.exit]:'Exit passage'})[option.value] || option.text.replaceAll('floor1 ','F1 ').replaceAll('floor2 ','F2 ');
          }
        }
        if (i===3) for (const o of field.options) o.text=o.text.replace(/ test images?$/, '');
        field.oninput = () => {
          if (i===1) inputs.querySelector('[data-air-only="'+id+'"]').checked = false;
          source.value = field.value;
          source.dispatchEvent(new Event('input',{bubbles:true}));
        };
        row.insertCell().append(field);
        return field;
      });
      const preview = row.insertCell();
      row.insertCell().dataset.board = id;
      return {id,fields,sources,preview};
    });
    cameraToggle.onchange = () => {
      cameraMode.checked = cameraToggle.checked;
      cameraMode.dispatchEvent(new Event('input',{bubbles:true}));
    };
    resetAll.onclick = () => { algorithm.value='graph'; clearCase(); };
    run.onclick = () => schedule();

    function syncDemoTable() {
      cameraToggle.checked = cameraMode.checked;
      cameraToggle.disabled = run.disabled = resetAll.disabled = inputs.disabled || hardwareLock;
      const data = selectedResult();
      for (const {id,fields,sources,preview} of demoRows) {
        fields.forEach((field,i) => {
          if (field.value !== sources[i].value) field.value = sources[i].value;
          field.placeholder = 'Missing';
          field.disabled = run.disabled || (i>=2 && !cameraMode.checked) || (i===3 && !sources[2].value);
        });
        const route = data?.routes[id];
        const sign = route && graphSign(id,route);
        preview.textContent = !route ? '-' : sign==='CROSS' ? 'DOWN' : sign || 'Unlit';
      }
      document.getElementById('demo-hint').textContent = cameraMode.checked ?
        'Choose coverage, then detection. Cameras replace manual passage inputs. Uncovered passages are unknown.' :
        'Manual passage inputs active. Enable simulated cameras for detection tests. Leave a temperature blank for missing data.';
    }

    function demoFrame() {
      if (!enabled.checked || replay || recording || busy || algorithm.value!=='graph' ||
          !latest || latest.revision!==revision || !result) return null;
      const preview = Object.fromEntries(Object.entries(result.routes).map(([id,route]) =>
        [id,graphSign(id,route) || 'OFF']));
      return {snapshot:latest.snapshot,preview};
    }

    function syncCustom() {
      for (const select of linkControls) {
        select.disabled = cameraMode.checked;
        if (cameraMode.checked) select.selectedIndex = -1;
        else select.value = segmentFor(select).value;
      }
      if (!enabled.checked || replay) { help.textContent = ''; return; }
      const unknown = segments.filter(s => s.value === 'unknown').length;
      const blocked = segments.filter(s => ['blocked','elevated'].includes(s.value)).length;
      const missing = readings.filter(s => !s.value || Number(s.dataset.age) > 5);
      const notes = [];
      if (cameraMode.checked) notes.push('Camera reports replace manual passages. Uncovered links stay unknown.');
      else notes.push((segments.length - unknown - blocked) + ' clear, ' + blocked + ' closed, ' + unknown + ' unknown.');
      if (missing.length) notes.push('Missing or aged readings at ' +
        [...new Set(missing.map(s => s.dataset.simNode.slice(-2)))].join(', ') + '.');
      if (missing.length || unknown || cameraMode.checked) {
        notes.push('New clear case restores all simulated readings and clears every passage.');
      } else {
        notes.push('Simulated air / surface temperatures. Add heat sets 45 / 80 °C. Reset heat sets 25 / 30 °C.');
      }
      const hot = readings.filter(s => s.dataset.simSource === 'air' && Number(s.value) > 25);
      if (hot.length) notes.push('Air above 25 °C at ' + hot.map(s => s.dataset.simNode.slice(-2) + ' (' + s.value + ' °C)').join(', ') + '.');
      help.textContent = notes.join(' ');
    }

    function clearCase() {
      heatTarget.selectedIndex = 0;
      preset.value = '';
      // Match the clear validation inputs. Preserve the selected algorithm and start.
      loadValidation({custom:true});
    }
    document.getElementById('sim-clear-case').onclick = clearCase;
    document.getElementById('sim-edit').onclick = () => {
      document.getElementById('sim-advanced').open = true;
      inputs.scrollIntoView({block:'start'});
    };
    function setHeat(heated) {
      const nodes = heatTarget.value.split(',').map(n => 'node_' + n);
      for (const field of readings) {
        if (!nodes.includes(field.dataset.simNode) || field.disabled) continue;
        field.value = field.dataset.simSource === 'air' ? (heated ? 45 : 25) : (heated ? 80 : 30);
        field.dataset.age = 0;
      }
      detachPreset();
      schedule();
    }
    document.getElementById('sim-heat').onclick = () => setHeat(true);
    document.getElementById('sim-cool').onclick = () => setHeat(false);
    function detachPreset() {
      // Paired presets use historic timestamps. Only carry a manually pinned baseline into custom edits.
      if (decisionCase()) baseline = null;
      preset.value = '';
    }
    function loadDecision(c, step) {
      if (!c || inputs.disabled || replay || hardwareLock) return;
      phase = step;
      preset.value = c.id;
      algorithm.value = 'v61';
      const start = document.getElementById('sim-start');
      start.value = 'node_22';
      start.dispatchEvent(new Event('change'));
      document.getElementById('decision-note').textContent = step ? c.note :
        'All links open. Air 29 °C at all nodes. Node 23 surface 30 °C.';
      document.getElementById('decision-before').disabled = !step;
      document.getElementById('decision-after').disabled = !!step;
      loadDemo({snapshot:c.frames[step]}, false, step ? c.frames[0] : null);
    }
    decisionButtons.forEach(btn => btn.onclick = () =>
      loadDecision(decisions.find(c => c.id === btn.dataset.decision),1));
    if (detail) {
      document.getElementById('decision-before').onclick = () => loadDecision(decisionCase(),0);
      document.getElementById('decision-after').onclick = () => loadDecision(decisionCase(),1);
    }
    function loadDemo(demo, useCameras = false, prior = null) {
      baseline = prior;
      const state = demo?.snapshot;
      cameraMode.checked = useCameras;
      mapReport.checked = false;
      for (const edge of Object.keys(reports)) delete reports[edge];
      inputs.querySelectorAll('[data-air-only]').forEach(box => {
        box.checked = state ? !state.nodes[box.dataset.airOnly].thermal : box.defaultChecked;
      });
      inputs.querySelectorAll('[data-sim-node]').forEach(field => {
        const reading = state?.nodes[field.dataset.simNode][field.dataset.simSource];
        field.value = state ? (reading?.value ?? '') : field.defaultValue;
        field.dataset.age = reading ? state.timestamp - reading.timestamp : 0;
      });
      inputs.querySelectorAll('[data-sim-segment]').forEach(field => {
        field.value = state ? state.segments[field.dataset.simSegment] : 'unknown';
      });
      schedule();
    }
    preset.addEventListener('change', () => {
      if (decisionCase()) loadDecision(decisionCase(),1);
      else if (preset.value === 'camera-route') loadValidation({start:21, camera:'CLEAR', coverage:cameraRoute});
      else if (preset.value.startsWith('case-')) loadValidation(validationCases[Number(preset.value.slice(5))-1]);
      else if (preset.value !== '') loadDemo(demos[preset.value]);
      else clearCase();
    });
    document.getElementById('reset-profile').addEventListener('click', () => {
      preset.value = '';
      loadDemo(null);
    });
    function snapshot() {
      const timestamp = decisionCase()?.frames[phase].timestamp ?? Date.now() / 1000;
      const nodes = {};
      const segments = {};
      inputs.querySelectorAll('[data-sim-node]').forEach(input => {
        if (!input.validity.valid) {
          throw new Error('Enter temperatures within the displayed input ranges.');
        }
        const id = input.dataset.simNode;
        if (!nodes[id]) nodes[id] = {};
        if (input.dataset.simSource === 'thermal' && inputs.querySelector('[data-air-only="' + id + '"]').checked) return;
        if (input.value !== '') {
          nodes[id][input.dataset.simSource] = { value: Number(input.value), timestamp: timestamp - Number(input.dataset.age || 0) };
        }
      });
      if (!cameraMode.checked) {
        inputs.querySelectorAll('[data-sim-segment]').forEach(input => {
          segments[input.dataset.simSegment] = input.value === 'elevated' ? 'blocked' : input.value;
        });
        return { timestamp, source: 'simulated', nodes, segments,
          ...(Object.keys(reports).length ? {reports: {...reports}} : {}) };
      }
      const camera_observations = Array.from(inputs.querySelectorAll('[data-sim-camera]'), row => {
        const segment = row.querySelector('[data-sim-camera-segment]').value;
        const observation = row.querySelector('[data-sim-camera-observation]').value;
        const markerClasses = observation === 'unknown' ? [] :
          observation === 'stale' ? ['BLOCKAGE'] : observation.split(',');
        return {
          id: `synthetic-${row.dataset.simCamera}`,
          timestamp: observation === 'stale' ? timestamp - 6 : timestamp,
          regions: segment ? [{ segment, polygon: [[0, 0], [1, 0], [1, 1], [0, 1]] }] : [],
          detections: markerClasses.map((markerClass, index) => {
            const x = 0.1 + index * 0.45;
            return { class: markerClass, polygon: [[x, 0.2], [x + 0.35, 0.2],
              [x + 0.35, 0.8], [x, 0.8]] };
          })
        };
      });
      return { timestamp, source: 'simulated', nodes, segments, camera_observations };
    }

    async function calculate(currentRevision) {
      try {
        const captured = snapshot();
        const capturedAt = performance.now();
        const response = await fetch('/api/prototype/simulated-routes', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify(captured)
        });
        const data = await response.json();
        if (!response.ok) throw new Error(data.error || `Server error (${response.status}).`);
        if (data.graph_version !== graph.version || data.source !== 'simulated' ||
            !data.routes || !data.edges || !data.heatmap) {
          throw new Error('Unexpected routing response or graph version.');
        }
        if (currentRevision !== revision || !enabled.checked) return;
        if (cameraMode.checked && (!data.camera_simulation ||
            !Array.isArray(data.camera_simulation.markers) ||
            !Array.isArray(data.camera_simulation.unmapped))) {
          throw new Error('Unexpected synthetic camera response.');
        }
        result = data;
        latest = { snapshot: captured, revision: currentRevision };
        compare.disabled = false;
        if (algorithm.value !== 'graph') compare.click();
        if (recording && currentRevision !== recording.lastRevision) {
          recordFrame(recording, captured, capturedAt, currentRevision);
        }
        const mode = cameraMode.checked ? 'Synthetic camera observations' : 'Manual segment assumptions';
        const unmapped = cameraMode.checked ? ` ${data.camera_simulation.unmapped.length} unmapped image(s).` : '';
        const ambient = Object.entries(data.nodes || {}).filter(([, v]) => v.source === 'air_only')
          .map(([id]) => id.slice(-2));
        const partial = ambient.length ? ' DHT22 only at ' + ambient.join(', ') + '. Surface heat unknown.' : '';
        update(`${mode}: simulated routes calculated (${data.algorithm_version}).${unmapped}${partial} No device commands sent.`);
      } catch (error) {
        if (currentRevision !== revision || !enabled.checked) return;
        result = null;
        latest = null;
        update(`Simulation error: ${error.message}`);
        if (recording) {
          recording.error = `Simulation input or calculation failed: ${error.message}`;
          recordingStatus.textContent = `Recording incomplete: ${recording.error}`;
        }
      }
    }

    function schedule() {
      if (replay) return;
      if (!enabled.checked) baseline = null;
      else if (decisionCase()) baseline = phase ? decisionCase().frames[0] : null;
      const aged = Array.from(inputs.querySelectorAll('[data-sim-node]'))
        .filter(field => field.value && Number(field.dataset.age) > 0)
        .map(field => field.dataset.simNode + ' ' + field.dataset.simSource + ' is ' + field.dataset.age + ' s old.');
      if (demos.length) note.textContent = [
        decisionCase() ? 'Unity decision preset with installed sensor layout.' :
        preset.value === 'camera-route' ? 'Five simulated cameras cover Node 21 to the exit. Change a CLEAR observation to BLOCKAGE to test the route.' :
        preset.value.startsWith('case-') ? 'Validation case with synthetic readings.' :
          preset.value === '' ? 'Custom simulation.' : 'Unity simulation with five synthetic thermal sensors.',
        preset.value === '3' ? 'Right stairs are unknown to the router.' : '',
        ...aged
      ].filter(Boolean).join(' ');
      resetComparison();
      revision += 1;
      clearTimeout(timer);
      timer = null;
      result = null;
      latest = null;
      inputs.disabled = !enabled.checked;
      inputs.querySelectorAll('[data-air-only]').forEach(box => {
        const field = inputs.querySelector('[data-sim-node="' + box.dataset.airOnly + '"][data-sim-source="thermal"]');
        field.disabled = box.checked;
        if (box.checked) field.value = '';
      });
      inputs.querySelectorAll('[data-sim-segment]').forEach(input => { input.disabled = cameraMode.checked; });
      inputs.querySelectorAll('[data-sim-camera-segment], [data-sim-camera-observation]')
        .forEach(input => { input.disabled = !cameraMode.checked; });
      if (!enabled.checked) {
        update('Simulation disabled.');
        return;
      }
      update('Calculating simulated routes...');
      const currentRevision = revision;
      timer = setTimeout(() => {
        timer = null;
        work = calculate(currentRevision);
      }, 250);
    }

    let firstOpen = true;
    enabled.addEventListener('change', () => {
      if (firstOpen && enabled.checked && !replay) {
        firstOpen = false;
        clearCase();
      } else schedule();
    });
    inputs.addEventListener('input', event => {
      if (event.target === preset) return;
      if (event.target !== mapReport) detachPreset();
      if (event.target.dataset.simNode) event.target.dataset.age = 0;
      const edge = event.target.dataset.simSegment;
      if (edge) reports[edge] = {condition: event.target.value, timestamp: Date.now() / 1000};
      schedule();
    });

    function recordFrame(active, captured, capturedAt, currentRevision) {
      active.lastRevision = currentRevision;
      const sequence = ++active.sequence;
      const elapsed = Math.max(0, Math.round(capturedAt - active.startedAt));
      active.queue = active.queue.then(async () => {
        if (active.error) return;
        await postJson(`/api/prototype/recordings/${active.id}/frames`, {
          sequence, elapsed_ms: elapsed, snapshot: captured
        });
        recordingStatus.textContent = `Recording #${active.id}: ${sequence + 1} frames saved.`;
      }).catch(error => {
        active.error = error.message;
        recordingStatus.textContent = `Recording incomplete: ${error.message}. Stop and start a new recording.`;
      });
    }

    startButton.addEventListener('click', async () => {
      if (busy || recording || replay || !enabled.checked || !latest) return;
      busy = true;
      controls();
      const initial = latest;
      const startedAt = performance.now();
      try {
        const data = await postJson('/api/prototype/recordings', {
          name: nameInput.value, snapshot: initial.snapshot
        });
        recording = {
          id: data.id, sequence: 0, lastRevision: initial.revision,
          startedAt, queue: Promise.resolve(), error: null
        };
        recordingStatus.textContent = `Recording #${data.id}: 1 frame saved.`;
      } catch (error) {
        recordingStatus.textContent = `Could not start recording: ${error.message}`;
      } finally {
        busy = false;
        controls();
      }
    });

    stopButton.addEventListener('click', async () => {
      if (!recording || busy) return;
      busy = true;
      controls();
      const active = recording;
      try {
        if (timer !== null) {
          clearTimeout(timer);
          timer = null;
          work = calculate(revision);
        }
        if (work) await work;
        await active.queue;
        if (active.error) throw new Error(active.error);
        const duration_ms = Math.round(performance.now() - active.startedAt);
        await postJson(`/api/prototype/recordings/${active.id}/finish`, { duration_ms });
        recordingStatus.textContent = `Recording #${active.id} saved with ${active.sequence + 1} frames.`;
      } catch (error) {
        recordingStatus.textContent = `Recording #${active.id} incomplete: ${error.message}. Saved frames remain available.`;
      } finally {
        recording = null;
        busy = false;
        controls();
        refreshRecordings(false);
      }
    });

    async function refreshRecordings(announce = true) {
      try {
        const data = await requestJson('/api/prototype/recordings');
        const selected = recordings.value;
        recordings.replaceChildren(new Option('Select a recording', ''));
        data.forEach(item => recordings.add(new Option(
          `${item.name} · ${item.frame_count} frames${item.finished_at ? '' : ' · incomplete'}`, item.id
        )));
        recordings.value = Array.from(recordings.options).some(option => option.value === selected) ? selected : '';
        if (announce) recordingStatus.textContent = `${data.length} saved recording(s).`;
        controls();
      } catch (error) {
        recordingStatus.textContent = `Could not load recordings: ${error.message}`;
      }
    }

    function canonical(value) {
      if (Array.isArray(value)) return value.map(canonical);
      if (value && typeof value === 'object') {
        return Object.fromEntries(Object.keys(value).sort().map(key => [key, canonical(value[key])]));
      }
      return value;
    }

    replayButton.addEventListener('click', async () => {
      if (busy || recording || replay || !recordings.value) return;
      busy = true;
      controls();
      try {
        const data = await requestJson(`/api/prototype/recordings/${recordings.value}`);
        if (data.format !== 'gakuna-simulation-recording-v1' || !Array.isArray(data.frames) ||
            !data.frames.length || JSON.stringify(canonical(data.graph)) !== JSON.stringify(canonical(graph))) {
          throw new Error('Recording graph or format is incompatible. Export the JSON to inspect it.');
        }
        revision += 1;
        resetComparison();
        clearTimeout(timer);
        timer = null;
        latest = null;
        baseline = null;
        replay = { data, startedAt: performance.now(), wasEnabled: enabled.checked };
        showComparison();
        if (!enabled.checked) {
          enabled.checked = true;
          enabled.dispatchEvent(new Event('change'));
        }
        playFrame(0);
      } catch (error) {
        recordingStatus.textContent = `Could not replay: ${error.message}`;
      } finally {
        busy = false;
        controls();
      }
    });

    function playFrame(index) {
      if (!replay) return;
      const frame = replay.data.frames[index];
      result = frame.result;
      replaySnapshotContent.textContent = JSON.stringify(frame.snapshot, null, 2);
      const incomplete = replay.data.finished_at ? '' : ' · incomplete recording';
      recordingStatus.textContent = `REPLAY · ${replay.data.name} · frame ${index + 1}/${replay.data.frames.length} · ${(frame.elapsed_ms / 1000).toFixed(2)} s${incomplete}`;
      update('Recorded simulation result; no calculations or device commands during replay.');
      const next = replay.data.frames[index + 1];
      if (next) {
        const delay = Math.max(0, next.elapsed_ms - (performance.now() - replay.startedAt));
        replayTimer = setTimeout(() => playFrame(index + 1), delay);
      } else {
        const duration = replay.data.duration_ms ?? frame.elapsed_ms;
        replayTimer = setTimeout(() => {
          if (replay) recordingStatus.textContent += ' · finished; exit replay to resume.';
        }, Math.max(0, duration - (performance.now() - replay.startedAt)));
      }
    }

    exitButton.addEventListener('click', () => {
      if (!replay || busy) return;
      clearTimeout(replayTimer);
      const wasEnabled = replay.wasEnabled;
      replay = null;
      enabled.checked = wasEnabled;
      enabled.dispatchEvent(new Event('change'));
      recordingStatus.textContent = 'Replay exited. Original simulation inputs restored.';
      controls();
    });
    recordings.addEventListener('change', controls);
    refreshButton.addEventListener('click', () => refreshRecordings());
    controls();
    refreshRecordings(false);
    return {
      enabled: () => enabled.checked,
      setHardwareLock(value) {
        if (hardwareLock !== value) {
          hardwareLock = value;
          controls();
        }
      },
      reporting: () => enabled.checked && mapReport.checked && !cameraMode.checked && !hardwareLock && !busy && !replay,
      replaying: () => !!replay,
      locked: () => busy || !!recording || !!replay,
      demoFrame,
      result: selectedResult,
      model: () => replay ? 'Recorded graph' : algorithm.selectedOptions[0].textContent,
      messageForMap: () => comparisonState || message,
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
    let expiryTimer;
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
            !data.routes || !data.edges || !data.heatmap || !Number.isFinite(data.valid_for_seconds)) {
          throw new Error('Unexpected live routing response or graph version.');
        }
        if (currentRevision !== revision || !isActive()) return;
        const remaining = data.valid_for_seconds * 1000 - (performance.now() - started);
        result = remaining > 0 ? data : null;
        expiresAt = performance.now() + Math.max(0, remaining);
        clearTimeout(expiryTimer);
        if (result) {
          expiryTimer = setTimeout(() => {
            if (currentRevision !== revision || !isActive()) return;
            current();
            onChange();
          }, Math.ceil(remaining) + 1);
        }
        const mapped = data.live_markers;
        const coverage = Object.keys(mapped?.segments || {}).length;
        const unknown = Object.values(data.edges).filter(edge => edge.state === 'unknown').length;
        const summary = coverage
          ? `${coverage} mapped segments, ${mapped.markers.length} printed matches, ${mapped.unmapped.length} unmapped, ${unknown} segments unknown overall.`
          : 'No calibrated cameras. All segments unknown.';
        status.textContent = result
          ? `Live estimate. ${summary} Display only.`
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
      clearTimeout(expiryTimer);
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
