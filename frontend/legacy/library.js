const upload = document.querySelector('#upload');
const search = document.querySelector('#search');
const items = document.querySelector('#items');
const pages = document.querySelector('#pages');
const uploadStatus = document.querySelector('#upload-status');
const listStatus = document.querySelector('#list-status');
const detailStatus = document.querySelector('#detail-status');
let selection = 0;
let searchRequest = 0;
let selectedId;

async function request(url, options) {
  const response = await fetch(url, options);
  const data = await response.json().catch(() => null);
  if (response.ok) return data;
  const detail = data?.detail;
  const message = typeof detail === 'string' ? detail : detail?.message;
  throw Object.assign(new Error(message || `Request failed (${response.status}).`), { detail });
}

function element(tag, text) {
  const node = document.createElement(tag);
  if (text !== undefined) node.textContent = text;
  return node;
}

function updateSelection() {
  for (const button of items.querySelectorAll('button')) {
    button.setAttribute('aria-current', String(button.dataset.id === selectedId));
  }
}

async function loadLibrary() {
  const version = ++searchRequest;
  const q = search.elements.q.value.trim();
  listStatus.textContent = 'Loading library…';
  try {
    const records = await request(`/saved-items?${new URLSearchParams({ q })}`);
    if (version !== searchRequest) return;
    items.replaceChildren();
    for (const record of records) {
      const row = element('li');
      const button = element('button', record.note || record.original_filename);
      button.dataset.id = record.saved_item_id;
      button.addEventListener('click', () => openItem(record.saved_item_id));
      row.append(button);
      items.append(row);
    }
    listStatus.textContent = records.length ? '' : q ? 'No matching screenshots.' : 'Your library is empty.';
    updateSelection();
  } catch (error) {
    if (version === searchRequest) listStatus.textContent = error.message;
  }
}

function showMentions(list, mentions) {
  list.replaceChildren(...mentions.map(mention => {
    const row = element('li', `${mention.kind} — ${mention.value}`);
    row.append(element('p', `Source text “${mention.raw_text}”`));
    return row;
  }));
}

function renderPage(base, image, extractions) {
  const page = element('article');
  page.className = 'page';
  const source = `${base}/images/${image.position}`;
  const original = element('a', 'Open original');
  original.href = source;
  const preview = element('img');
  preview.src = source;
  preview.alt = image.original_filename;
  preview.loading = 'lazy';
  const process = element('button', 'Process image');
  const status = element('p');
  status.setAttribute('role', 'status');
  const mentions = element('ul');
  showMentions(mentions, extractions.filter(row => row.position === image.position));
  process.addEventListener('click', async () => {
    process.disabled = true;
    status.textContent = 'Processing image…';
    try {
      const results = await request(`${source}/process`, { method: 'POST' });
      showMentions(mentions, results);
      status.textContent = results.length ? 'Processing complete.' : 'No supported author found.';
    } catch (error) {
      status.textContent = error.message;
    } finally {
      process.disabled = false;
    }
  });
  const actions = element('div');
  actions.className = 'page-actions';
  actions.append(original, process);
  page.append(element('h3', `Page ${image.position + 1} · ${image.original_filename}`), preview, actions, status, mentions);
  pages.append(page);
}

async function openItem(id) {
  const version = ++selection;
  selectedId = id;
  updateSelection();
  pages.replaceChildren();
  document.querySelector('#item-title').textContent = 'Selected item';
  document.querySelector('#item-note').textContent = '';
  detailStatus.textContent = 'Loading saved item…';
  const base = `/saved-items/${encodeURIComponent(id)}`;
  try {
    const [item, extractions] = await Promise.all([request(base), request(`${base}/extractions`)]);
    if (version !== selection) return;
    document.querySelector('#item-title').textContent = item.original_filename;
    document.querySelector('#item-note').textContent = item.note || '';
    detailStatus.textContent = '';
    for (const image of item.images) renderPage(base, image, extractions);
  } catch (error) {
    if (version === selection) detailStatus.textContent = error.message;
  }
}

upload.addEventListener('submit', async event => {
  event.preventDefault();
  const submit = upload.querySelector('button');
  submit.disabled = true;
  uploadStatus.textContent = 'Saving images…';
  try {
    const item = await request('/saved-items', { method: 'POST', body: new FormData(upload) });
    upload.reset();
    search.reset();
    uploadStatus.textContent = 'Images saved.';
    await Promise.all([loadLibrary(), openItem(item.saved_item_id)]);
  } catch (error) {
    uploadStatus.textContent = error.message;
    if (error.detail?.saved_item_id) await openItem(error.detail.saved_item_id);
  } finally {
    submit.disabled = false;
  }
});

search.addEventListener('submit', event => { event.preventDefault(); loadLibrary(); });
loadLibrary();
