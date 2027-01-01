// keepbest's page: what the flow in app.py and core_logic.py shows, and its
// open question. Everything comes from /api/state (keepbest/web.py); answers
// go back to /api/answer as the keys of the screen's choices, which are also
// its keyboard shortcuts. File names are only ever text.
import { html, render, useState, useEffect, useRef } from '/static/vendor/preact-htm.js';
import { Icon } from '/static/icons.js';
import { language, tr, trn } from '/static/i18n.js';

async function api(path, body) {
  const options = {};
  if (body !== undefined) {
    options.method = 'POST';
    options.headers = { 'Content-Type': 'application/json' };
    options.body = JSON.stringify(body);
  }
  let response;
  try {
    response = await fetch('/api' + path, options);
  } catch (err) {
    throw new Error(tr('keepbest is not responding. Is it still running?'));
  }
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || `${response.status} ${response.statusText}`);
  return data;
}

// A notification when keepbest's work ends while nobody looks at the page. Chosen in this browser,
// where the permission is too: both belong to the page's address (web.PORT).
const NOTIFY = 'keepbest-notify';
const notifies = () => {
  try { return 'Notification' in window && Notification.permission === 'granted' && localStorage.getItem(NOTIFY) === '1'; }
  catch (err) { return false; }
};
let notification = null;
function notify(text) {
  notification = new Notification('keepbest', { body: text, icon: '/static/icon.svg', tag: 'keepbest' });
  notification.onclick = () => { window.focus(); notification.close(); };
}
const looking = () => document.visibilityState === 'visible' && document.hasFocus();
addEventListener('focus', () => { if (notification) notification.close(); });
// What to say about what the page waits for now; nothing about a run the reader stopped, or a form.
function waitingText({ question, finished }) {
  if (!question) return finished === 130 ? '' : finished ? tr('keepbest ended with exit code {code}', { code: finished }) : tr('The run is finished.');
  if (isForm(question) || question.kind === 'path') return '';
  if (RESTING.includes(question.screen)) return tr('The run is finished.');
  return ANALYSED.includes(question.screen) ? tr('The analysis is finished. The duplicates are waiting for you.')
    : tr('keepbest needs your answer to go on.');
}

// Server mode: how long the page waits for keepbest to start again before it says it hasn't.
const RESTART_WAIT_MS = 30000;

const STEPS = [['settings', tr('Settings'), 'settings'], ['1', tr('Identical'), 'layers'], ['2', tr('Remux'), 'film'],
  ['3', tr('Visual'), 'image'], ['summary', tr('Summary'), 'flag']];
const OPTIMIZE_STEP = ['optimizer', 'media-optimizer', 'tools'];  // shown once it was started from the end menu
const STEP_ICONS = Object.fromEntries([...STEPS, OPTIMIZE_STEP].map(([id, , icon]) => [id, icon]));
const MODES = { trash: [tr('Trash'), 'b-keep'], dry_run: [tr('Dry run'), 'b-plain'], permanent: [tr('Permanent'), 'b-danger'] };

const STATUS = { done: [tr('Done'), 'b-ok'], skipped: [tr('Skipped'), 'b-borderline'], ignored: [tr('Not duplicates'), 'b-notdup'],
  pending: [tr('Still open'), 'b-plain'], over: [tr('Settled'), 'b-plain'] };
const MARKS = { success: '✓', warn: '!', error: '✗' };
const URL_PATTERN = /https?:\/\/[^\s)\]]*[^\s)\].,;:!?'"]/g;

// An icon of the shared set, or the film strip, which only the two media programs need.
function StepIcon({ name, size = 14 }) {
  if (name !== 'film') return html`<${Icon} name=${name} size=${size} />`;
  return html`<svg width=${size} height=${size} viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2"
    stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="2"></rect>
    <path d="M7 3v18"></path><path d="M17 3v18"></path><path d="M3 12h18"></path><path d="M3 7.5h4"></path>
    <path d="M3 16.5h4"></path><path d="M17 7.5h4"></path><path d="M17 16.5h4"></path></svg>`;
}

// A stage's banner is "Stage 2 · Remuxed videos"; the step bar has the number already.
const stageTitle = (event) => (/^\d$/.test(event.step || '') ? event.text.replace(/^[^·]*· /, '') : event.text);

// Text with its web links clickable (another keepbest's page); never markup from the text.
function Linked({ text }) {
  const parts = [];
  let last = 0;
  const value = String(text ?? '');
  for (const match of value.matchAll(URL_PATTERN)) {
    if (match.index > last) parts.push(value.slice(last, match.index));
    parts.push(html`<a href=${match[0]} target="_blank" rel="noopener noreferrer">${match[0]}</a>`);
    last = match.index + match[0].length;
  }
  parts.push(value.slice(last));
  return parts;
}

const Mode = ({ mode }) => {
  const [text, cls] = MODES[mode] || [String(mode).toUpperCase(), 'b-plain'];
  return html`<span class=${'badge ' + cls}>${text}</span>`;
};
const WHY_ASKED = { similar: tr('Similar'), folders: tr('Different folders') };
const BORDERLINE = tr('Borderline');
const Verdict = ({ borderline, why }) => (borderline
  ? html`<span class="badge b-borderline">${WHY_ASKED[why] || BORDERLINE}</span>` : html`<span class="badge b-ok">${tr('Confident')}</span>`);
const Key = ({ k }) => html`<kbd>${k === '' ? tr('Enter') : k}</kbd>`;

// Key badges are only shown for Enter and the numbers that keep another file.
// The other keys still work: the letter a key comes from is bold in its label
// ("Skip" for s) where the label has it, and every button names its key on hover.
function Label({ text, k }) {
  const value = String(text);
  if (!k || !/^[a-z]$/.test(k)) return value;
  const found = new RegExp(`(^|[^\\p{L}])(${k})`, 'iu').exec(value);
  if (!found) return value;
  const at = found.index + found[1].length;
  // One span: buttons lay out their children with gaps, a word must stay whole.
  return html`<span>${value.slice(0, at)}<b class="hotkey">${value[at]}</b>${value.slice(at + 1)}</span>`;
}
const keyTitle = (k) => (k === undefined ? undefined : tr('Key: {key}', { key: k === '' ? tr('Enter') : k }));

// Server mode (--listen): set from the state; the file manager would open on the server.
let SERVER = null;
const decimal = (n, places) => n.toLocaleString(language, { minimumFractionDigits: places, maximumFractionDigits: places, useGrouping: false });
const fmtBytes = (n) => {
  for (const unit of ['B', 'KB', 'MB', 'GB']) {
    if (n < 1024) return unit === 'B' ? `${n} B` : `${decimal(n, 1)} ${unit}`;
    n /= 1024;
  }
  return `${decimal(n, 1)} TB`;
};

// The trash (server mode): on a NAS the removed copies lie in a trash folder its
// recycle bin doesn't know, and there is no desktop to open it.
function TrashView({ onClose, onError, ready }) {
  const [data, setData] = useState(null);
  const [chosen, setChosen] = useState(() => new Set());
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  useEffect(() => { api('/trash').then(setData).catch((err) => onError(err.message)); }, []);
  const toggle = (id) => setChosen((old) => {
    const next = new Set(old);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });
  const act = async (what) => {
    const ids = [...chosen];
    if (what === 'delete' && !confirm(trn("Delete {n} file for good? It can't be brought back.",
      "Delete {n} files for good? They can't be brought back.", ids.length))) return;
    setBusy(true);
    try {
      const r = await api(`/trash/${what}`, { ids });
      setData(r);
      setChosen(new Set());
      setNote([what === 'restore' ? trn('{n} file restored.', '{n} files restored.', r.count)
        : trn('{n} file deleted for good.', '{n} files deleted for good.', r.count), ...r.problems].join(' '));
    } catch (err) { onError(err.message); }
    setBusy(false);
  };
  const entries = data ? data.entries : [];
  const all = entries.length > 0 && chosen.size === entries.length;
  return html`<section class="section stack">
    <div class="row"><button class="btn" onClick=${onClose}><${Icon} name="left" /> ${tr('Back')}</button></div>
    <h1>${tr('Trash')}</h1>
    <p class="muted">${data ? tr('Files keepbest and media-optimizer moved to the trash from {folder}.', { folder: data.root })
      : tr('Files keepbest and media-optimizer moved to the trash from this folder.')} ${data && data.recycleBin
      ? tr("Those in the NAS's recycle bin are listed too.")
      : tr("The NAS's own recycle bin doesn't hold them: restore them here, or delete them for good.")}</p>
    ${data && (data.days
      ? html`<p class="note note-info"><strong>${tr('Automatic clean-up is on:')}</strong> ${trn(
        'keepbest deletes files for good after {n} day in the trash.',
        'keepbest deletes files for good after {n} days in the trash.', data.days)}</p>`
      : html`<p class="note note-gray"><strong>${tr('Automatic clean-up is off:')}</strong> ${tr(
        'keepbest deletes nothing here by itself. The option {option} switches it on.',
        { option: html`<code>--trash-days</code>` })}</p>`)}
    ${data && data.recycleBin && html`<p class="note note-gray">${tr('The NAS empties its recycle bin itself, as set there.')}</p>`}
    ${!ready && html`<p class="note note-warn">${tr('The trash can be changed on the start screen, the end screen or the folder question.')}</p>`}
    ${note && html`<p class="note note-info">${note}</p>`}
    ${!data ? html`<p class="muted">${tr('Looking in the trash…')}</p>` : entries.length === 0 ? html`<p class="muted">${tr('The trash is empty.')}</p>` : html`
      <div class="row">
        <label><input type="checkbox" checked=${all} onChange=${() => setChosen(all ? new Set() : new Set(entries.map((e) => e.id)))} /> ${tr('All ({n})', { n: entries.length })}</label>
        <button class="btn btn-primary" disabled=${busy || !ready || !chosen.size} onClick=${() => act('restore')}><${Icon} name="undo" /> ${tr('Restore')}</button>
        <button class="btn btn-danger" disabled=${busy || !ready || !chosen.size} onClick=${() => act('delete')}><${Icon} name="trash" /> ${tr('Delete for good')}</button>
      </div>
      <div class="card">${entries.map((e) => html`<label class="list-row" key=${e.id}>
        <input type="checkbox" checked=${chosen.has(e.id)} onChange=${() => toggle(e.id)} />
        <span class="grow"><span class="mono">${e.path}</span><br />
          <span class="small muted">${e.deleted.replace('T', ' ')} · ${e.folder ? tr('a folder') : fmtBytes(e.size)}</span></span>
      </label>`)}</div>`}
  </section>`;
}

// Buttons for a file that is still on disk: open it in a new tab (pictures the
// browser can't show are rendered), or show it in its folder. In a group's
// table (onToggle) Open shows the picture, or plays the video, below its row
// instead; on a card, which shows it already, there is no Open (noOpen).
function FileActions({ id, video = false, open = false, onToggle = null, noOpen = false }) {
  const [note, setNote] = useState('');
  if (!id) return null;
  const reveal = async (e) => {
    e.currentTarget.blur();
    try { await api('/reveal', { id }); setNote(''); } catch (err) { setNote(err.message); }
  };
  const toggle = (e) => { e.currentTarget.blur(); onToggle(); };
  return html`<span class="file-actions">
    ${noOpen ? null : onToggle
      ? html`<button class="btn btn-small" aria-pressed=${open} onClick=${toggle}
          title=${video ? (open ? tr('Hide the player') : tr('Play it below')) : (open ? tr('Hide the picture') : tr('Show the picture below'))}>
          <${Icon} name=${open ? 'x' : 'image'} size=${14} /> ${open ? tr('Hide') : tr('Open')}</button>`
      : html`<a class="btn btn-small" href=${`/api/file/${encodeURIComponent(id)}`} target="_blank" rel="noopener"
          title=${video ? tr('Play it in a new tab') : tr('Open it in a new tab')}><${Icon} name="link" size=${14} /> ${tr('Open')}</a>`}
    ${!SERVER && html`<button class="btn btn-small" onClick=${reveal} title=${tr('Open its folder in the file manager')}><${Icon} name="folder" size=${14} /> ${tr('Show in folder')}</button>`}
    ${note && html`<span class="small k-error">${note}</span>`}
  </span>`;
}

// Why a file is kept: score_image's criteria in which it ranks above the others.
const CRITERIA = {
  /* Translators: why a file is kept, after "Kept #0:" */
  part: tr('fuller view'),
  resolution: tr('larger resolution'), lossless: tr('lossless format'), format: tr('preferred format'),
  name: tr('name without a copy number'), bpp: tr('less compressed (more bits per pixel)'), age: tr('older file'),
};
// The table cell each criterion is shown in.
const CRITERION_CELLS = { resolution: 'resolution', lossless: 'type', format: 'format', name: 'file', bpp: 'bpp' };

function reasons(group, keepIndex) {
  const by = {};
  group.images.forEach((image, i) => {
    if (i !== keepIndex && image.beaten) (by[image.beaten] = by[image.beaten] || []).push(i);
  });
  return Object.keys(CRITERIA).filter((c) => by[c]).map((c) => {
    const text = c === 'lossless' && group.images[keepIndex].jxlPreferred ? 'JPEG XL (prefer_jxl)' : CRITERIA[c];
    return { criterion: c, text, against: by[c] };
  });
}

function Why({ group, keepIndex, decided }) {
  const list = reasons(group, keepIndex);
  if (!list.length) return null;
  const all = group.images.length - 1;
  return html`<p class="why"><span class="muted">${decided ? tr('Kept #{number}:', { number: keepIndex })
    : tr('Recommended #{number}:', { number: keepIndex })}</span>
    ${list.map((r, i) => html`<span key=${r.criterion}>${i ? ', ' : ' '}<b>${r.text}</b>${
      r.against.length < all ? html` <span class="muted">(${tr('compared with {files}', { files: r.against.map((n) => `#${n}`).join(', ') })})</span>` : ''}</span>`)}</p>`;
}

// What a picture of a similar group shows, next to the group's #0 (crops.py's place).
function partText({ place }) {
  if (!place) return '';
  const share = place[2] * place[3];
  const percent = (v) => (Math.min(99, Math.max(1, Math.round(v * 100))) / 100).toLocaleString(language, { style: 'percent' });
  return share < 1 ? tr('shows {percent} of #0', { percent: percent(share) })
    : tr('shows more: #0 is {percent} of it', { percent: percent(1 / share) });
}

// --- the log ----------------------------------------------------------------------
// A picture opened in its table row; a click shows it at full size in a new tab.
function InlinePicture({ image }) {
  const [failed, setFailed] = useState(false);
  if (failed) return html`<span class="small muted">${tr('No preview here.')} <a href=${`/api/file/${encodeURIComponent(image.file)}`}
    target="_blank" rel="noopener">${tr('Try it in a new tab')}</a></span>`;
  return html`<a href=${`/api/file/${encodeURIComponent(image.file)}`} target="_blank" rel="noopener" title=${tr('Full size in a new tab')}>
    <img class="inline-picture" src=${previewSrc(image.preview, false)} alt=${image.name} onError=${() => setFailed(true)} /></a>`;
}

// A table's rows whose file is open below them: [is row i open, toggle row i].
function useOpenRows() {
  const [opened, setOpened] = useState(() => new Set());
  const toggle = (i) => setOpened((now) => {
    const next = new Set(now);
    if (!next.delete(i)) next.add(i);
    return next;
  });
  return [(i) => opened.has(i), toggle];
}

// What happens to a file (Keep, Remove), or what did.
const BADGES = { keep: [tr('Keep'), 'b-keep'], remove: [tr('Remove'), 'b-remove'], kept: [tr('Kept'), 'b-keep'], gone: [tr('Gone'), 'b-gone'] };
const TYPES = { lossless: tr('lossless'), lossy: tr('lossy'), unknown: tr('unknown') };

// The class of file i's value *name* in a table or on a card: the kept file's values that decided
// against another file stand out.
function winners(group, keepIndex) {
  const won = new Set(reasons(group, keepIndex).map((r) => CRITERION_CELLS[r.criterion]));
  return (i, name, cls = '') => (i === keepIndex && won.has(name) ? `${cls} win`.trim() : cls);
}

function VisualTable({ group, keepIndex = 0, done = false, actions = null }) {
  const cell = winners(group, keepIndex);
  const [isOpen, toggle] = useOpenRows();
  const inline = (i) => ({ open: isOpen(i), onToggle: group.images[i].preview ? () => toggle(i) : null });
  const actionsOf = actions || ((i, opener) => html`<${FileActions} id=${group.images[i].file} ...${opener} />`);
  return html`<div class="table-box"><table>
    <thead><tr><th>#</th><th>${tr('Action')}</th><th>${tr('File')}</th><th>${tr('Format')}</th><th>${tr('Type')}</th><th class="num">${tr('Resolution')}</th>
      <th class="num">${tr('Size')}</th><th class="num">${tr('BPP')}</th><th class="num">${tr('Diff')}</th><th></th></tr></thead>
    <tbody>${group.images.map((image, i) => {
      const kept = i === keepIndex;
      const badge = (done ? (kept ? BADGES.kept : BADGES.gone) : (kept ? BADGES.keep : BADGES.remove));
      const hot = image.diff !== null && image.diff > group.borderlineAbove;
      return html`<tr class=${kept ? 'kept' : ''} key=${i}>
        <td class="mono">${i}</td><td><span class=${'badge ' + badge[1]}>${badge[0]}</span></td>
        <td class=${cell(i, 'file', 'file')}>${image.name}${image.place && html` <span class="small muted">(${partText(image)})</span>`}</td><td class=${cell(i, 'format')}>${image.format}</td>
        <td class=${cell(i, 'type')}>${TYPES[image.type]}</td>
        <td class=${cell(i, 'resolution', 'num')}>${image.width}×${image.height}</td><td class="num">${image.size}</td>
        <td class=${cell(i, 'bpp', 'num')}>${image.bpp === null ? '' : decimal(image.bpp, 2)}</td>
        <td class=${'num' + (hot ? ' diff-hot' : '')}>${image.diff === null ? '—' : image.diff}</td>
        <td class="actions"><div class="cell-actions">${actionsOf(i, inline(i))}</div></td>
      </tr>
      ${isOpen(i) && image.file && html`<tr class="picture-row" key=${'picture' + i}>
        <td></td><td colspan="9"><${InlinePicture} image=${image} /></td></tr>`}`;
    })}</tbody>
  </table></div>`;
}

// Identical files and remuxed videos; Open shows the picture or plays the video below its row.
function ExactTable({ group, keepIndex = 0 }) {
  const remux = group.kind === 'remux';
  const [isOpen, toggle] = useOpenRows();
  const columns = remux ? 6 : 4;
  return html`<div class="table-box"><table>
    <thead><tr><th>#</th><th>${tr('Action')}</th><th>${tr('File')}</th>${remux && html`<th class="num">${tr('Size')}</th><th>${tr('Streams')}</th>`}
      <th></th></tr></thead>
    <tbody>${group.files.map((file, i) => {
      const kept = keepIndex === null || i === keepIndex;
      return html`<tr class=${i === keepIndex ? 'kept' : ''} key=${i}>
        <td class="mono">${i}</td><td><span class=${'badge ' + (kept ? BADGES.keep : BADGES.remove)[1]}>${(kept ? BADGES.keep : BADGES.remove)[0]}</span></td>
        <td class="file">${file.name}</td>
        ${remux && html`<td class="num">${file.size}</td><td class="small muted">${file.streams}</td>`}
        <td class="actions"><div class="cell-actions"><${FileActions} id=${file.file} video=${remux || file.video}
          open=${isOpen(i)} onToggle=${() => toggle(i)} /></div></td>
      </tr>
      ${isOpen(i) && file.file && html`<tr class="picture-row" key=${'open' + i}><td></td><td colspan=${columns - 1}>${
        remux || file.video
          ? html`<${Player} file=${file} hint=${tr('Show in folder opens it in your file manager.')} />`
          : html`<${InlinePicture} image=${{ name: file.name, preview: file.file, file: file.file }} />`}</td></tr>`}`;
    })}</tbody>
  </table></div>`;
}

function Summary({ event }) {
  const s = event.stats;
  const dry = event.mode === 'dry_run';
  const tiles = [[tr('Scanned'), s.scanned], [dry ? tr('Exact copies to remove') : tr('Exact copies removed'), s.exact_deleted]];
  if (s.remux_deleted) tiles.push([dry ? tr('Remuxed videos to remove') : tr('Remuxed videos removed'), s.remux_deleted]);
  tiles.push([dry ? tr('Identical images to remove') : tr('Identical images removed'), s.similar_deleted],
    [dry ? tr('To rename') : tr('Renamed'), s.renamed], [tr('Groups skipped'), s.groups_skipped]);
  if (s.groups_ignored) tiles.push([tr('Not duplicates'), s.groups_ignored]);
  tiles.push([tr('Failed'), s.failed], [dry ? tr('Space that would be freed') : tr('Space freed'), event.sizeFreed]);
  return html`<div class="stack-tight">
    <dl class="tiles">${tiles.map(([label, value]) => html`<div class="tile" key=${label}><dt>${label}</dt><dd>${value}</dd></div>`)}</dl>
    ${event.totalsNote && html`<p class="line k-dim">${event.totalsNote}</p>`}
    ${dry && html`<p class="line k-dim">${tr('Nothing was deleted or renamed.')}</p>`}
    ${event.logEntries > 0 && html`<p class="line k-dim">${trn('Log ({n} entry):', 'Log ({n} entries):', event.logEntries)} <span class="mono">${event.logPath}</span></p>`}
    ${event.note && html`<p class="line">${event.note}</p>`}
  </div>`;
}

// media-optimizer's numbers (its results file, handoff.summary): tiles as in
// keepbest's own summary, a line per stage, and what both freed together.
function ToolResults({ results }) {
  return html`<div class="stack-tight">
    <dl class="tiles">${results.tiles.map(([label, value]) => html`<div class="tile" key=${label}><dt>${label}</dt><dd>${value}</dd></div>`)}</dl>
    ${results.stages.map((line) => html`<p class="line k-dim">${line}</p>`)}
    ${results.dry && html`<p class="line k-dim">${tr('A preview: nothing was converted.')}</p>`}
    ${results.together && html`<p class="line k-success"><span class="mark">${MARKS.success}</span>${results.together}</p>`}
  </div>`;
}

// Another program's output (media-optimizer), as in cdport: it follows new
// lines only while scrolled to its end; Stop is Ctrl+C for that program. One
// with a page of its own (handoff) gets this tab while it runs: its page leads
// back here, and until it has ended this box links to it.
function Tool({ event }) {
  const body = useRef(null);
  const stick = useRef(true);
  const [stopping, setStopping] = useState(false);
  useEffect(() => {
    if (stick.current && body.current) body.current.scrollTop = body.current.scrollHeight;
  });
  const scrolled = (e) => { stick.current = e.target.scrollTop + e.target.clientHeight >= e.target.scrollHeight - 40; };
  const stop = async () => {
    if (!confirm(tr('Stop {program}? It stops as on Ctrl+C and can continue next time.', { program: event.name }))) return;
    setStopping(true);
    await api('/stop-tool', {}).catch(() => {});
  };
  const status = event.running
    ? html`<span class="row small"><span class="spinner" aria-hidden="true"></span> ${event.handoff ? tr('running on its own page') : tr('running')}</span>`
    : event.code === 0 ? html`<span class="small k-success">${tr('done')}</span>`
      : html`<span class="small k-error">${event.code === 127 ? tr('could not be started') : tr('exit code {code}', { code: event.code })}</span>`;
  return html`<div class="tool">
    <div class="row tool-head"><b>${event.name}</b><span class="mono small muted">${event.command}</span>${status}
      ${event.running && html`<button class="btn btn-small push" disabled=${stopping} onClick=${stop}>
        <${Icon} name="stop" size=${14} /> ${stopping ? tr('Stopping…') : tr('Stop {program}', { program: event.name })}</button>`}</div>
    ${event.handoff && event.running && html`<p class="line">${event.url
      ? html`${tr('It asks for its settings and shows the run on its page, which leads back here when done.')} <a href=${event.url}>${tr("Go to {program}'s page", { program: event.name })}</a>`
      : tr('Starting its page…')}</p>`}
    ${event.results && html`<${ToolResults} results=${event.results} />`}
    ${event.lines.length > 0 && (event.handoff || !event.running   // once done, its numbers come first
      ? html`<details><summary class="small muted">${tr('Its output')}</summary><pre class="tool-body">${event.lines.join('\n')}</pre></details>`
      : html`<pre class="tool-body" ref=${body} onScroll=${scrolled}>${event.lines.join('\n')}</pre>`)}
  </div>`;
}

const amount = (event, n) => (event.size ? fmtBytes(n) : n.toLocaleString(language));
// 42 s, 3 min 20 s, 1 h 5 min
const fmtTime = (seconds) => {
  const s = Math.round(seconds), min = Math.floor(s / 60);
  if (!min) return `${s} s`;
  return min < 60 ? `${min} min${s % 60 ? ` ${s % 60} s` : ''}` : `${Math.floor(min / 60)} h ${min % 60} min`;
};

// Work in progress: how far it is, what it is for, and the file it is at.
function Progress({ event }) {
  const { done, total, elapsed } = event;
  // A guess from the pace so far; before 5 seconds there is none worth showing.
  const left = elapsed >= 5 && done ? (elapsed / done) * (total - done) : null;
  return html`<div class="progress-box">
    <div class="progress"><span class="spinner" aria-hidden="true"></span><span>${tr('{text}…', { text: event.label })}</span>
      <span class="bar"><span style=${{ width: `${(100 * done) / total}%` }}></span></span>
      <span class="progress-amount">${amount(event, done)} / ${amount(event, total)} · ${Math.floor((100 * done) / total)} %</span>
      ${left !== null && html`<span class="muted">${left < 60 ? tr('less than a minute left')
        : tr('about {time} left', { time: fmtTime(Math.ceil(left / 60) * 60) })}</span>`}</div>
    ${event.about && html`<div class="small muted">${event.about}</div>`}
    <div class="progress-now" title=${event.now}>${event.now || '\u00a0'}</div></div>`;
}

function Item({ event }) {
  switch (event.kind) {
    case 'info':
      return html`<p class="line"><${Linked} text=${event.text} /></p>`;
    case 'success': case 'warn': case 'error':
      return html`<p class=${'line k-' + event.kind}><span class="mark">${MARKS[event.kind]}</span><${Linked} text=${event.text} /></p>`;
    case 'dim':
      return html`<p class="line k-dim">${event.text}</p>`;
    case 'outcome':
      return html`<p class=${'outcome tone-' + event.tone}><span>${event.symbol}</span><span>${event.label}</span>
        <span class="name">${event.name}</span></p>`;
    case 'exact_heading':
      return html`<h3 class="group-head"><span class="mono">[${event.number}/${event.total}]</span>
        <span class=${'badge ' + (event.groupKind === 'remux' ? 'b-keep' : 'b-notdup')}>${event.groupKind === 'remux' ? tr('Remux') : tr('Identical')}</span>
        ${event.tracks && event.tracks !== 'same' && html`<span class="badge b-borderline">${TRACK_BADGE[event.tracks] || TRACK_BADGE.differ}</span>`}
        <span class="muted">${trn('{n} file', '{n} files', event.count)} · ${event.groupKind === 'remux' ? tr('same video stream in different containers')
          : tr('{size} each', { size: event.size })}</span></h3>`;
    case 'exact_table':
      return html`<${ExactTable} group=${event.group} keepIndex=${event.keepIndex} />`;
    case 'group_line':
      return html`<h3 class="group-head"><span class="mono">[${event.position}]</span><${Verdict} borderline=${event.borderline} why=${event.why} />
        <span class="muted">${tr('worst difference {worst} of {limit} allowed (0 = pixel-identical)', { worst: event.worst, limit: event.limit })}</span></h3>`;
    case 'group_table':
      return html`<${VisualTable} group=${event.group} keepIndex=${event.keepIndex} done=${event.done} />`;
    case 'stage3_header':
      return html`<p class="line row"><span>${tr('Limit {limit} ({preset})', { limit: event.limit, preset: event.preset })}</span><span class="muted">·</span>
        <span>${tr('Confirm: {choice}', { choice: event.confirm })}</span><${Mode} mode=${event.mode} /></p>`;
    case 'summary':
      return html`<${Summary} event=${event} />`;
    case 'folder_header':
      return html`<p class="line">${event.main_on ? tr('Main folder: included') : tr('Main folder: excluded')} · ${event.files_text}</p>`;
    case 'progress':
      if (!event.total) return null;
      return event.running
        ? html`<${Progress} event=${event} />`
        : html`<p class="line k-dim">${event.label}: ${event.done < event.total
          ? tr('{done} of {total} done', { done: amount(event, event.done), total: amount(event, event.total) })
          : tr('{total} done', { total: amount(event, event.total) })}${event.elapsed >= 5 ? ` · ${fmtTime(event.elapsed)}` : ''}</p>`;
    case 'status':
      return event.running ? html`<div class="progress-box"><div class="progress"><span class="spinner" aria-hidden="true"></span>${event.text}</div>
        ${event.now && html`<div class="progress-now" title=${event.now}>${event.now}</div>`}</div>` : null;
    case 'answer':
      return html`<p class="answer">${event.text}</p>`;
    case 'tool':
      return html`<${Tool} event=${event} />`;
    default:
      return null;
  }
}

// --- answering --------------------------------------------------------------------
// The key buttons of a screen's menu; keys handled elsewhere on the screen are
// left out, and so is a choice that only repeats the Enter button (Quit at the end).
function Menu({ question, answer, sending, skip = () => false }) {
  const expand = (key) => {
    const m = /^([a-z]*)(\d+)-\1(\d+)$/.exec(key);
    if (!m) return [key];
    const keys = [];
    for (let n = Number(m[2]); n <= Number(m[3]); n++) keys.push(m[1] + n);
    return keys;
  };
  return html`<div class="row" style=${{ alignItems: 'flex-start', gap: '14px 28px' }}>
    ${question.menu.map(([title, items]) => {
      const buttons = items.filter(([key, label]) => !skip(key) && label !== question.primary)   // both in one language
        .flatMap(([key, label]) => expand(key).map((k) => [k, label]));
      if (!buttons.length) return null;
      return html`<div class="menu-group" key=${title}><span class="title">${title}</span><div class="row">
        ${buttons.map(([k, label]) => html`<button class="btn" key=${k} disabled=${sending} title=${keyTitle(k)}
          onClick=${() => answer(k)}><${Label} text=${label} k=${k} />${/^\d+$/.test(k) ? html` <${Key} k=${k} />` : ''}</button>`)}
      </div></div>`;
    })}
  </div>`;
}

function Primary({ question, answer, sending, danger = false }) {
  if (!question.primary) return null;
  return html`<div><button class=${'btn ' + (danger ? 'btn-danger' : 'btn-primary')} disabled=${sending}
    onClick=${() => answer('')}><${Icon} name="check" /> ${question.primary} <${Key} k="" /></button></div>`;
}

// A key's label in the screen's menu.
const labelOf = (q, key) => {
  for (const [, items] of q.menu) for (const [k, label] of items) if (k === key) return label;
  return key;
};

// Where each file has its own Keep button: what Enter does, as a line instead of a button.
function EnterHint({ question }) {
  if (!question.primary) return null;
  return html`<p class="line small muted"><${Key} k="" /> ${question.primary}</p>`;
}

function SettingRow({ row, set, sending }) {
  if (row.type === 'note') return html`<p class=${'setting-note' + (row.style === 'hint' ? ' hint' : '')}>${row.text}</p>`;
  if (row.type === 'folders') {
    const subs = row.chosen === row.total ? trn('{n} subfolder', 'all {n} subfolders', row.total)
      : trn('{chosen} of {n} subfolder', '{chosen} of {n} subfolders', row.total, { chosen: row.chosen });
    return html`<div class="setting"><div class="label">${row.label}</div>
      <div class="value"><span>${row.mainOn ? tr('main folder') : html`<span class="k-warn">${tr('main folder excluded')}</span>`} + ${subs}</span>
        <button class="btn btn-small" disabled=${sending} title=${keyTitle(row.key)} onClick=${() => set(row.key)}>
          <${Icon} name="folder" size=${14} /><${Label} text=${tr('Choose folders')} k=${row.key} /></button></div></div>`;
  }
  const locked = row.locked !== null && row.locked !== undefined;
  return html`<div class=${'setting' + (locked ? ' locked' : '')}>
    <div class="label" title=${keyTitle(row.key)}>${row.label}</div>
    <div class="value">
      <div class="choices" role="group" aria-label=${row.label}>
        ${row.options.filter((o) => !locked || o.current).map((o, i) => html`<button key=${o.label}
          class=${'choice' + (o.current ? ' on' : '') + (o.danger ? ' danger' : '')} aria-pressed=${o.current}
          disabled=${sending || locked || o.unavailable || o.current}
          onClick=${() => set(row.key, row.options.indexOf(o))}>${o.label}</button>`)}
      </div>
      ${locked && html`<span class="small muted">${tr('Locked: {reason}', { reason: row.locked })}</span>`}
    </div>
  </div>`;
}

function NotifyRow() {
  const [on, setOn] = useState(notifies);
  const [problem, setProblem] = useState(window.isSecureContext ? '' : tr('Your browser allows this only over HTTPS.'));
  const choose = async (wanted, button) => {
    button.blur();
    setProblem('');
    try {
      if (wanted && await Notification.requestPermission() !== 'granted') {
        setProblem(tr("Your browser blocks notifications from this page. Its settings for this address can allow them."));
        return;
      }
      localStorage.setItem(NOTIFY, wanted ? '1' : '0');
      if (wanted) notify(tr('This is how keepbest tells you that it is done.'));
      setOn(wanted);
    } catch (err) {   // phones: no Notification, or one that a page can't make
      try { localStorage.removeItem(NOTIFY); } catch (e) { /* nothing was kept */ }
      setProblem(tr("This browser can't show notifications from keepbest."));
    }
  };
  return html`<div class="setting notify"><div class="label">${tr('Notification')}
      <div class="small muted">${problem || tr('When a run is finished or needs you while you do something else. This browser remembers it.')}</div></div>
    <div class="value"><div class="choices" role="group" aria-label=${tr('Notification')}>
      ${[[true, tr('on')], [false, tr('off')]].map(([value, text]) => html`<button key=${text} class=${'choice' + (on === value ? ' on' : '')}
        aria-pressed=${on === value} disabled=${on === value || !window.isSecureContext}
        onClick=${(e) => choose(value, e.currentTarget)}>${text}</button>`)}</div></div></div>`;
}

function Panel({ panel }) {
  const groups = trn('{n} group', '{n} groups', panel.groups);
  const state = panel.finished
    ? [tr('finished'), groups, trn('{n} file to remove', '{n} files to remove', panel.to_remove), tr('{n} to rename', { n: panel.to_rename })]
    : [groups, tr('{n} done', { n: panel.done }), tr('{n} skipped', { n: panel.skipped }),
      ...(panel.ignored ? [tr('{n} not duplicates', { n: panel.ignored })] : []), tr('{n} open', { n: panel.open - panel.skipped })];
  return html`<div class="note note-info">
    <b>${panel.dry ? tr('Saved dry run from {when}', { when: panel.when }) : tr('Saved session from {when}', { when: panel.when })}</b>
    ${state.map((part) => ` · ${part}`)}
    ${panel.description && html`<div class="small">${tr('Matched with: {settings}.', { settings: panel.description })}</div>`}
  </div>`;
}

function StartForm({ question, answer, sending }) {
  const q = question;
  const set = (key, index) => answer(index === undefined ? key : { set: [key, index] });
  return html`<div class="stack">
    <dl class="facts">
      ${q.groups
        ? html`<dt>${tr('Groups')}</dt><dd>${tr('{number} from {program}', { number: html`<b>${q.groups}</b>`, program: q.groupsFrom })}
            <span class="muted"> · ${tr('below {folder}', { folder: html`<span class="mono" title=${q.target}>${q.targetShort}</span>` })}</span></dd>`
        : html`<dt>${tr('Folder')}</dt><dd class="row"><span class="mono" title=${q.target}>${q.targetShort}</span>
        <button class="btn btn-small" disabled=${sending} title=${keyTitle('c')} onClick=${() => answer('c')}>
          <${Icon} name="folder" size=${14} /><${Label} text=${tr('Change directory')} k="c" /></button></dd>`}
      <dt>${tr('Files')}</dt><dd>${tr('{number} in scope', { number: html`<b>${q.inScope}</b>` })} <span class="muted">(${
        trn('{n} image', '{n} images', q.inScope - q.scopeVideos)}, ${trn('{n} video', '{n} videos', q.scopeVideos)})</span>
        ${q.moreInSubfolders > 0 && html` <span class="muted">· ${tr('{n} more in subfolders', { n: q.moreInSubfolders })}</span>`}</dd>
    </dl>
    ${q.panel && html`<${Panel} panel=${q.panel} />`}
    <div>
      <div class="row settings-head"><h2>${tr('Settings')}</h2><${Mode} mode=${q.mode} /></div>
      <div class="settings">${q.rows.map((row, i) => html`<${SettingRow} key=${i} row=${row} set=${set} sending=${sending} />`)}
        <${NotifyRow} /></div>
    </div>
    ${q.blocked && html`<p class="note note-warn">${q.blocked}</p>`}
    ${!q.blocked && !q.primary && q.nothingToScan && html`<p class="note note-warn">${tr('Fewer than two files in scope - nothing to compare.')}</p>`}
    <div class="row">
      <${Primary} question=${q} answer=${answer} sending=${sending} />
      ${q.keys.includes('a') && html`<button class="btn btn-danger" disabled=${sending} title=${keyTitle('a')} onClick=${() => answer('a')}>
        <${Icon} name="trash" /> ${tr('{text}…', { text: labelOf(q, 'a') })}</button>`}
      ${q.keys.includes('n') && html`<button class="btn" disabled=${sending} title=${keyTitle('n')} onClick=${() => answer('n')}>
        <${Icon} name="undo" /> ${tr('Start over: discard the session')}</button>`}
    </div>
  </div>`;
}

// Folders opened in the tree; kept while the same tree is asked again after each change.
const opened = new Set();

function FolderTree({ question, answer, sending }) {
  const q = question;
  const [, redraw] = useState(0);
  const entries = q.entries;
  // A folder's place in the tree: its parent is the closest one above it with less depth.
  const parent = entries.map((e, i) => {
    for (let j = i - 1; j >= 0; j--) if (entries[j].depth < e.depth) return j;
    return -1;
  });
  const hasChildren = entries.map((e, i) => i + 1 < entries.length && entries[i + 1].depth > e.depth);
  const visible = (i) => parent[i] === -1 || (opened.has(entries[parent[i]].rel) && visible(parent[i]));
  // Deeper folders switched off are counted on a closed folder, so nothing is hidden unnoticed.
  const offBelow = (i) => {
    let off = 0;
    for (let j = i + 1; j < entries.length && entries[j].depth > entries[i].depth; j++) if (!entries[j].on) off++;
    return off;
  };
  const toggle = (rel) => { if (opened.has(rel)) opened.delete(rel); else opened.add(rel); redraw((n) => n + 1); };
  return html`<div class="stack">
    <p class="muted">${tr('A folder you switch off loses only its own files; you are asked whether the folders below it change too.')}</p>
    <label class="switch-row" title=${keyTitle('m')}>
      <span><b><${Label} text=${tr('Main folder')} k="m" /></b> <span class="muted">· ${q.header.files_text}</span></span>
      <input class="switch" type="checkbox" checked=${q.header.main_on} disabled=${sending} onChange=${() => answer('m')} /></label>
    <div class="row"><span class="small muted">${tr('Subfolders')}</span>
      <button class="btn btn-small" disabled=${sending} title=${keyTitle('a')} onClick=${() => answer('a')}><${Label} text=${tr('All')} k="a" /></button>
      <button class="btn btn-small" disabled=${sending} title=${keyTitle('n')} onClick=${() => answer('n')}><${Label} text=${tr('None')} k="n" /></button></div>
    <ul class="tree">${entries.map((e, i) => {
      if (!visible(i)) return null;
      const open = opened.has(e.rel);
      const hidden = hasChildren[i] && !open ? offBelow(i) : 0;
      return html`<li key=${e.rel} class=${e.on ? '' : 'off'}>
        <div class="tree-row" style=${{ paddingLeft: `${4 + e.depth * 26}px` }}>
          ${hasChildren[i]
            ? html`<button class="twisty" aria-expanded=${open} aria-label=${open ? tr('Close {name}', { name: e.name }) : tr('Open {name}', { name: e.name })}
                onClick=${(ev) => { toggle(e.rel); ev.currentTarget.blur(); }}><${Icon} name="right" /></button>`
            : html`<span class="twisty"></span>`}
          <label><input type="checkbox" checked=${e.on} disabled=${sending} onChange=${() => answer(e.key)} />
            <span class="name">${e.name}</span>
            ${hidden > 0 && html`<span class="small k-warn">${tr('{n} below off', { n: hidden })}</span>`}
            <span class="amount">${e.amount}</span></label></div></li>`;
    })}</ul>
    <p class="small"><b>${tr('Selected:')}</b> ${q.header.main_on ? tr('main folder') : html`<span class="k-warn">${tr('main folder excluded')}</span>`}${' + '}${
      trn('{chosen} of {n} subfolder', '{chosen} of {n} subfolders', q.entries.length, { chosen: q.chosen })} · ${q.scopeText}</p>
    <${Primary} question=${q} answer=${answer} sending=${sending} />
  </div>`;
}

// The browser can't hand out folder paths, so the server lists folders to choose from.
let lastFolder = '';
let lastStart = null;
function FolderPicker({ question, answer, sending }) {
  const [listing, setListing] = useState(null);
  const [typed, setTyped] = useState('');
  const [error, setError] = useState('');
  const open = async (path) => {
    try {
      const data = await api(`/folders?path=${encodeURIComponent(path)}`);
      setListing(data);
      setTyped(data.path);
      lastFolder = data.path;
      setError('');
    } catch (err) {
      setError(err.message);
    }
  };
  // The current folder; the last one listed only when the same question comes back
  // (a refused folder). The page forgets lastFolder after a reload.
  useEffect(() => {
    if (question.start !== lastStart) { lastFolder = ''; lastStart = question.start; }
    open(lastFolder || question.start || '');
  }, []);
  const choose = (path) => answer(path);
  const keep = () => { lastFolder = ''; answer(''); };
  return html`<div class="picker">
    <form onSubmit=${(e) => { e.preventDefault(); open(typed); }}>
      <label class="small muted" for="folder-path" style=${{ flexBasis: '100%' }}>${tr('Folder')}</label>
      <input id="folder-path" type="text" value=${typed} spellcheck="false" onInput=${(e) => setTyped(e.target.value)} />
      <button class="btn" type="submit" disabled=${sending}><${Icon} name="right" /> ${tr('Go')}</button>
    </form>
    ${error && html`<p class="line k-error"><span class="mark">✗</span>${error}</p>`}
    ${listing && html`<div class="stack-tight">
      <div class="row">
        <button class="btn btn-small" disabled=${!listing.parent} onClick=${() => open(listing.parent)}><${Icon} name="up" size=${14} /> ${tr('Up')}</button>
        <button class="btn btn-small" onClick=${() => open(listing.pictures)}><${Icon} name="image" size=${14} /> ${tr('Pictures')}</button>
        <span class="small muted">${trn('{n} picture or video directly in this folder', '{n} pictures and videos directly in this folder', listing.mediaFiles)}</span>
      </div>
      <ul class="dirs">${listing.dirs.map((d) => html`<li key=${d.path}><button disabled=${sending} onClick=${() => open(d.path)}>
        <span class="row"><${Icon} name="folder" /> ${d.name}</span>${d.protected && html`<span class="small">${tr('not scanned')}</span>`}</button></li>`)}
        ${!listing.dirs.length && html`<li class="muted small" style=${{ padding: '9px 14px' }}>${tr('No subfolders.')}</li>`}</ul>
      ${listing.truncated && html`<p class="small muted">${tr('Only the first folders are listed; type a path to go further.')}</p>`}
      <div class="row">
        <button class="btn btn-primary" disabled=${sending || listing.protected} onClick=${() => choose(listing.path)}>
          <${Icon} name="search" /> ${tr('Scan this folder')}</button>
        ${listing.protected && html`<span class="small muted">${tr('The home folder, the folders above it and system folders are not scanned.')}</span>`}
        ${question.canCancel && html`<button class="btn" disabled=${sending} onClick=${keep}>${tr('Keep the current folder')}</button>`}
      </div>
    </div>`}
  </div>`;
}

// --- a group of pictures ----------------------------------------------------------
// One zoom level and centre for every picture of a group, so dragging or zooming
// one moves all of them and a change stands out. Kept while the same group is
// asked again (after "n", a mark, a declined deletion); the layout for every group.
const ZOOMS = [1, 2, 4, 8];
// Pictures (and the remux player) are off until asked for, then stay on for this page.
const prefs = { layout: 'side', outline: true, pictures: false };
let remembered = { key: '', view: null };

const clampView = ({ z, cx, cy }) => {
  const half = 0.5 / z;
  return { z, cx: Math.min(Math.max(cx, half), 1 - half), cy: Math.min(Math.max(cy, half), 1 - half) };
};
const previewSrc = (id, zoomed) => `/api/preview/${encodeURIComponent(id)}?size=${zoomed ? 'zoom' : 'screen'}`;

// The frame all pictures of a group are laid into: #0's, and wider where another one shows more,
// or what only that one shows would be out of sight. Gives their places in it (at), its shape and the spot.
function framed(group, ratio) {
  const places = group.images.map((image) => image.place || [0, 0, 1, 1]);
  const left = Math.min(...places.map((p) => p[0])), top = Math.min(...places.map((p) => p[1]));
  const width = Math.max(...places.map((p) => p[0] + p[2])) - left, height = Math.max(...places.map((p) => p[1] + p[3])) - top;
  const spot = group.spot && [(group.spot[0] - left) / width, (group.spot[1] - top) / height, group.spot[2] / Math.max(width, height)];
  return { ratio: ratio * width / height, spot,
    images: group.images.map((image, i) => ({ ...image,
      at: [(places[i][0] - left) / width, (places[i][1] - top) / height, places[i][2] / width, places[i][3] / height] })) };
}

// A picture in a box of the group's shape, showing the part the shared view says.
function Viewport({ image, view, aspect, spot, outline, onPan, onToggle, label }) {
  const box = useRef(null);
  const drag = useRef(null);
  const [failed, setFailed] = useState(false);
  const stage = {
    width: `${view.z * 100}%`, height: `${view.z * 100}%`,
    left: `${(0.5 - view.cx * view.z) * 100}%`, top: `${(0.5 - view.cy * view.z) * 100}%`,
  };
  const down = (e) => {
    if (!onPan || e.button !== 0) return;
    drag.current = { x: e.clientX, y: e.clientY, moved: false };
    e.currentTarget.setPointerCapture(e.pointerId);
  };
  const move = (e) => {
    const d = drag.current;
    if (!d || !box.current) return;
    const dx = e.clientX - d.x, dy = e.clientY - d.y;
    if (Math.abs(dx) + Math.abs(dy) > 3) d.moved = true;
    if (!d.moved) return;
    d.x = e.clientX; d.y = e.clientY;
    const rect = box.current.getBoundingClientRect();
    onPan(-dx / (rect.width * view.z), -dy / (rect.height * view.z));
  };
  const up = () => {
    const d = drag.current;
    drag.current = null;
    if (d && !d.moved && onToggle) onToggle();
  };
  return html`<div class=${'viewport' + (onPan ? ' pannable' : '')} ref=${box} style=${{ aspectRatio: String(aspect) }}
      onPointerDown=${down} onPointerMove=${move} onPointerUp=${up} onPointerCancel=${() => { drag.current = null; }}>
    ${!image.preview || failed
      ? html`<span class="no-picture">${image.preview ? tr('No preview: the file is gone or unreadable') : tr('No preview')}</span>`
      : html`<div class="stage" style=${stage}>
          <img style=${{ left: `${image.at[0] * 100}%`, top: `${image.at[1] * 100}%`,
            width: `${image.at[2] * 100}%`, height: `${image.at[3] * 100}%` }} src=${previewSrc(image.preview, view.z > 1.5)} alt=${label} draggable="false" onError=${() => setFailed(true)} />
          ${outline && spot && html`<span class="spot" style=${{ left: `${spot[0] * 100}%`, top: `${spot[1] * 100}%`,
            width: `${spot[2] * 100}%`, height: `${spot[2] * 100}%` }}></span>
            <span class="ring" style=${{ left: `${(spot[0] + spot[2] / 2) * 100}%`, top: `${(spot[1] + spot[2] / 2) * 100}%` }}></span>`}
        </div>`}
  </div>`;
}

// The cards' arrangement: as many columns as show the pictures largest while all of them are seen
// whole. Where that makes them too small, rows to scroll through, each picture whole by itself.
// *around*(columns): the height of a card without its picture.
const CARD_GAP = 14;
const NARROWEST_CARD = 220;       // its buttons need that
const SMALLEST_PICTURE = 200;     // its longer side
function arrange(count, ratio, width, height, around) {
  const most = Math.max(1, Math.min(count, Math.floor((width + CARD_GAP) / (NARROWEST_CARD + CARD_GAP))));
  const columnWidth = (columns) => (width - CARD_GAP * (columns - 1)) / columns;
  let best = { columns: 1, high: 0 };
  for (let columns = 1; columns <= most; columns++) {
    const rows = Math.ceil(count / columns);
    const high = Math.min(columnWidth(columns) / ratio, (height - CARD_GAP * (rows - 1)) / rows - around(columns));
    if (high > best.high) best = { columns, high };
  }
  const whole = Math.max(best.high, best.high * ratio) >= Math.min(SMALLEST_PICTURE, width);
  if (!whole) {
    const columns = Math.max(1, Math.min(most, Math.floor((width + CARD_GAP) / (300 + CARD_GAP))));
    best = { columns, high: Math.min(columnWidth(columns) / ratio, Math.max(SMALLEST_PICTURE, height - around(columns))) };
  }
  return { columns: best.columns, high: Math.floor(best.high) };
}

// The arrangement for the room the window leaves *count* pictures, kept up to date: [ref of their box, arrangement].
// *of*: what else changes the box.
function useArranged(count, ratio, of) {
  const box = useRef(null);
  const [arranged, setArranged] = useState({ columns: 1, high: SMALLEST_PICTURE });
  useEffect(() => {
    const element = box.current;
    if (!element) return undefined;
    // Narrower cards are higher (their texts wrap), which can ask for wider ones again: what was
    // measured for a number of columns stays within one window size, so this comes to an end.
    let size = '';
    let measured = [];
    // Not measured yet: as high as narrower cards, or else as the highest.
    const around = (columns) => measured[columns] ?? measured.slice(columns).find((high) => high) ?? Math.max(0, ...measured.filter(Boolean));
    const measure = () => {
      const style = getComputedStyle(element);
      const top = element.getBoundingClientRect().top + parseFloat(style.paddingTop) - element.closest('.question').getBoundingClientRect().top;
      const height = innerHeight - document.querySelector('.top').offsetHeight - top - 16;
      // With its scrollbar, or that would come and go.
      const width = element.offsetWidth - parseFloat(style.paddingLeft) - parseFloat(style.paddingRight);
      const now = `${width} ${height}`;
      if (now !== size) { size = now; measured = []; }
      const cards = element.querySelector('.cards');
      const columns = cards ? getComputedStyle(cards).gridTemplateColumns.split(' ').length : 1;
      for (const card of element.querySelectorAll('.card')) {
        const others = [...card.children].filter((part) => !part.classList.contains('viewport'));
        measured[columns] = Math.max(measured[columns] || 0, others.reduce((sum, part) => sum + part.offsetHeight, 0));
      }
      const next = arrange(count, ratio, width, height, around);
      setArranged((old) => (Object.keys(next).every((k) => old[k] === next[k]) ? old : next));
    };
    const sizes = new ResizeObserver(measure);
    sizes.observe(element);
    for (const part of element.querySelectorAll('.card > :not(.viewport)')) sizes.observe(part);
    addEventListener('resize', measure);
    return () => { sizes.disconnect(); removeEventListener('resize', measure); };
  }, [count, ratio, ...of]);
  return [box, arranged];
}

const KEEP_THIS = tr('Keep this file and remove the others (Key: Enter)');

function GroupScreen({ question, answer, sending, covered }) {
  const q = question;
  const g = q.group;
  const decision = q.screen === 'DecisionScreen';
  const keepIndex = decision ? 0 : g.kept || 0;
  const key = g.images.map((i) => i.name).join('\n');
  const [view, setView] = useState(remembered.key === key && remembered.view ? remembered.view : { z: 1, cx: 0.5, cy: 0.5 });
  const [layout, setLayout] = useState(prefs.layout);
  const [outline, setOutline] = useState(prefs.outline);
  const [pictures, setPictures] = useState(prefs.pictures);
  const others = g.images.map((_, i) => i).filter((i) => i !== keepIndex);
  const [flipOther, setFlipOther] = useState(others.reduce((a, i) => ((g.images[i].diff ?? -1) > (g.images[a].diff ?? -1) ? i : a), others[0]));
  const [flipShowOther, setFlipShowOther] = useState(false);
  useEffect(() => { remembered = { key, view }; }, [view]);

  const first = g.images[0];
  const { ratio, spot, images } = framed(g, first.width && first.height ? first.width / first.height : 4 / 3);
  const [box, arranged] = useArranged(layout === 'side' ? g.images.length : 1, ratio, [pictures, layout, key]);
  const zoomTo = (z) => setView((v) => clampView({ ...v, z }));
  const pan = (dx, dy) => setView((v) => clampView({ ...v, cx: v.cx + dx, cy: v.cy + dy }));
  const toSpot = () => spot && setView(clampView({ z: 4, cx: spot[0] + spot[2] / 2, cy: spot[1] + spot[2] / 2 }));
  const chooseLayout = (l) => { prefs.layout = l; setLayout(l); };
  const toggleOutline = () => { prefs.outline = !outline; setOutline(!outline); };
  const togglePictures = () => { prefs.pictures = !pictures; setPictures(!pictures); };
  const flip = () => setFlipShowOther((v) => !v);
  // View buttons give the focus back, so Enter keeps answering the flow as in the terminal.
  const view_ = (fn) => (e) => { fn(); e.currentTarget.blur(); };
  // These show something new in the pictures, which can be above what the window shows.
  const look_ = (fn) => (e) => { view_(fn)(e); e.currentTarget.closest('.question').scrollIntoView(); };

  // Keys of the view, besides the flow's own: Space flips, + and - zoom.
  const keys = useRef(null);
  const side = useRef(null);
  // In a wide window the page has nothing to scroll: the keys for that go to the column that has.
  const scroll = (e) => {
    const column = [box.current, side.current].find((c) => c && c.scrollHeight > c.clientHeight + 1);
    if (!column || e.target !== document.body) return;
    const page = column.clientHeight * 0.9, before = column.scrollTop;
    const by = { PageDown: page, PageUp: -page, ArrowDown: 40, ArrowUp: -40, End: column.scrollHeight, Home: -column.scrollHeight }[e.key];
    if (by) column.scrollTop += by;
    if (column.scrollTop !== before) e.preventDefault();
  };
  keys.current = (e) => {
    if (e.ctrlKey || e.metaKey || e.altKey || ['INPUT', 'TEXTAREA'].includes(e.target.tagName) || takesEnter(e.target)) return;
    if (!pictures || covered) return;
    if (e.key === ' ' && layout === 'flip') { e.preventDefault(); flip(); }
    else if (e.key === '+') zoomTo(ZOOMS[Math.min(ZOOMS.indexOf(view.z) + 1, ZOOMS.length - 1)] || 2);
    else if (e.key === '-') zoomTo(ZOOMS[Math.max(ZOOMS.indexOf(view.z) - 1, 0)] || 1);
    else scroll(e);
  };
  useEffect(() => {
    const handler = (e) => keys.current(e);
    addEventListener('keydown', handler);
    return () => removeEventListener('keydown', handler);
  }, []);

  const badgeOf = (i) => (decision ? (i === keepIndex ? BADGES.keep : BADGES.remove)
    : g.status === 'done' && i !== keepIndex ? BADGES.gone : BADGES.kept);
  const diffText = (image) => (image.diff === null ? tr('kept') : tr('diff {value}', { value: image.diff }));
  const hot = (image) => image.diff !== null && image.diff > g.borderlineAbove;

  const cell = winners(g, keepIndex);
  const details = (image, i) => html`<div class=${cell(i, 'file', 'file')}>${image.name}</div>
    <div class="small muted"><span class=${cell(i, 'format')}>${image.format}</span> · <span class=${cell(i, 'type')}>${TYPES[image.type]}</span>${' · '}
      <span class=${cell(i, 'resolution')}>${image.width}×${image.height}</span> · ${image.size}${
      image.bpp === null ? '' : html` · <span class=${cell(i, 'bpp')}>${decimal(image.bpp, 2)} ${tr('BPP')}</span>`}</div>
    ${image.place && html`<div class="small">${partText(image)}</div>`}`;
  const card = (image, i) => {
    const [text, cls] = badgeOf(i);
    return html`<article class=${'card' + (i === keepIndex ? ' keep' : '')} key=${image.name}>
      <div class="card-head"><span class="mono"><b>#${i}</b></span><span class=${'badge ' + cls}>${text}</span>
        ${decision && i === 0 && html`<span class="small muted">${tr('recommended')}</span>`}
        ${image.diff !== null && html`<span class=${'mono small push' + (hot(image) ? ' diff-hot' : '')}>${diffText(image)}</span>`}</div>
      <${Viewport} image=${image} view=${view} aspect=${ratio} spot=${spot} outline=${outline} onPan=${pan} label=${image.name} />
      <div class="card-body">
        ${details(image, i)}
      </div>
      <div class="row card-actions">${choices(i)}<${FileActions} id=${image.file} noOpen=${true} /></div>
    </article>`;
  };
  // Keeping a file, and marking one as no duplicate: on its card, in its table row and in the flip view.
  // The recommended file (#0) is kept with Enter; its border marks it. A dry run's decided group
  // (it offers "u") changes with another file's Keep, so it needs no Undo button.
  const changeable = !decision && q.keys.includes('u');
  const keepButton = (i) => {
    if (changeable && i === keepIndex) return html`<button class="btn btn-primary btn-small" disabled><${Icon} name="check" size=${14} /> ${tr('Kept')}</button>`;
    return (decision || changeable) && html`<button class="btn btn-primary btn-small" disabled=${sending}
      title=${decision && i === 0 ? KEEP_THIS
        : changeable ? tr('Keep this file instead: the decision changes (Key: {key})', { key: i })
          : tr('Keep this file instead (Key: {key})', { key: i })}
      onClick=${() => answer(decision && i === 0 ? '' : String(i))}><${Icon} name="check" size=${14} /> ${tr('Keep')}${decision && i === 0 ? html` <${Key} k="" />` : ''}</button>`;
  };
  const choices = (i) => html`${keepButton(i)}${decision && i > 0 && q.keys.includes('i' + i) && html`<button
    class="btn btn-small" disabled=${sending} title=${keyTitle('i' + i)} onClick=${() => answer('i' + i)}><${Icon} name="x" size=${14} /> ${tr('Not a duplicate')}</button>`}`;
  const tableActions = (i, opener) => html`${choices(i)}<${FileActions} id=${g.images[i].file} ...${opener} />`;

  const shown = flipShowOther ? flipOther : keepIndex;
  const why = html`<${Why} group=${g} keepIndex=${keepIndex} decided=${!decision && g.status === 'done'} />`;
  const toolbar = html`<div class="toolbar">
      <label class="small switch-inline"><input class="switch" type="checkbox" checked=${pictures} onChange=${look_(togglePictures)} />
        ${tr('Show pictures')}</label>
      ${pictures && html`<div class="segmented" role="group" aria-label=${tr('Layout')}>
        <button aria-pressed=${layout === 'side'} class=${layout === 'side' ? 'on' : ''} onClick=${look_(() => chooseLayout('side'))}>${tr('Side by side')}</button>
        <button aria-pressed=${layout === 'flip'} class=${layout === 'flip' ? 'on' : ''} onClick=${look_(() => chooseLayout('flip'))}>${tr('Flip between two')}</button>
      </div>
      <div class="row" role="group" aria-label=${tr('Zoom, all pictures together')}>
        <span class="small muted">${tr('Zoom')}</span>
        ${ZOOMS.map((z) => html`<button key=${z} class=${'zoom' + (view.z === z ? ' on' : '')} aria-pressed=${view.z === z}
          onClick=${view_(() => zoomTo(z))}>${z === 1 ? tr('Fit') : `${z}×`}</button>`)}
      </div>
      ${spot && html`<button class="btn btn-small" onClick=${look_(toSpot)}><${Icon} name="search" size=${14} /> ${tr('Go to the most different square')}</button>`}
      ${spot && html`<label class="small switch-inline"><input class="switch" type="checkbox" checked=${outline} onChange=${view_(toggleOutline)} /> ${tr('Outline it')}</label>`}
      <span class="small muted push">${layout === 'flip' ? tr('Drag to move · + and - zoom · Space flips') : tr('Drag to move · + and - zoom')}</span>`}
    </div>`;
  // With pictures, the cards have what the table has, and in a wide window the rest is beside them (style.css).
  return html`<div class=${'group' + (pictures ? ' pictured' : '')}
      style=${{ '--columns': arranged.columns, '--high': `${arranged.high}px`, '--ratio': ratio }}>
    <div class="group-about">
      <nav class="crumbs" aria-label=${tr('Where you are')}>
        ${q.keys.includes('t') && html`<button class="btn btn-small" disabled=${sending} title=${keyTitle('t')}
          onClick=${() => answer('t')}><${Icon} name="left" size=${14} /> ${tr('Groups overview')}</button>`}
        ${q.place && q.place[1] < q.total ? html`<b>${tr('Group {number} of {total} to decide', { number: q.place[0], total: q.place[1] })}</b>
            <span class="small muted">${tr('no. {number} in the overview', { number: q.number })}</span>`
          : html`<b>${tr('Group {number} of {total}', { number: q.number, total: q.total })}</b>`}</nav>
      <div class="row"><${Verdict} borderline=${g.borderline} why=${g.why} />
        <span class="muted">${tr('worst difference {worst} of {limit} allowed (0 = pixel-identical)',
          { worst: html`<b class="mono">${g.worst}</b>`, limit: g.limit })}</span>
        ${g.status === 'skipped' && decision && html`<span class="badge b-borderline">${tr('Skipped earlier')}</span>`}</div>
    </div>
    ${!pictures && html`${why}${toolbar}<${VisualTable} group=${g} keepIndex=${keepIndex} done=${!decision && g.status === 'done'}
      actions=${tableActions} />`}
    ${pictures && html`<div class="group-pictures" ref=${box}>${layout === 'side'
      ? html`<div class="cards">${images.map(card)}</div>`
      : html`<div class="flip"><${Viewport} image=${images[shown]} view=${view} aspect=${ratio} spot=${spot} outline=${outline}
          onPan=${pan} onToggle=${flip} label=${g.images[shown].name} /></div>`}</div>`}
    <div class="group-side stack" ref=${side}>
      ${pictures && why}
      ${pictures && layout === 'flip' && html`<div class="stack-tight">
        <span class="small muted">${tr('Showing')}</span>
        <div class="row"><b class="mono">#${shown}</b><span class=${'badge ' + badgeOf(shown)[1]}>${badgeOf(shown)[0]}</span>
          <span class=${'mono small' + (hot(g.images[shown]) ? ' diff-hot' : '')}>${diffText(g.images[shown])}</span></div>
        ${details(g.images[shown], shown)}
        <p class="small muted">${tr('Click the picture (or press Space) to switch between #{number} and the one chosen here.', { number: keepIndex })}</p>
        <div class="row">${others.map((i) => html`<button key=${i} class=${'zoom' + (i === flipOther ? ' on' : '')}
          onClick=${view_(() => { setFlipOther(i); setFlipShowOther(true); })}>#${i}</button>`)}</div>
        <div class="row">${choices(shown)}<${FileActions} key=${shown} id=${g.images[shown].file} noOpen=${true} /></div>
      </div>`}
      ${q.note && html`<p class="line">${q.note}</p>`}
      ${decision ? html`<${EnterHint} question=${q} />` : html`<${Primary} question=${q} answer=${answer} sending=${sending} />`}
      <${Menu} question=${q} answer=${answer} sending=${sending}
        skip=${(k) => /^\d+(-\d+)?$/.test(k) || /^i\d+-i\d+$/.test(k) || (changeable && k === 'u') || k === 't'} />
      ${pictures && toolbar}
      ${pictures && spot && html`<section class="strip" aria-label=${tr('Where they differ most')}>
        <div class="row"><h3>${tr('Where they differ most')}</h3>
          <span class="small muted">${tr('The square with the largest difference, enlarged, from each picture')}</span></div>
        <div class="row strip-row">${images.map((image, i) => html`<figure key=${image.name}>
          <${Viewport} image=${image} aspect=${ratio} spot=${spot} outline=${true} label=${tr('Detail of {name}', { name: image.name })}
            view=${clampView({ z: Math.min(16, 1 / (spot[2] * 5)), cx: spot[0] + spot[2] / 2, cy: spot[1] + spot[2] / 2 })} />
          <figcaption class="mono small">#${i} · ${diffText(image)}</figcaption></figure>`)}</div>
      </section>`}
    </div>
  </div>`;
}

// A video as the browser can play it; one that it can't (HEVC in MPEG-TS, ...) says so.
function Player({ file, hint = tr('The details below still show what the file holds.') }) {
  const [failed, setFailed] = useState(false);
  if (!file.media) return null;
  return failed
    ? html`<div class="player no-play"><b>${tr("This browser can't play {name}", { name: file.name })}</b>
        <span class="small">${file.streams ? `${file.streams}. ` : ''}${hint}</span></div>`
    : html`<video class="player" key=${file.media} controls preload="metadata" src=${`/api/media/${encodeURIComponent(file.media)}`}
        onError=${() => setFailed(true)}></video>`;
}

const TRACK_BADGE = { reordered: tr('Track order'), differ: tr('Tracks differ'), playback: tr('Plays differently') };
const TRACK_TEXT = {
  same: tr('The video and every other track are identical.'),
  covered: tr('The video is identical, and #0 holds every track of the others in their order.'),
  reordered: tr('The video is identical and so are the other tracks, but in another order: a player starts with another language or sound.'),
  playback: tr('The video is identical, and #0 holds every track of the others, but the files play differently: the picture turned, the sound earlier or later, or another sound track to start with. The details of each file say which.'),
  differ: tr('The video is identical; the files differ in their other tracks (sound, subtitles, ...).'),
};

// Remuxed videos, and identical files in different folders: of those, one is enough to look at.
function RemuxView({ question, answer, sending }) {
  const q = question;
  const g = q.group;
  const exact = g.kind === 'exact';
  const video = !exact || g.files[0].video;
  const [playing, setPlaying] = useState(0);
  const [player, setPlayer] = useState(prefs.pictures);
  const togglePlayer = (e) => {
    prefs.pictures = !player; setPlayer(!player); e.currentTarget.blur();
    e.currentTarget.closest('.question').scrollIntoView();
  };
  return html`<div class="stack">
    <div class="row"><span class="mono">[${q.number}/${q.total}]</span>${exact
      ? html`<span class="badge b-notdup">${tr('Identical')}</span>` : html`<span class="badge b-keep">${tr('Remux')}</span>`}
      ${g.ask && html`<span class="badge b-borderline">${WHY_ASKED.folders}</span>`}
      ${TRACK_BADGE[g.tracks] && html`<span class="badge b-borderline">${TRACK_BADGE[g.tracks]}</span>`}
      ${g.tracks === 'covered' && html`<span class="badge b-ok">${tr('Covering copy')}</span>`}</div>
    <p class="muted">${exact ? tr('The files are identical, byte for byte. They are in different folders, perhaps on purpose.')
      : TRACK_TEXT[g.tracks] || TRACK_TEXT.differ}</p>
    ${g.tracks === 'differ' && html`<p class="note note-warn">${tr('No file contains all tracks of the others: removing them loses a track (other sound, language or subtitles).')}</p>`}
    <label class="small switch-inline"><input class="switch" type="checkbox" checked=${player} onChange=${togglePlayer} /> ${video ? tr('Show the player') : tr('Show pictures')}</label>
    <div class=${'remux' + (player ? '' : ' no-player')}>
      ${player && html`<div class="remux-player stack-tight">
        ${!exact && html`<div class="row" role="group" aria-label=${tr('File to play')}>${g.files.map((f, i) => html`<button key=${i}
          class=${'zoom' + (i === playing ? ' on' : '')} aria-pressed=${i === playing}
          onClick=${(e) => { setPlaying(i); e.currentTarget.blur(); }}>#${i} ${f.name}</button>`)}</div>`}
        ${video ? html`<${Player} key=${playing} file=${g.files[playing]} />`
          : html`<${InlinePicture} image=${{ name: g.files[0].name, preview: g.files[0].file, file: g.files[0].file }} />`}
      </div>`}
      <div class="remux-side stack"><div class="remux-files stack-tight">${g.files.map((f, i) => html`<article key=${i} class=${'card' + (i === 0 ? ' keep' : '')}>
        <div class="card-head"><b class="mono">#${i}</b><span class=${'badge ' + (i === 0 ? BADGES.keep : BADGES.remove)[1]}>${(i === 0 ? BADGES.keep : BADGES.remove)[0]}</span>
          ${i === 0 && html`<span class="small muted">${tr('recommended')}</span>`}<span class="mono small push">${f.size}</span></div>
        <div class="card-body"><div class="file">${f.name}</div><div class="small muted">${f.streams}</div></div>
        <div class="row card-actions"><button class="btn btn-primary btn-small" disabled=${sending}
          title=${i === 0 ? KEEP_THIS : tr('Keep this file instead (Key: {key})', { key: i })}
          onClick=${() => answer(i === 0 ? '' : String(i))}><${Icon} name="check" size=${14} /> ${tr('Keep')}${i === 0 ? html` <${Key} k="" />` : ''}</button>
          <${FileActions} id=${f.file} video=${video} /></div>
      </article>`)}</div>
        <${EnterHint} question=${q} />
        <${Menu} question=${q} answer=${answer} sending=${sending} skip=${(k) => /^\d+(-\d+)?$/.test(k)} /></div>
    </div>
  </div>`;
}

// A small picture of a group's kept file in the overview.
function Thumb({ id, label }) {
  const [failed, setFailed] = useState(false);
  return !id || failed ? html`<span class="thumb no-thumb">${tr('no preview')}</span>`
    : html`<img class="thumb" src=${`/api/preview/${encodeURIComponent(id)}?size=thumb`} alt=${label} loading="lazy"
        onError=${() => setFailed(true)} />`;
}

function Overview({ question, answer, sending }) {
  const q = question;
  const [filter, setFilter] = useState('all');
  const [pictures, setPictures] = useState(prefs.pictures);
  const open = (g) => g.status === 'pending' || g.status === 'skipped';
  // Pending, but nobody is asked about them: no work for the reader.
  const unasked = q.groups.filter((g) => g.unasked).length;
  const filters = { all: () => true, open: (g) => open(g) && !g.unasked, unasked: (g) => g.unasked, decided: (g) => !open(g) };
  const shown = q.groups.filter(filters[filter === 'unasked' && !unasked ? 'all' : filter]);
  const count = (st) => q.groups.filter((g) => g.status === st).length;
  return html`<div class="stack">
    <div class="row overview-bar"><${Primary} question=${q} answer=${answer} sending=${sending} />
      <span>${[tr('{n} decided', { n: count('done') }), tr('{n} skipped', { n: count('skipped') }),
        tr('{n} not duplicates', { n: count('ignored') }), tr('{n} to decide', { n: count('pending') - unasked }),
        ...(unasked ? [tr('{n} without asking', { n: unasked })] : [])].join(' · ')}</span></div>
    <div class="row overview-tools">
      <${Menu} question=${q} answer=${answer} sending=${sending} skip=${(k) => /^\d+-\d+$/.test(k)} />
      <label class="small switch-inline push"><input class="switch" type="checkbox" checked=${pictures}
        onChange=${(e) => { prefs.pictures = !pictures; setPictures(!pictures); e.currentTarget.blur(); }} /> ${tr('Show pictures')}</label>
      <div class="segmented" role="group" aria-label=${tr('Show')}>${[['all', tr('All')], ['open', tr('To decide')],
        ...(unasked ? [['unasked', tr('Without asking')]] : []), ['decided', tr('Decided')]].map(([id, label]) =>
        html`<button key=${id} class=${filter === id ? 'on' : ''} aria-pressed=${filter === id}
          onClick=${(e) => { setFilter(id); e.currentTarget.blur(); }}>${label}</button>`)}</div>
    </div>
    <ul class=${pictures ? 'grid' : 'grid list'}>${shown.map((g) => {
      const [text, cls] = g.unasked ? [tr('Without asking'), 'b-plain'] : STATUS[g.status] || STATUS.pending;
      return html`<li key=${g.key}><button class=${'tile-button' + (String(q.current + 1) === g.key ? ' current' : '')
        + (open(g) ? '' : ' closed')} disabled=${sending} title=${tr('Open this group')} onClick=${() => answer(g.key)}>
        ${pictures && html`<${Thumb} id=${g.preview} label=${g.keeper} />`}
        <span class="row"><b class="mono">${g.key}</b><span class=${'badge ' + cls}>${text}</span>
          ${String(q.current + 1) === g.key && html`<span class="badge b-keep">${tr('Current')}</span>`}</span>
        <span class="file">${g.keeper}</span>
        <span class=${'small ' + (g.borderline ? 'diff-hot' : 'muted')}>${trn('{n} image', '{n} images', g.count)} · ${tr('worst {worst}/{limit}', { worst: g.worst, limit: g.limit })}${
          g.borderline ? ` · ${WHY_ASKED[g.why] || BORDERLINE}` : ''}</span>
      </button><div class="tile-actions"><${FileActions} id=${g.file} /></div></li>`;
    })}</ul>
  </div>`;
}

// Screens that come back changed after most answers: shown until their next state arrives,
// or until the flow shows that it does something else (WORK).
const FORMS = ['StartScreen', 'FolderScreen'];
const isForm = (question) => !!question && FORMS.includes(question.screen);
const WORK = ['banner', 'progress', 'tool', 'summary'];
// Where a server's page has nothing to stop: no run is going, and their own buttons lead on.
const RESTING = [...FORMS, 'EndScreen', 'AfterDryRunScreen'];
// Screens that are a page of their own; what is left is a short question, in a card.
const PAGES = [...FORMS, 'DecisionScreen', 'HandledScreen', 'OverviewScreen', 'RemuxScreen'];

// Screens with pictures or videos: they use the window's whole width (texts and the log stay a column)
// and open at their start, as what they show comes first and their choices follow.
const VIEWS = ['DecisionScreen', 'HandledScreen', 'OverviewScreen', 'RemuxScreen'];

// Questions that come once everything is read and compared.
const ANALYSED = ['FoundScreen', 'DecisionScreen', 'HandledScreen', 'OverviewScreen'];

const TITLES = {
  StartScreen: tr('Settings'), FolderScreen: tr('Choose folders to scan'), DecisionScreen: tr('Duplicate group'),
  HandledScreen: tr('Duplicate group'), FoundScreen: tr('Duplicate groups found'), OverviewScreen: tr('Duplicate groups overview'),
  RemuxScreen: tr('Remuxed videos'), EndScreen: tr('What next?'), AfterDryRunScreen: tr('Dry run finished'),
};

// What Enter works by itself while it has the focus: it must not answer the question too.
const takesEnter = (element) => ['BUTTON', 'A', 'SUMMARY'].includes(element.tagName);

// *covered*: the Trash view is shown instead; the question waits, and takes no keys.
function Question({ question, onAnswer, stale = false, covered = false }) {
  const [sent, setSent] = useState(0);
  // One answer per question: a second click while the first is on its way
  // (a double click) must never decide twice.
  const busy = useRef(0);
  const form = isForm(question);
  const answer = async (value) => {
    if (busy.current === question.id) return;
    busy.current = question.id;
    setSent(question.id);
    // A form stays in place: its button must not keep the focus, or Enter presses it again.
    if (form && document.activeElement) document.activeElement.blur();
    if (!await onAnswer(question.id, value)) { busy.current = 0; setSent(0); }
  };
  // A form looks the same while an answer is on its way; if that takes longer, it is stale.
  const sending = stale || (!form && sent === question.id);

  // The terminal's keys: a single-letter key of the screen, y/n, Enter.
  const keys = useRef(null);
  keys.current = (e) => {
    // A held key repeats: it would answer the next questions too, unseen.
    if (stale || covered || e.repeat || e.ctrlKey || e.metaKey || e.altKey || ['INPUT', 'TEXTAREA'].includes(e.target.tagName)) return;
    if (question.kind === 'screen') {
      const key = e.key === 'Enter' ? '' : e.key.toLowerCase();
      if ((key.length === 1 || key === '') && question.keys.includes(key) && !(key === '' && takesEnter(e.target))) {
        e.preventDefault();
        answer(key);
      }
    } else if (question.kind === 'confirm') {
      if (e.key === 'y') answer(true);
      else if (e.key === 'n') answer(false);
      else if (e.key === 'Enter' && !takesEnter(e.target)) { e.preventDefault(); answer(question.default); }
    }
  };
  useEffect(() => {
    const handler = (e) => keys.current(e);
    addEventListener('keydown', handler);
    return () => removeEventListener('keydown', handler);
  }, []);

  const props = { question, answer, sending, covered };
  let title = question.prompt;
  let body;
  if (question.kind === 'confirm') {
    const danger = question.tone === 'danger';
    body = html`<div class="row">
      <button class=${'btn ' + (question.default ? 'btn-primary' : '')} disabled=${sending} title=${keyTitle('y')} onClick=${() => answer(true)}>
        <${Icon} name=${danger ? 'trash' : 'check'} /><${Label} text=${danger ? tr('Yes, delete') : tr('Yes')} k="y" />${question.default ? html` <${Key} k="" />` : ''}</button>
      <button class=${'btn ' + (!question.default ? 'btn-primary' : '')} disabled=${sending} title=${keyTitle('n')} onClick=${() => answer(false)}>
        <${Icon} name="x" /><${Label} text=${tr('No')} k="n" />${!question.default ? html` <${Key} k="" />` : ''}</button></div>`;
  } else if (question.kind === 'path') {
    title = tr('Choose the picture folder');
    body = html`<${FolderPicker} ...${props} />`;
  } else {
    title = question.group?.kind === 'exact' ? tr('Identical files') : TITLES[question.screen] || question.prompt;
    const view = {
      StartScreen: StartForm, FolderScreen: FolderTree, DecisionScreen: GroupScreen, HandledScreen: GroupScreen,
      RemuxScreen: RemuxView, OverviewScreen: Overview,
    }[question.screen];
    body = view ? html`<${view} ...${props} />`
      : html`<div class="stack"><${Primary} ...${props} /><${Menu} ...${props} /></div>`;
    if (question.screen === 'FoundScreen') {
      const { clear, borderline, files, mode } = question;
      body = html`<div class="stack">
        <p class="row"><${Verdict} borderline=${false} /> ${tr('{groups}: {files} without asking', {
          groups: trn('{n} group', '{n} groups', clear), files: trn('{n} file removed', '{n} files removed', files) })} <${Mode} mode=${mode} /></p>
        ${borderline > 0 && html`<p class="row"><${Verdict} borderline=${true} /> ${
          trn('{n} group: you are asked about it', '{n} groups: you are asked about each', borderline)}</p>`}
        ${body}</div>`;
    }
    if (question.screen === 'AfterDryRunScreen') {
      body = html`<div class="stack"><p>${tr('The groups found are kept, so continuing needs no rescan. Real runs use the delete mode {mode} from your config.',
        { mode: html`<${Mode} mode=${question.realMode} />` })}</p>${body}</div>`;
    }
  }
  const page = question.kind === 'path' || PAGES.includes(question.screen);
  return html`<section class=${'question' + (page ? '' : ' boxed') + (form || question.kind === 'path' ? ' form' : '')
    + (VIEWS.includes(question.screen) ? ' from-start' : '') + (question.tone === 'danger' ? ' danger' : '') + (stale || (form && sent === question.id) ? ' stale' : '')} aria-live="polite" aria-busy=${stale} data-id=${question.id}>
    <h2 class="prompt">${title}</h2>${body}</section>`;
}

// A newer keepbest, in one line under the top bar: the command, and with pipx a
// button that installs it; then keepbest starts again on the same address and
// this page loads itself again.
function UpdateNotice({ update, onError }) {
  const [hidden, setHidden] = useState(false);
  const [sending, setSending] = useState(false);
  if (!update || (hidden && update.state === 'available')) return null;
  const { version, state } = update;
  const install = async () => {
    setSending(true);
    try { await api('/update', {}); } catch (err) { onError(err.message); }
    setSending(false);
  };
  if (state === 'installing' || state === 'restarting') {
    return html`<div class="update row" role="status"><span class="spinner" aria-hidden="true"></span>
      ${state === 'installing'
        ? tr('Installing keepbest {version}; this takes a minute or two, then keepbest starts again.', { version })
        : tr('keepbest {version} is installed and starts again…', { version })}</div>`;
  }
  if (state === 'installed') {
    return html`<div class="update" role="status">${tr('keepbest {version} is installed. Start keepbest again to use it.', { version })}</div>`;
  }
  const failed = state === 'failed';
  const where = tr('Possible on the start screen, the end screen or the folder question, not during a run');
  return html`<div class="update stack-tight" role="status">
    <div class="row">
      ${failed
        ? html`<span class="k-error">${tr("The update to keepbest {version} didn't work (exit code {code}).", { version, code: update.code })}</span>`
        : html`<span><b>${tr('keepbest {version} is available', { version })}</b> <span class="muted">${tr('(this is {version})', { version: update.current })}</span></span>`}
      ${update.installable && html`<button class="btn btn-small" disabled=${!update.ready || sending}
        title=${update.ready ? tr('Install it with pipx, then keepbest starts again here') : where}
        onClick=${install}><${Icon} name="down" size=${14} /> ${failed ? tr('Try again') : tr('Update')}</button>`}
      <a class="small" href=${update.notes} target="_blank" rel="noopener noreferrer">${tr("What's new")} <${Icon} name="link" size=${13} /></a>
      ${!failed && html`<button class="btn btn-small" onClick=${() => setHidden(true)}>${tr('Not now')}</button>`}
      ${update.installable && !update.ready && html`<span class="small muted">${tr('Update: on the start or end screen')}</span>`}
    </div>
    ${failed && html`<pre class="update-command mono">${update.output}</pre>
      <p class="small muted">${tr("All of pipx's output is in update.log in keepbest's state folder.")}</p>`}
    <details class="small" open=${failed}>
      <summary>${update.installable ? tr('The command, to run it in a terminal') : tr('How to update')}</summary>
      <pre class="update-command mono">${update.command}</pre>
    </details>
  </div>`;
}

function App() {
  const [events, setEvents] = useState([]);
  const [question, setQuestion] = useState(null);
  const [finished, setFinished] = useState(null);
  const [stopping, setStopping] = useState(false);  // Quit (Stop on a server) was pressed, the running work ends
  const [error, setError] = useState('');
  const [closed, setClosed] = useState(false);
  const [folder, setFolder] = useState('');
  const [update, setUpdate] = useState(null);
  const [server, setServer] = useState(null);      // server mode: {logout, trash}
  const [trashing, setTrashing] = useState(false);
  const stick = useRef(true);
  const lastHeight = useRef(0);
  const ownScroll = useRef(false);
  const top = useRef(null);         // the header bar
  const opened = useRef(null);      // the question last shown from its start
  const atStart = useRef(false);    // it is still there
  const behind = useRef(null);      // where the page was when the Trash view covered it
  // A form (settings, folders) stays in place while its next state is worked out
  // (counting files), instead of vanishing and coming back. Only what keepbest
  // shows ends that: its next question, or the start of its work.
  const held = useRef(null);
  const changing = useRef(false);   // the last answer changed something on the form
  // Server mode: keepbest ends after Start again (it stopped on an error) and is started again;
  // meanwhile the proxy answers 502, which is the restart, not an error.
  const leaving = useRef(false);

  useEffect(() => {
    let alive = !closed;   // a closed page stays closed when the next keepbest answers on its address
    if (!alive) return undefined;
    let rev = 0;
    let worked = false;    // keepbest has worked since the page last waited for the reader
    let boot = null;
    let restarting = false;
    let downSince = 0;   // when a server that ended stopped answering (0: it answers)
    (async () => {
      while (alive) {
        try {
          // Updated: the old keepbest goes away, the new one answers on the same address.
          const state = await api(`/state?since=${restarting ? 0 : rev}`);
          if (boot && state.boot !== boot) { location.reload(); return; }
          boot = state.boot;
          const first = !rev;
          rev = state.rev;
          restarting = !!state.update && state.update.state === 'restarting';
          setUpdate(state.update);
          SERVER = state.server;
          setServer(state.server);
          if (restarting) { await new Promise((r) => setTimeout(r, 300)); continue; }
          // media-optimizer's page takes the tab: go there once; coming back,
          // the same run is not followed again (without sessionStorage, never
          // automatically, so it can't send the tab back and forth).
          for (const e of state.events) {
            if (e.kind !== 'tool' || !e.handoff || !e.url || !e.running) continue;
            const key = `keepbest-handoff-${boot}-${e.id}`;
            let seen = true;
            try { seen = sessionStorage.getItem(key) === '1'; sessionStorage.setItem(key, '1'); } catch (err) { seen = true; }
            if (!seen) { location.href = e.url; return; }
          }
          setEvents((list) => {
            // A server forgets a run when the next one starts.
            const old = list.findIndex((e) => e) < state.firstEvent && list.length > 0;
            if (!state.events.length && !old) return list;
            const next = list.slice();
            if (old) next.fill(undefined, 0, state.firstEvent);
            for (const e of state.events) next[e.id] = e;
            return next;
          });
          if (isForm(state.question)) held.current = state.question;
          // A yes/no question a change led to ("Also switch the folders below?") is asked over the form.
          else if (state.question ? state.question.kind !== 'confirm' || !changing.current
            : state.finished !== null || state.events.some((e) => WORK.includes(e.kind))) held.current = null;
          setQuestion(state.question);
          if (state.question && state.question.screen === 'StartScreen') setFolder(state.question.targetShort);
          setFinished(state.finished);
          if (state.events.some((e) => e.kind === 'progress')) worked = true;
          if (state.question || state.finished !== null) {
            const text = worked && !first && !looking() && notifies() && waitingText(state);
            worked = false;
            if (text) notify(text);
          }
          setStopping(state.stopping);
          if (state.server && state.finished !== null) leaving.current = true;
          downSince = 0;
          setError('');
          if (state.finished !== null && !state.question) await new Promise((r) => setTimeout(r, 2000));
        } catch (err) {
          if (restarting) { await new Promise((r) => setTimeout(r, 300)); continue; }
          if (leaving.current) {
            // Started again within seconds normally; after half a minute something keeps it down.
            if (!downSince) downSince = Date.now();
            if (Date.now() - downSince > RESTART_WAIT_MS) {
              setError(tr("keepbest hasn't started again. Its log (on a NAS, the container's) says why."));
            }
            await new Promise((r) => setTimeout(r, 500));
            continue;
          }
          setError(err.message);
          await new Promise((r) => setTimeout(r, 2000));
        }
      }
    })();
    const ping = setInterval(() => api('/ping', {}).catch(() => {}), 15000);
    const closing = () => navigator.sendBeacon('/api/closing', '');
    addEventListener('pagehide', closing);
    return () => { alive = false; clearInterval(ping); removeEventListener('pagehide', closing); };
  }, [closed]);

  // Like a terminal: new content scrolls the page only for a reader who was
  // at its end; one who scrolled up to read stays where they are. Only the
  // reader's own scrolling decides (cdport's ownScroll). A group or the overview
  // opens at its start instead: at its end, the pictures would be out of sight.
  const fromStart = () => document.querySelector('.question.from-start');
  const toStart = (element) => {
    const before = scrollY;
    element.scrollIntoView();
    ownScroll.current = scrollY !== before;
    atStart.current = true;
  };
  const follow = () => {
    if (behind.current !== null) return;
    const height = document.documentElement.scrollHeight;
    const element = fromStart();
    if (element) {
      if (opened.current !== element.dataset.id && stick.current) toStart(element);
      opened.current = element.dataset.id;
    } else if (height !== lastHeight.current && stick.current) {
      ownScroll.current = true;
      scrollTo(0, height);
    }
    lastHeight.current = height;
  };
  useEffect(() => {
    const onScroll = () => {
      if (ownScroll.current) { ownScroll.current = false; return; }
      if (behind.current !== null) return;
      const element = fromStart();
      const start = element && element.getBoundingClientRect().top;
      atStart.current = !!element && Math.abs(start - top.current.offsetHeight) < 8;
      stick.current = element ? start < innerHeight / 2
        : scrollY + innerHeight >= document.documentElement.scrollHeight - 40;
    };
    // Another window size, or a higher header bar, moves the log above: a screen seen from its start stays there.
    const onResize = () => { const element = fromStart(); if (element && atStart.current && behind.current === null) toStart(element); };
    addEventListener('scroll', onScroll, { passive: true });
    addEventListener('resize', onResize);
    const grows = new ResizeObserver(follow);
    grows.observe(document.body);
    const bar = new ResizeObserver(() => {
      document.documentElement.style.setProperty('--bar', `${top.current.offsetHeight}px`);
      onResize();
    });
    bar.observe(top.current);
    return () => {
      removeEventListener('scroll', onScroll); removeEventListener('resize', onResize);
      grows.disconnect(); bar.disconnect();
    };
  }, []);
  // The Trash view opens at its start and gives the page back where it was; what came meanwhile is followed then.
  const showTrash = (on) => { if (on) behind.current = scrollY; setTrashing(on); };
  useEffect(() => {
    if (trashing) { scrollTo(0, 0); return; }
    if (behind.current === null) return;
    scrollTo(0, behind.current);
    behind.current = null;
  }, [trashing]);
  useEffect(follow);

  const answer = async (id, value) => {
    if (question && question.kind !== 'confirm') changing.current = value !== '' && isForm(question);
    try {
      await api('/answer', { id, value });
      return true;
    } catch (err) {
      setError(err.message);
      return false;
    }
  };
  // Quitting is the flow's own "q" where the question offers it, so progress
  // is saved as in the terminal; elsewhere keepbest stops at once, or between two files.
  // A server doesn't end: the run stops, and its page is back at the settings.
  const quit = async () => {
    if (question && question.kind === 'screen' && question.keys.includes('q')) {
      answer(question.id, 'q');
      return;
    }
    if (!confirm(server
      ? tr('Stop this run and go back to the settings? What it has done stays done, and the summary says whether the run can be resumed.')
      : tr('Stop keepbest here? What it has done stays done, and the summary says whether the run can be resumed.'))) return;
    try { await api('/quit', {}); } catch (err) { setError(err.message); }
  };
  // Links and Details give the focus back after a click, like the view buttons, so Enter goes on
  // answering. Not after Enter itself (detail 0): pressed again, it would answer the question.
  useEffect(() => {
    const giveBack = (e) => { const used = e.detail > 0 && e.target.closest('a, summary'); if (used) used.blur(); };
    addEventListener('click', giveBack);
    return () => removeEventListener('click', giveBack);
  }, []);
  const shown = question || held.current;
  const canStop = finished === null
    && !(server && shown && (shown.kind === 'path' || RESTING.includes(shown.screen)));
  // Its key while keepbest works; a question has its own keys.
  const quitKey = useRef(null);
  quitKey.current = (e) => {
    if (e.key !== 'q' || e.ctrlKey || e.altKey || e.metaKey || e.repeat) return;
    if (!question && canStop && !stopping) { e.preventDefault(); quit(); }
  };
  useEffect(() => {
    const handler = (e) => quitKey.current(e);
    addEventListener('keydown', handler);
    return () => removeEventListener('keydown', handler);
  }, []);
  const close = async () => {
    if (server) leaving.current = true;
    await api('/close', {}).catch(() => {});
    // A server ends here and is started again: this page reloads when it answers (a new boot).
    if (!server) setClosed(true);
  };
  const logout = async () => {
    await fetch('/api/logout', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: '{}' }).catch(() => {});
    location.replace('/');
  };

  // The log grouped under the banners the flow printed.
  const sections = [];
  let step = null;
  for (const e of events) {
    if (!e) continue;
    if (e.kind === 'summary') {  // the terminal prints the summary under a banner of its own
      sections.push({ title: e.mode === 'dry_run' ? tr('Summary - dry run') : tr('Summary'), step: 'summary', items: [] });
      step = 'summary';
    }
    if (e.kind === 'banner' || !sections.length) {
      sections.push({ title: e.kind === 'banner' ? stageTitle(e) : null, step: e.step || null, items: [] });
      if (e.kind === 'banner') { step = e.step || step; continue; }
    }
    sections[sections.length - 1].items.push(e);
  }
  // The yes/no question a change on a form leads to: over the form, which stays, dimmed.
  const under = question && question.kind === 'confirm' ? held.current : null;
  const covered = trashing && !!server;
  const now = isForm(shown) ? 'settings'
    : shown && shown.kind === 'path' ? null : step;
  const steps = events.some((e) => e && e.kind === 'banner' && e.step === 'optimizer')
    ? [...STEPS, OPTIMIZE_STEP] : STEPS;
  const order = steps.map(([id]) => id);
  // A form keeps its place on the page through its changes; any other question is a new one.
  const keyOf = (q) => (isForm(q) ? q.screen : q.id);

  return html`
    <div class="top" ref=${top}><header class="topbar">
      <div><span class="brand"><img src="/static/logo.svg" alt="" width="28" height="28" />
        <span class="brand-text"><span class="brand-name">keepbest</span>
          ${folder && html`<span class="brand-sub" title=${folder}>${folder}</span>`}</span></span></div>
      <ol class="steps" aria-label=${tr('Workflow')}>
        ${steps.map(([id, name, icon]) => {
          const state = id === now && finished === null ? 'now'
            : now && (order.indexOf(id) < order.indexOf(now) || (finished !== null && id === now)) ? 'done' : '';
          return html`<li class=${'step ' + state} key=${id} aria-current=${state === 'now' ? 'step' : undefined}>
            <span class="step-go"><span class="dot"><${StepIcon} name=${state === 'done' ? 'check' : icon} /></span>
              <span class="step-name">${name}</span></span></li>`;
        })}
      </ol>
      <div class="topbar-end">
        ${server && html`<button class=${'btn' + (trashing ? ' btn-on' : '')} title=${tr('What went to the trash')}
          onClick=${() => showTrash(!trashing)}><${Icon} name="trash" /><span class="btn-text">${tr('Trash')}</span></button>`}
        ${canStop && (server
          ? html`<button class="btn" title=${tr('Stop the run and go back to the settings (key: q)')} disabled=${stopping} onClick=${quit}>
              <${Icon} name="stop" /><span class="btn-text">${stopping ? tr('Stopping…') : tr('Stop run')}</span></button>`
          : html`<button class="btn" title=${tr('Quit (key: q)')} disabled=${stopping} onClick=${quit}><${Icon} name="power" />
              <span class="btn-text">${stopping ? tr('Stopping…') : html`<${Label} text=${tr('Quit')} k="q" />`}</span></button>`)}
        ${server && server.logout && html`<button class="btn" title=${tr('Log out of keepbest')} onClick=${logout}>
          <${Icon} name="power" /><span class="btn-text">${tr('Log Out')}</span></button>`}
      </div>
    </header>
    <${UpdateNotice} update=${update} onError=${setError} /></div>
    <main class=${shown && VIEWS.includes(shown.screen) ? 'full' : 'wide'}>
      ${trashing && server && html`<${TrashView} onClose=${() => showTrash(false)} onError=${setError} ready=${server.trash} />`}
      <div hidden=${covered}>
      ${sections.map((s, i) => html`<section class=${'section' + (i < sections.length - 1 ? ' old' : '')} key=${i}>
        ${s.title && html`<h2><span class="dot"><${StepIcon} name=${STEP_ICONS[s.step] || 'flag'} /></span>${s.title}</h2>`}
        ${s.items.map((e) => html`<${Item} key=${e.id} event=${e} />`)}
      </section>`)}
      ${under ? html`<${Question} key=${keyOf(under)} question=${under} onAnswer=${answer} stale=${true} />
          <div class="overlay ask"><div class="card"><${Question} key=${question.id} question=${question} onAnswer=${answer} covered=${covered} /></div></div>`
        : shown && html`<${Question} key=${keyOf(shown)} question=${shown} onAnswer=${answer} stale=${!question} covered=${covered} />`}
      ${finished !== null && !question && html`<section class="section status">
        <img class="status-icon" src="/static/icon.svg" alt="" />
        <h1>${finished === 0 ? tr('keepbest has finished') : finished === 130 ? tr('keepbest was stopped') : tr('keepbest ended with exit code {code}', { code: finished })}</h1>
        <p class="muted">${server ? tr('Start again brings the page back with the settings.')
          : finished === 0 ? tr('Everything above is done.') : tr('Start keepbest on the folder again to go on.')}</p>
        <div class="row"><button class="btn btn-primary" onClick=${close}><${Icon} name=${server ? 'refresh' : 'check'} /> ${server ? tr('Start again') : tr('Close')}</button></div>
      </section>`}
      </div>
    </main>
    ${error && html`<div class="toasts"><div class="toast toast-error" role="alert"><span>${error}</span></div></div>`}
    <div class="overlay" hidden=${!closed}><div class="card status">
      <img class="status-icon" src="/static/icon.svg" alt="" />
      <h1>${tr('keepbest has ended')}</h1>
      <p class="muted">${tr('You can close this tab.')}</p>
    </div></div>
  `;
}

render(html`<${App} />`, document.getElementById('app'));
