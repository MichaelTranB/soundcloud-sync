const $ = id => document.getElementById(id);
const tracks = [];
const limit = 2 * 1024 ** 3;
let running = false;
let outputFolder = '';

function button(label, action) {
  const node = document.createElement('button');
  node.type = 'button';
  node.textContent = label;
  node.onclick = action;
  return node;
}

function render() {
  const pending = tracks.filter(track => !track.saved);
  $('convert').disabled = running || !pending.length || !$('format').value;
  $('convert').textContent = running ? 'Converting…' : pending.length > 1 ? 'Convert all' : 'Convert';
  $('choose').disabled = running;
  $('format').disabled = running || !$('format').options.length;
  $('folder').hidden = !outputFolder;
  $('tracks').replaceChildren(...tracks.map((track, index) => {
    const li = document.createElement('li');
    const name = document.createElement('span');
    name.className = 'track';
    name.textContent = track.file.name;
    name.title = track.file.name;
    const detail = document.createElement('span');
    detail.className = 'detail' + (track.error ? ' failed' : track.saved ? ' saved' : '');
    detail.textContent = track.error || track.label || 'Ready';
    li.append(name, detail);
    if (track.saved && !track.saved.folder) li.append(button('Show in Finder', () => reveal(track.saved)));
    if (!running) {
      const remove = button('×', () => { tracks.splice(index, 1); render(); });
      remove.className = 'x';
      remove.setAttribute('aria-label', 'Remove ' + track.file.name);
      li.append(remove);
    }
    return li;
  }));
}

function add(files) {
  if (running || !files.length) return;
  const rejected = Array.from(files).filter(file => file.size === 0 || file.size > limit).length;
  for (const file of files) {
    if (file.size > 0 && file.size <= limit) tracks.push({ file });
  }
  $('status').textContent = rejected ? 'Empty files and files over 2 GiB were skipped.' : '';
  render();
}

async function request(path, options) {
  const result = await fetch(path, options);
  const body = await result.json();
  if (!result.ok) throw new Error(body.error || 'The request failed.');
  return body;
}

async function reveal(output) {
  try {
    await request('/api/file-convert/show', {
      method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(output)
    });
  } catch (error) {
    $('status').textContent = error.message;
  }
}

function newFolder() {
  const now = new Date();
  const date = [now.getFullYear(), String(now.getMonth() + 1).padStart(2, '0'),
    String(now.getDate()).padStart(2, '0')].join('-');
  const id = Array.from(crypto.getRandomValues(new Uint8Array(6)), n => n.toString(16).padStart(2, '0')).join('');
  return 'The Crate Converted ' + date + ' ' + id;
}

async function convert() {
  if (running) return;
  const pending = tracks.filter(track => !track.saved);
  const format = $('format').value;
  const batch = pending.length > 1 ? newFolder() : '';
  running = true;
  outputFolder = '';
  let saved = 0;
  try {
    for (const [i, track] of pending.entries()) {
      $('status').textContent = `Converting ${i + 1} of ${pending.length}…`;
      track.label = 'Converting…';
      track.error = '';
      render();
      try {
        track.saved = await request('/api/file-convert', {
          method: 'POST',
          headers: { 'X-Crate-Filename': encodeURIComponent(track.file.name),
            'X-Crate-Format': format, 'X-Crate-Folder': batch },
          body: track.file
        });
        outputFolder = track.saved.folder;
        track.label = 'Saved as ' + track.saved.file;
        saved++;
      } catch (error) {
        track.error = error.message;
      }
    }
    const skipped = pending.length - saved;
    $('status').textContent = `${saved} of ${pending.length} saved${outputFolder ? ' in Downloads / ' + outputFolder : ' in Downloads'}.`
      + (skipped ? ` ${skipped} didn't convert.` : '');
  } finally {
    running = false;
    render();
  }
}

$('choose').onclick = () => $('files').click();
$('files').onchange = e => { add(e.currentTarget.files); e.currentTarget.value = ''; };
$('format').onchange = render;
$('convert').onclick = convert;
$('folder').onclick = () => reveal({ folder: outputFolder });
$('drop').ondragover = e => { e.preventDefault(); if (!running) $('drop').classList.add('dragging'); };
$('drop').ondragleave = () => $('drop').classList.remove('dragging');
$('drop').ondrop = e => {
  e.preventDefault();
  $('drop').classList.remove('dragging');
  add(e.dataTransfer.files);
};

request('/api/file-convert/formats').then(({ formats }) => {
  for (const [value, label] of Object.entries(formats)) $('format').add(new Option(label, value));
  render();
}).catch(error => { $('status').textContent = error.message; });
