// Тонкий слой над API. Все запросы идут на /api: в Docker их проксирует nginx,
// при локальной разработке — Vite (см. vite.config.js).
//
// Спринт 4: вход серверный. Токен сессии хранится в localStorage и передаётся
// в заголовке Authorization — роль и пользователь определяются на сервере.
const BASE = '/api';
const TOKEN_KEY = 'kcr_token';

export const getToken = () => localStorage.getItem(TOKEN_KEY) || '';
export const setToken = (token) => {
  if (token) localStorage.setItem(TOKEN_KEY, token);
  else localStorage.removeItem(TOKEN_KEY);
};

async function request(path, options = {}) {
  const token = getToken();
  const headers = { ...(options.headers || {}) };
  if (token) headers.Authorization = `Bearer ${token}`;
  if (options.body && !(options.body instanceof FormData)) {
    headers['Content-Type'] = 'application/json';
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
    const detail = body && body.detail;
    const message = typeof detail === 'string' ? detail :
      Array.isArray(detail) ? detail.map((entry) => entry.msg).join('; ') : 'Запрос не выполнен';
    throw Object.assign(new Error(message), { status: response.status });
  }
  return body;
}

function send(method, path, payload) {
  return request(path, {
    method,
    body: payload === undefined ? undefined : JSON.stringify(payload),
  });
}

export const api = {
  getToken,
  login: (loginValue, password) => request('/auth/login', {
    method: 'POST',
    body: JSON.stringify({ login: loginValue, password }),
  }).then((session) => {
    setToken(session.token);
    return session;
  }),
  logout: () => request('/auth/logout', { method: 'POST' }).finally(() => setToken('')),
  me: () => request('/auth/me'),
  users: () => request('/users'),
  clients: () => request('/clients'),
  work: () => request('/work'),
  imports: () => request('/imports'),
  calls: (clientId) => request(`/clients/${clientId}/calls`),
  take: (clientId, takeover = false) =>
    send('POST', `/clients/${clientId}/take`, { takeover }),
  addCall: (clientId, payload) => send('POST', `/clients/${clientId}/calls`, payload),
  importClients: (file) => {
    const form = new FormData();
    form.append('file', file);
    return request('/imports/clients', { method: 'POST', body: form });
  },
  importSnapshot: (file, date, period) => {
    const form = new FormData();
    form.append('file', file);
    form.append('snapshot_date', date);
    form.append('reporting_period', period);
    return request('/imports/snapshots', { method: 'POST', body: form });
  },
};
