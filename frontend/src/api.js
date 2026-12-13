// Тонкий слой над API. Все запросы идут на /api: в Docker их проксирует nginx,
// при локальной разработке — Vite (см. vite.config.js).
const BASE = '/api';
let csrfToken = '';

async function request(path, options = {}) {
  const headers = new Headers(options.headers);
  if (csrfToken && options.method && options.method !== 'GET' && path !== '/auth/login') {
    headers.set('X-CSRF-Token', csrfToken);
  }
  const response = await fetch(BASE + path, { ...options, headers });
  const text = await response.text();
  let body = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = text;
  }
  if (!response.ok) {
    if (response.status === 401 && !path.startsWith('/auth/')) {
      csrfToken = '';
      window.dispatchEvent(new Event('barny-session-ended'));
    }
    const detail = body && body.detail;
    const message = typeof detail === 'string' ? detail :
      Array.isArray(detail) ? detail.map((entry) => entry.msg).join('; ') : detail?.message || 'Запрос не выполнен';
    throw Object.assign(new Error(message), { status: response.status, detail });
  }
  return body;
}

function send(method, path, payload) {
  return request(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
}

function sendImport(kind, file, { preview, sheet, date, period } = {}) {
  const form = new FormData();
  form.append('file', file);
  if (preview) form.append('preview', 'true');
  if (sheet) form.append('sheet_name', sheet);
  if (kind === 'snapshots') {
    form.append('snapshot_date', date);
    form.append('reporting_period', period);
  }
  return request('/imports/' + kind, { method: 'POST', body: form });
}

function scoped(path, listId) {
  return listId ? `${path}?call_list_id=${listId}` : path;
}

async function loadSession(result) {
  const account = await result;
  csrfToken = account.csrf_token;
  return account;
}

export const api = {
  me: () => loadSession(request('/auth/me')),
  login: (login, password) => loadSession(send('POST', '/auth/login', { login, password })),
  async logout() {
    await request('/auth/logout', { method: 'POST' });
    csrfToken = '';
  },
  clients: (listId) => request(scoped('/clients', listId)),
  work: (listId) => request(scoped('/work', listId)),
  calls: (clientId, listId) => request(scoped(`/clients/${clientId}/calls`, listId)),
  take: (clientId, expectedOwner, listId) =>
    send('POST', scoped(`/clients/${clientId}/take`, listId), {
      takeover: expectedOwner != null, expected_operator_id: expectedOwner,
    }),
  imports: () => request('/imports'),
  importDetails: (id) => request(`/imports/${id}`),
  callLists: () => request('/call-lists'),
  callList: (id) => request(`/call-lists/${id}`),
  currentCallList: () => request('/call-lists/current'),
  publishCallList: (period, snapshotIds, threshold) =>
    send('POST', '/call-lists', { period, snapshot_ids: snapshotIds, threshold }),
  addCall: (clientId, payload, listId) => send('POST', scoped(`/clients/${clientId}/calls`, listId), payload),
  clientSummary: (id, period) => send('POST', '/clients/' + id + '/summary', { period: period || null }),
  searchClients: (query, criteria) => send('POST', '/clients/search', { query, ...criteria }),
  importFile: sendImport,
};
