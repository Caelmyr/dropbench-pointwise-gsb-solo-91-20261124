'use strict';

const $ = id => document.getElementById(id);
const sides = ['left', 'right'];
const colors = {left: '#ffb67a', right: '#6ff2c8'};
const canvas = $('canvas');
const ctx = canvas.getContext('2d');
const form = $('settings');
const state = {samples: [], sample: null, photo: null, settings: null, measurement: null,
  archive: null, mode: null, first: null, pointer: null, probe: null, hide: false};
let inspectionSequence = 0;
let sampleSequence = 0;

async function request(path, method = 'GET', data) {
  const options = {method};
  if (data instanceof FormData) options.body = data;
  else if (data !== undefined) {
    options.headers = {'Content-Type': 'application/json'};
    options.body = JSON.stringify(data);
  }
  const response = await fetch('/drop' + path, options);
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || response.statusText);
  return result;
}

function action(handler) {
  return async event => {
    $('notice').hidden = true;
    try { await handler(event); }
    catch (error) {
      $('notice').textContent = error.message;
      $('notice').hidden = false;
    }
  };
}

function base() { return '/samples/' + state.sample.id; }

function options(target, rows, selected, label) {
  target.replaceChildren(...rows.map(row => new Option(label(row), row.id)));
  target.value = selected;
}

function loadPhoto(path) {
  const photo = new Image();
  return new Promise((resolve, reject) => {
    photo.onload = () => resolve(photo);
    photo.onerror = () => reject(new Error('Could not display the source photo.'));
    photo.src = path;
  });
}

async function openSample(id) {
  const current = ++sampleSequence;
  ++inspectionSequence;
  const record = await request('/samples/' + id);
  const photo = await loadPhoto('/drop/samples/' + id + '/source.png');
  if (current !== sampleSequence) return;
  Object.assign(state, {
    sample: record, photo, settings: structuredClone(record.settings), archive: null,
    measurement: null, mode: null, first: null, pointer: null, probe: null,
  });
  canvas.width = photo.naturalWidth;
  canvas.height = photo.naturalHeight;
  localStorage.setItem('dropbench-sample', id);
  $('empty').hidden = true;
  $('desk').hidden = false;
  render();
  await refresh();
}

async function reload(id) {
  state.samples = await request('/samples');
  if (!state.samples.length) return;
  const stored = localStorage.getItem('dropbench-sample');
  const selected = id || (state.samples.some(row => row.id === stored) ? stored : state.samples[0].id);
  await openSample(selected);
}

function inputs() {
  state.settings.threshold = form.elements.threshold.valueAsNumber;
  state.settings.span_mm = form.elements.span_mm.valueAsNumber;
}

async function refresh() {
  const current = ++inspectionSequence;
  const result = await request(base() + '/inspect', 'POST', {settings: state.settings});
  if (current !== inspectionSequence || state.archive) return;
  state.measurement = result;
  render();
}

function line(points, color, width = 2, dash = []) {
  if (!points.length) return;
  ctx.beginPath();
  ctx.moveTo(...points[0]);
  for (const point of points.slice(1)) ctx.lineTo(...point);
  ctx.lineWidth = width;
  ctx.strokeStyle = color;
  ctx.setLineDash(dash);
  ctx.stroke();
  ctx.setLineDash([]);
}

function dot(point, color, radius = 4) {
  ctx.beginPath();
  ctx.arc(...point, radius, 0, Math.PI * 2);
  ctx.fillStyle = color;
  ctx.fill();
}

function rectangle(box, color) {
  const [left, top, right, bottom] = box;
  ctx.strokeStyle = color;
  ctx.lineWidth = 1.6;
  ctx.strokeRect(left + 0.5, top + 0.5, right - left - 1, bottom - top - 1);
}

function draw() {
  if (!state.photo) return;
  ctx.drawImage(state.photo, 0, 0);
  const result = state.archive || state.measurement;
  const settings = state.archive?.settings || state.settings;
  if (!state.hide) {
    rectangle(settings.box, '#b5e7ff');
    if (result?.shape) {
      const {outline, center, apex} = result.shape;
      line([...outline, outline[0]], '#88ccff');
      dot(apex, '#f4f7ff');
      dot(center, '#88ccff');
    }
    if (settings.baseline) {
      line(settings.baseline, '#fff4af', 2, [8, 4]);
      for (const point of settings.baseline) dot(point, '#fff4af');
    }
    for (const side of sides) {
      const marks = settings.marks[side];
      if (!marks) continue;
      line(marks, colors[side], 3);
      for (const point of marks) dot(point, colors[side]);
    }
    drawPending();
  }
  if (state.first) {
    dot(state.first, '#fffbf2');
    if (state.pointer) {
      if (state.mode === 'crop') rectangle(boxFrom(state.first, state.pointer), '#fffbf2');
      else line([state.first, state.pointer], '#fffbf2', 1.6, [4, 3]);
    }
  }
  if (state.probe) {
    const [x, y] = state.probe.point;
    line([[x - 6, y], [x + 6, y]], '#ffffff');
    line([[x, y - 6], [x, y + 6]], '#ffffff');
  }
}

function metric(label, value) {
  const cell = document.createElement('div');
  const description = document.createElement('small');
  const amount = document.createElement('strong');
  description.textContent = label;
  amount.textContent = value;
  cell.append(description, amount);
  return cell;
}

function renderShape(result) {
  const shape = result?.shape;
  $('shapeMetrics').replaceChildren(...(shape ? [
    metric('Height', shape.height_mm + ' mm'),
    metric('Max width', shape.width_mm + ' mm'),
    metric('Area', shape.area_mm2 + ' mm²'),
    metric('Aspect', shape.aspect_ratio ?? '—'),
    metric('Apex shift', shape.apex_offset_mm + ' mm'),
  ] : []));
  const notes = [];
  if (shape?.cut_by_crop) notes.push('Silhouette touches the region edge.');
  if (result?.surface) notes.push(result.surface.dark_below_pixels + ' dark pixels below surface omitted.');
  if (!shape) notes.push('Mark the surface and choose a cutoff to measure the visible silhouette.');
  $('shapeNotes').textContent = notes.join(' ');
  const profile = [...(shape?.width_profile || [])].reverse();
  const widest = Math.max(1e-6, ...profile.map(band => band.width_mm));
  $('profile').replaceChildren(...profile.map(band => {
    const row = document.createElement('div');
    const label = document.createElement('span');
    const bar = document.createElement('span');
    label.textContent = band.height_mm.toFixed(2) + ' mm';
    bar.style.width = (band.width_mm / widest * 100) + '%';
    row.title = band.width_mm + ' mm wide';
    row.setAttribute('aria-label', label.textContent + ' high, ' + row.title);
    row.append(label, bar);
    return row;
  }));
}

function angleDescription(value) { return value == null ? '—' : value.toFixed(2) + '°'; }

function checkNote(side, result) {
  const reason = result?.angle_checks?.[side];
  if (reason) return reason;
  if (state.archive) return null;
  const marks = state.settings.marks[side];
  if (marks && state.sample?.pending?.some(item => item.kind === 'mark' && item.side === side)) {
    return 'Parked manuscript — see Handover.';
  }
  return null;
}

function renderAngles(result) {
  $('rows').replaceChildren(...sides.map(side => {
    const reading = result?.angles[side];
    const row = document.createElement('tr');
    row.dataset.side = side;
    for (const value of [side, angleDescription(reading?.angle),
      reading?.contact.join(', ') || '—', reading?.rim.join(', ') || '—']) {
      row.insertCell().textContent = value;
    }
    const note = checkNote(side, result);
    if (note) {
      const cell = row.insertCell();
      const flag = document.createElement('span');
      flag.className = 'check-flag';
      flag.textContent = note;
      cell.append(flag);
    } else {
      row.insertCell();
    }
    const cell = row.insertCell();
    if (reading && !state.archive) {
      const clear = document.createElement('button');
      clear.textContent = 'Clear ' + side;
      clear.onclick = action(async () => {
        state.settings.marks[side] = null;
        state.probe = null;
        await refresh();
      });
      cell.append(clear);
    }
    row.classList.toggle('active', state.probe?.measurement?.side === side);
    return row;
  }));
  const footprint = result?.summary.footprint_mm;
  $('footprint').textContent = 'Contact footprint ' + (footprint == null ? '— (needs both supported sides)' : footprint + ' mm');
}

function viewerStatus() {
  if (state.mode) {
    const guide = {
      crop: ['Click the upper-left corner of the region.', 'Click the opposite corner of the region.'],
      baseline: ['Click one end of the surface reference.', 'Click the other end of the surface reference.'],
      left: ['Click the left contact position.', 'Click a nearby point along the left rim.'],
      right: ['Click the right contact position.', 'Click a nearby point along the right rim.'],
    };
    return guide[state.mode][state.first ? 1 : 0] + '  Esc cancels.';
  }
  if (!state.probe) return 'Click the photo to inspect a source pixel.';
  const {point, rgb, brightness, measurement, height_mm} = state.probe;
  const parts = ['Pixel ' + point.join(', '), 'RGB ' + rgb.join('/'), 'luma ' + brightness];
  if (height_mm != null) parts.push(height_mm + ' mm above surface');
  if (measurement) parts.push(measurement.side + ' ' + measurement.role + ' · ' + angleDescription(measurement.angle));
  return parts.join(' · ');
}

function pendingMarks() {
  return (state.sample?.pending || []).filter(item => item.kind === 'mark' && item.marks);
}

function renderHandover() {
  const panel = $('handoverPanel');
  const handover = state.sample?.handover;
  const pending = state.sample?.pending || [];
  if (!pending.length && !handover) {
    panel.hidden = true;
    $('handoverEmpty').hidden = false;
    return;
  }
  $('handoverEmpty').hidden = true;
  panel.hidden = false;
  const parts = [];
  if (handover) {
    parts.push('Revision ' + handover.revision + ' saved ' + new Date(handover.created).toLocaleString() + '.');
    parts.push(handover.pending_count + ' manuscript(s) still need attention.');
  }
  $('handoverSummary').textContent = parts.join(' ');
  $('handoverAdopted').replaceChildren(...(handover?.adopted || []).map(text => {
    const item = document.createElement('li');
    item.textContent = text;
    return item;
  }));
  $('pendingList').replaceChildren(...pending.map((entry, index) => {
    const card = document.createElement('div');
    card.className = 'pending-card';
    const title = document.createElement('strong');
    title.textContent = entry.kind === 'baseline' ? 'Alternative surface line'
      : entry.kind === 'field' ? 'Conflicting ' + entry.field
      : entry.side + ' angle manuscript';
    const reason = document.createElement('p');
    reason.className = 'footnote';
    reason.textContent = entry.reason;
    card.append(title, reason);
    if (entry.kind === 'mark' && entry.marks && !state.archive) {
      const restore = document.createElement('button');
      restore.type = 'button';
      restore.textContent = 'Load points for re-marking';
      restore.onclick = action(async () => {
        // Load the original points back into the live draft without saving:
        // the inspector adjusts them and saves through the normal handover.
        state.settings.marks[entry.side] = structuredClone(entry.marks);
        state.probe = null;
        await refresh();
      });
      card.append(restore);
    }
    if (entry.kind === 'baseline' && entry.baseline && !state.archive) {
      const restore = document.createElement('button');
      restore.type = 'button';
      restore.textContent = 'Load this surface line';
      restore.onclick = action(async () => {
        state.settings.baseline = structuredClone(entry.baseline);
        if (entry.span_mm != null) state.settings.span_mm = entry.span_mm;
        state.settings.marks = {left: null, right: null};
        await refresh();
      });
      card.append(restore);
    }
    return card;
  }));
}

function drawPending() {
  if (state.archive) return;
  for (const entry of pendingMarks()) {
    const color = colors[entry.side] || '#ffffff';
    line(entry.marks, color, 2, [5, 4]);
    for (const point of entry.marks) {
      ctx.beginPath();
      ctx.arc(...point, 5, 0, Math.PI * 2);
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.4;
      ctx.stroke();
    }
  }
}

function render() {
  if (!state.sample) return;
  const settings = state.archive?.settings || state.settings;
  const result = state.archive || state.measurement;
  options($('sampleList'), state.samples, state.sample.id, row => row.title);
  $('photoInfo').textContent = [
    state.sample.synthetic ? 'Synthetic' : state.sample.source.prepared ? 'Prepared' : 'Imported',
    state.sample.width + ' × ' + state.sample.height + ' px',
  ].join(' · ');
  form.elements.threshold.value = settings.threshold;
  form.elements.span_mm.value = settings.span_mm;
  $('inputs').disabled = Boolean(state.archive);
  $('crop').disabled = Boolean(state.archive);
  $('leftMark').disabled = !settings.baseline;
  $('rightMark').disabled = !settings.baseline;
  $('original').textContent = state.hide ? 'Show marks' : 'Hide marks';
  $('original').setAttribute('aria-pressed', String(state.hide));
  $('setupDetails').textContent = ['Region ' + settings.box.join(', '),
    result?.surface ? 'Surface ' + result.surface.tilt_degrees + '°' : 'Surface unmarked'].join(' · ');
  const source = '/drop' + base() + '/source.png?download=1';
  const archive = state.archive;
  $('sourceLink').href = source + (archive ? '&report=' + archive.id : '');
  $('live').hidden = !archive;
  $('saveReport').disabled = Boolean(archive);
  options($('reportList'), [{id: ''}, ...state.sample.reports], archive?.id || '',
    row => row.id ? new Date(row.created).toLocaleString() + ' · ' + row.count + ' angles' : 'Open a saved inspection');
  $('downloads').hidden = !archive;
  if (archive) {
    const url = '/drop' + base() + '/reports/' + archive.id;
    $('reportCsv').href = url + '/angles.csv';
    $('reportImage').href = url + '/overlay.png';
  }
  $('viewerStatus').textContent = viewerStatus();
  renderAngles(result);
  renderShape(result);
  renderHandover();
  draw();
}

function boxFrom(a, b) {
  return [Math.min(a[0], b[0]), Math.min(a[1], b[1]), Math.max(a[0], b[0]) + 1, Math.max(a[1], b[1]) + 1];
}

function sourcePoint(event) {
  const bounds = canvas.getBoundingClientRect();
  const x = Math.floor((event.clientX - bounds.left) * canvas.width / bounds.width);
  const y = Math.floor((event.clientY - bounds.top) * canvas.height / bounds.height);
  return [Math.max(0, Math.min(canvas.width - 1, x)), Math.max(0, Math.min(canvas.height - 1, y))];
}

function startMode(mode) {
  inputs();
  Object.assign(state, {mode, first: null, pointer: null, probe: null, hide: false});
  render();
}

async function finishMode(point) {
  if (!state.first) {
    state.first = point;
    render();
    return;
  }
  const {first, mode} = state;
  if (mode === 'baseline' && Math.abs(first[0] - point[0]) < 6) {
    throw new Error('Place the other surface mark at least six pixels away horizontally.');
  }
  if (sides.includes(mode) && Math.hypot(first[0] - point[0], first[1] - point[1]) < 3) {
    throw new Error('Choose a rim point at least three pixels from the contact.');
  }
  if (mode === 'crop') state.settings.box = boxFrom(first, point);
  else if (mode === 'baseline') {
    state.settings.baseline = [first, point].sort((a, b) => a[0] - b[0]);
    state.settings.marks = {left: null, right: null};
  } else state.settings.marks[mode] = [first, point];
  Object.assign(state, {mode: null, first: null, pointer: null, probe: null});
  await refresh();
}

async function openReport(id) {
  const current = ++inspectionSequence;
  const archive = id ? await request(base() + '/reports/' + id) : null;
  if (current !== inspectionSequence) return;
  Object.assign(state, {archive, mode: null, first: null, pointer: null, probe: null});
  render();
}

$('add').onclick = () => $('importDialog').showModal();
$('cancelImport').onclick = () => $('importDialog').close();
$('importForm').onsubmit = action(async event => {
  event.preventDefault();
  const sample = await request('/samples', 'POST', new FormData(event.target));
  $('importDialog').close();
  event.target.reset();
  await reload(sample.id);
});
$('demo').onclick = action(async () => reload((await request('/demo', 'POST')).id));
$('sampleList').onchange = action(event => openSample(event.target.value));
$('crop').onclick = () => startMode('crop');
$('surface').onclick = () => startMode('baseline');
$('leftMark').onclick = () => startMode('left');
$('rightMark').onclick = () => startMode('right');
$('original').onclick = () => { state.hide = !state.hide; draw(); $('original').textContent = state.hide ? 'Show marks' : 'Hide marks'; $('original').setAttribute('aria-pressed', String(state.hide)); };
form.onsubmit = action(async event => {
  event.preventDefault();
  inputs();
  state.probe = null;
  await refresh();
});
$('saveSetup').onclick = action(async () => {
  if (!form.reportValidity()) return;
  inputs();
  const draft = structuredClone(state.settings);
  try {
    state.sample = await request(base() + '/settings', 'PUT',
      {settings: state.settings, revision: state.sample.revision});
    state.settings = structuredClone(state.sample.settings);
    state.probe = null;
    await refresh();
  } catch (error) {
    // Keep both manuscripts: the local draft stays on screen so the inspector
    // can reopen the sample and re-save instead of redrawing from memory.
    state.settings = draft;
    throw error;
  }
});
$('saveReport').onclick = action(async () => {
  if (!form.reportValidity()) return;
  inputs();
  const draft = structuredClone(state.settings);
  let response;
  try {
    response = await request(base() + '/reports', 'POST',
      {settings: state.settings, revision: state.sample.revision});
  } catch (error) {
    state.settings = draft;
    throw error;
  }
  state.sample = response.sample;
  await openReport(response.report.id);
});
$('reportList').onchange = action(event => openReport(event.target.value));
$('live').onclick = action(() => openReport(''));
canvas.onmousemove = event => {
  if (state.first) { state.pointer = sourcePoint(event); draw(); }
};
canvas.onclick = action(async event => {
  const point = sourcePoint(event);
  if (state.mode) await finishMode(point);
  else {
    const sample = state.sample.id;
    const report = state.archive?.id;
    const reading = await request(base() + '/point', 'POST', {point, settings: state.settings, report});
    if (state.sample.id === sample && state.archive?.id === report && !state.mode) {
      state.probe = reading;
      $('viewerStatus').textContent = viewerStatus();
      renderAngles(state.archive || state.measurement);
      draw();
    }
  }
});
document.addEventListener('keydown', event => {
  if (event.key !== 'Escape' || !state.mode) return;
  Object.assign(state, {mode: null, first: null, pointer: null});
  render();
});
action(() => reload())();
