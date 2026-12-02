// Тонкий слой над API. Все запросы идут на /api: в Docker их проксирует nginx,
// при локальной разработке — Vite (см. vite.config.js).
const BASE = '/api';

async function request(path, options = {}) {
  const response = await fetch(BASE + path, options);
  const text = await response.text();
  let body = null;
  try {
    body = text ? JSON.parse(text) : null;
  } catch {
    body = text;
  }
  if (!response.ok) {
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

export const api = {
  users: () => request('/users'),
  clients: () => request('/clients'),
  work: () => request('/work'),
  calls: (clientId) => request(`/clients/${clientId}/calls`),
  take: (clientId, operatorId, takeover = false) =>
    send('POST', `/clients/${clientId}/take`, { operator_id: operatorId, takeover }),
  addCall: (clientId, payload) => send('POST', `/clients/${clientId}/calls`, payload),
  importFile: sendImport,
};
