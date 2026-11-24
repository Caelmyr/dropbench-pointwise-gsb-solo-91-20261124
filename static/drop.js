'use strict';

const $ = id => document.getElementById(id);
const sides = ['left', 'right'];
const colors = {left: '#ffb67a', right: '#6ff2c8'};
const canvas = $('canvas');
const ctx = canvas.getContext('2d');
const form = $('settings');
const state = {samples: [], sample: null, photo: null, settings: null, measurement: null,
  archive: null, mode: null, first: null, pointer: null, probe: null, hide: false, suggested: true};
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
      if (marks) {
        line(marks, colors[side], 3);
        for (const point of marks) dot(point, colors[side]);
      }
      const tangent = settings.tangents?.[side];
      if (tangent) {
        line([...tangent.support, tangent.end], colors[side], 3);
        for (const point of tangent.support) dot(point, colors[side], 2.5);
        line([tangent.anchor, tangent.end], colors[side], 1, [2, 3]);
        dot(tangent.anchor, colors[side], 2.5);
      }
      const suggestion = state.suggested ? result?.suggestions?.[side] : null;
      if (suggestion) {
        line([...suggestion.support, suggestion.end], colors[side], 1.5, [5, 4]);
        dot(suggestion.anchor, '#ffffff', 3);
      }
    }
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
  const support = state.probe?.measurement?.support;
  if (support) {
    for (const [x, y] of support) {
      ctx.beginPath();
      ctx.arc(x, y, 3, 0, Math.PI * 2);
      ctx.strokeStyle = '#ffffff';
      ctx.lineWidth = 1.4;
      ctx.stroke();
    }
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

function sourceLabel(reading) {
  if (!reading) return '—';
  if (reading.source === 'tangent') {
    if (reading.angle == null) return 'tangent, withheld';
    return 'tangent · ' + reading.support_count + ' edge points';
  }
  return 'hand marks';
}

function renderAngles(result) {
  $('rows').replaceChildren(...sides.map(side => {
    const reading = result?.angles[side];
    const row = document.createElement('tr');
    row.dataset.side = side;
    for (const value of [side, angleDescription(reading?.angle),
      reading?.contact.join(', ') || '—', reading?.rim.join(', ') || '—', sourceLabel(reading)]) {
      row.insertCell().textContent = value;
    }
    const cell = row.insertCell();
    if (reading && !state.archive) {
      const clear = document.createElement('button');
      clear.textContent = 'Clear ' + side;
      clear.onclick = action(async () => {
        state.settings.marks[side] = null;
        if (state.settings.tangents) delete state.settings.tangents[side];
        state.probe = null;
        await refresh();
      });
      cell.append(clear);
    }
    if (reading?.withheld) {
      const why = document.createElement('small');
      why.textContent = reading.withheld;
      cell.append(why);
    }
    row.classList.toggle('active', state.probe?.measurement?.side === side);
    return row;
  }));
  const footprint = result?.summary.footprint_mm;
  $('footprint').textContent = 'Contact footprint ' + (footprint == null ? '—' : footprint + ' mm');
}

function renderSuggestions(result) {
  const archive = state.archive;
  const settings = archive?.settings || state.settings;
  const suggestions = result?.suggestions || {};
  const notes = result?.suggestion_notes || {};
  $('useSuggestions').disabled = Boolean(archive) || !sides.some(side => suggestions[side]);
  $('useSuggestions').hidden = Boolean(archive);
  $('suggestionRows').replaceChildren(...sides.map(side => {
    const suggestion = suggestions[side];
    const adopted = settings.tangents?.[side];
    const row = document.createElement('div');
    row.className = 'suggestion-row' + (adopted ? ' adopted' : '');
    const name = document.createElement('span');
    name.className = 'side';
    name.textContent = side;
    const angle = document.createElement('span');
    angle.className = 'angle';
    angle.textContent = suggestion ? angleDescription(suggestion.angle) : '—';
    const detail = document.createElement('small');
    if (suggestion) {
      detail.textContent = `${suggestion.support.length} edge points · ±${suggestion.uncertainty_deg}° · `
        + `starts ${suggestion.start_height_px} px above surface`;
    } else {
      detail.textContent = notes[side] || 'No reliable tangent on this side.';
    }
    const cell = document.createElement('span');
    if (suggestion && !archive) {
      const use = document.createElement('button');
      use.type = 'button';
      use.textContent = adopted ? 'Adopted' : 'Use';
      use.disabled = Boolean(adopted);
      use.onclick = action(async () => {
        state.settings.marks[side] = null;
        state.settings.tangents = {...(state.settings.tangents || {}), [side]: {
          angle: suggestion.angle, anchor: suggestion.anchor, end: suggestion.end,
          support: suggestion.support, uncertainty_deg: suggestion.uncertainty_deg}};
        state.probe = null;
        await refresh();
      });
      cell.append(use);
    }
    row.append(name, angle, detail, cell);
    return row;
  }));
  const missing = sides.filter(side => !suggestions[side]).map(side => notes[side]).filter(Boolean);
  $('suggestionNote').textContent = missing.length ? [...new Set(missing)].join(' ') : '';
}

function renderSupport(result) {
  const measurement = state.probe?.measurement;
  if (!measurement) {
    $('supportSummary').textContent = 'Click a fitting edge point on the photo to see the points that support that side.';
    return;
  }
  const target = document.createElement('div');
  const reading = result?.angles[measurement.side];
  if (measurement.role === 'edge') {
    target.textContent = `${measurement.side} edge point ${measurement.pixel.join(', ')} supports the `
      + `${angleDescription(measurement.angle)} line from ${measurement.support.length} source points: `
      + measurement.support.map(point => point.join(', ')).join(' · ');
  } else if (measurement.role === 'contact') {
    target.textContent = `${measurement.side} contact is extrapolated from the visible edge; `
      + `it is not one of the ${measurement.support.length} fitted source points.`;
  } else {
    target.textContent = `${measurement.side} ${measurement.role} ends the adopted tangent and is not `
      + 'a measured edge point.';
  }
  const children = [target];
  if (reading?.source === 'tangent' && measurement.role === 'edge') {
    const now = reading.support_now.length;
    const note = document.createElement('small');
    note.textContent = now
      ? `At the current cutoff ${now} edge point${now === 1 ? '' : 's'} would still be offered on this side.`
      : 'At the current cutoff this side no longer has enough edge support.';
    children.push(note);
  }
  $('supportSummary').replaceChildren(...children);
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
  if (measurement) {
    parts.push(measurement.side + ' ' + measurement.role + ' · ' + angleDescription(measurement.angle)
      + (measurement.role === 'edge'
        ? ' · ' + measurement.support.length + ' supporting points'
        : ' · extrapolated, not a seen edge point'));
  }
  return parts.join(' · ');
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
  $('suggestToggle').setAttribute('aria-pressed', String(state.suggested));
  $('suggestToggle').disabled = Boolean(state.archive);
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
  renderSuggestions(result);
  renderSupport(result);
  renderShape(result);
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
    state.settings.tangents = null;
  } else {
    state.settings.marks[mode] = [first, point];
    if (state.settings.tangents) delete state.settings.tangents[mode];
  }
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
$('suggestToggle').onclick = () => {
  state.suggested = !state.suggested;
  $('suggestToggle').setAttribute('aria-pressed', String(state.suggested));
  draw();
};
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
  state.sample = await request(base() + '/settings', 'PUT',
    {settings: state.settings, revision: state.sample.revision});
  state.settings = structuredClone(state.sample.settings);
  state.probe = null;
  await refresh();
});
$('saveReport').onclick = action(async () => {
  if (!form.reportValidity()) return;
  inputs();
  const response = await request(base() + '/reports', 'POST', {settings: state.settings, revision: state.sample.revision});
  state.sample = response.sample;
  await openReport(response.report.id);
});
$('reportList').onchange = action(event => openReport(event.target.value));
$('useSuggestions').onclick = action(async () => {
  const suggestions = state.measurement?.suggestions || {};
  const adopted = {};
  for (const side of sides) {
    const suggestion = suggestions[side];
    state.settings.marks[side] = null;
    if (!suggestion) continue;
    adopted[side] = {angle: suggestion.angle, anchor: suggestion.anchor, end: suggestion.end,
      support: suggestion.support, uncertainty_deg: suggestion.uncertainty_deg};
  }
  state.settings.tangents = adopted;
  state.probe = null;
  await refresh();
});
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
      renderSupport(state.archive || state.measurement);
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
