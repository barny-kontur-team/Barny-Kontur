import { createRoot } from 'react-dom/client';
import { useCallback, useEffect, useState } from 'react';
import '@fontsource-variable/inter';
import './styles.css';
import { Badge, Button, Field, Panel } from './ui';
import { Assistant, ClientList, Queue, TodayScreen } from './ClientScreens';
import ClientCard from './ClientCard';
import ImportScreen from './ImportScreen';
import { api } from './api';
import { dateText, stages, today } from './demo';

const roleLabel = { admin: 'Администратор', operator: 'Оператор' };
const demoAccounts = [
  ['admin@example.test', 'Администратор'],
  ['operator@example.test', 'Оператор'],
];
const adminMenus = [
  ['clients', 'Клиенты'],
  ['today', 'Сегодня нужно'],
  ['queue', 'Список на обзвон'],
  ['imports', 'Загрузки'],
  ['assistant', 'ИИ-помощник'],
];
const operatorMenus = [
  ['pool', 'Общий пул'],
  ['today', 'Сегодня нужно'],
];
const subtitles = {
  clients: 'Текущий срез, этапы работы и ответственные',
  pool: 'Клиенты, переданные в обзвон: берите в работу и ведите карточку',
  queue: 'Подберите клиентов и распределите список между операторами',
  imports: 'Проверка Excel и история загрузок',
  assistant: 'Сводки и приоритеты по данным сервиса',
};

function toApiPeriod(value) {
  return value.replace('квартал', 'кв.');
}

function toBatch(batch) {
  return {
    kind: batch.import_type === 'CLIENTS' ? 'clients' : 'snapshots',
    name: batch.file_name,
    date: (batch.imported_at || '').slice(0, 10),
    accepted: batch.created_count,
    status: batch.status,
  };
}

function toCall(call) {
  return {
    id: String(call.id),
    date: (call.created_at || '').slice(0, 10),
    time: (call.created_at || '').slice(11, 16),
    author: call.operator_name,
    result: call.result || '',
    agreement: call.comment || '',
    due: call.promised_date || '',
    recordedAt: call.created_at,
  };
}

function toClient(item, work, previous) {
  const history = (item.history || []).map((snapshot) => ({
    date: snapshot.date,
    missing: snapshot.missing,
    total: snapshot.total ?? 0,
    trend: snapshot.category === 'Нет данных' ? snapshot.category : snapshot.dynamics_name || snapshot.category,
  }));
  const snapshots = history.length
    ? [...history].reverse()
    : [{ date: '', missing: 0, total: 0, trend: 'Нет данных' }];
  const last = item.last;
  const tags = [];
  if (last?.is_chronic) tags.push('Хронический');
  if (last?.is_novice && last.missing > 0) tags.push('Новичок');
  if (item.do_not_call) tags.push('Не работать');
  if ((work?.stage || '') === 'Претензия') tags.push('Претензия');
  const lastCall = work?.last_call;
  return {
    dbId: item.id,
    id: item.kcr_code,
    inn: item.inn || '',
    name: item.name,
    owner: work?.operator_name || '',
    ownerId: work?.operator_id || null,
    stage: work?.stage || item.last_closed_stage || stages[0],
    tags,
    due: lastCall?.promised_date || '',
    next: previous?.next || '',
    queued: (Boolean(last?.in_pool) || Boolean(work?.operator_id)) && !item.do_not_call
      && (work?.stage || item.last_closed_stage) !== stages[5],
    snapshots,
    calls: previous?.calls || [],
    claims: previous?.claims ?? (item.client_type === 'Демо H-08' && item.kcr_code === '1000005'
      ? [{ number: 'П-014', date: '2026-09-25', status: 'Получена клиентом', sanction: '' }] : []),
  };
}

function Login({ onLogin, bootError, retry }) {
  const [login, setLogin] = useState('');
  const [secret, setSecret] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  function submit(event) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError('');
    // Серверный вход (спринт 4): пароль и роль проверяет сервер, не экран.
    api.login(login.trim(), secret)
      .then((session) => onLogin(session.user, false))
      .catch((caught) => setError(caught.message))
      .finally(() => setBusy(false));
  }

  return <main className="login">
    <section className="login-cover">
      <div className="wordmark">КОНТУР</div>
      <h1>Контроль передачи<br />оригиналов документов</h1>
      <p>Единая история клиента, списки на обзвон и контроль повторных контактов.</p>
    </section>
    <section className="login-content">
      <form className="login-form" onSubmit={submit}>
        <h1>Вход в сервис</h1><p>Используйте рабочую почту. Роль определяет сервер.</p>
        {bootError && <div className="notice red" role="alert">Сервис недоступен: {bootError} <Button onClick={retry}>Повторить</Button></div>}
        <Field label="Почта"><input autoComplete="username" placeholder="Введите логин" value={login} onChange={(event) => { setLogin(event.target.value); setError(''); }} required /></Field>
        <Field label="Пароль" error={error}><input type="password" autoComplete="current-password" value={secret} onChange={(event) => { setSecret(event.target.value); setError(''); }} required /></Field>
        <Button type="submit" primary disabled={busy}>{busy ? 'Проверяем…' : 'Войти'}</Button>
        <div className="inset stack">
          <p>Демодоступы: пароль demo1234</p>
          <div className="row wrap">{demoAccounts.map(([account, label]) =>
            <Button key={account} disabled={busy} onClick={() => { setLogin(account); setSecret('demo1234'); setError(''); }}>{label}</Button>)}
          </div>
        </div>
      </form>
    </section>
  </main>;
}

function App() {
  const [user, setUser] = useState(null);
  const [booting, setBooting] = useState(true);
  const [bootError, setBootError] = useState('');
  const [users, setUsers] = useState([]);
  const [data, setData] = useState({ clients: [], batches: [] });
  const [loading, setLoading] = useState(false);
  const [dataError, setDataError] = useState('');
  const [page, setPage] = useState('clients');
  const [clientId, setClientId] = useState('');
  const [back, setBack] = useState('clients');
  const [notice, setNotice] = useState('');
  const [help, setHelp] = useState(false);
  const [historyState, setHistoryState] = useState({});

  const menus = user?.role === 'admin' ? adminMenus : operatorMenus;

  const signOut = useCallback((message) => {
    api.logout().catch(() => {});
    setUser(null);
    setUsers([]);
    setData({ clients: [], batches: [] });
    if (message) setNotice(message);
  }, []);

  // Повторный вход: серверная сессия живёт в localStorage, пользователь
  // и роль определяет сервер; данные остаются в базе.
  const restore = useCallback(() => {
    if (!api.getToken()) {
      setBooting(false);
      return;
    }
    api.me()
      .then((response) => {
        const account = response.user;
        setUser({ id: account.id, name: account.full_name, role: account.role.toLowerCase() });
        setPage(window.localStorage.getItem(`kcr_page_${account.id}`)
          || (account.role === 'ADMIN' ? 'clients' : 'today'));
      })
      .catch(() => api.logout().catch(() => {}))
      .finally(() => setBooting(false));
  }, []);
  useEffect(restore, [restore]);

  const nav = (next) => {
    setPage(next);
    window.scrollTo(0, 0);
    if (user) window.localStorage.setItem(`kcr_page_${user.id}`, next);
  };

  const refresh = useCallback(async () => {
    setLoading(true);
    try {
      const [clientsResponse, workResponse] = await Promise.all([api.clients(), api.work()]);
      const work = new Map(workResponse.work.map((item) => [item.client_id, item]));
      setData((previous) => ({
        batches: previous.batches,
        clients: clientsResponse.clients.map((item) => toClient(
          item,
          work.get(item.id),
          previous.clients.find((client) => client.dbId === item.id),
        )),
      }));
      setDataError('');
    } catch (error) {
      if (error.status === 401) { signOut('Сессия истекла. Войдите снова.'); return; }
      setDataError(error.message);
    } finally {
      setLoading(false);
    }
  }, [signOut]);

  const refreshBatches = useCallback(async () => {
    try {
      const response = await api.imports();
      setData((previous) => ({ ...previous, batches: response.batches.map(toBatch) }));
    } catch {
      // история загрузок — только для администратора
    }
  }, []);

  useEffect(() => {
    if (!user) return;
    refresh();
    if (user.role === 'admin') {
      api.users().then((response) => setUsers(response.users)).catch(() => {});
      refreshBatches();
    }
  }, [user, refresh, refreshBatches]);

  useEffect(() => {
    if (!notice) return;
    const timeout = setTimeout(() => setNotice(''), 4500);
    return () => clearTimeout(timeout);
  }, [notice]);

  const loadCallsFor = async (dbId) => {
    if (!dbId) return;
    setHistoryState((previous) => ({ ...previous, [dbId]: { loading: true } }));
    try {
      const response = await api.calls(dbId);
      setData((previous) => ({
        ...previous,
        clients: previous.clients.map((client) => client.dbId === dbId
          ? { ...client, calls: response.calls.map(toCall) }
          : client),
      }));
      setHistoryState((previous) => ({ ...previous, [dbId]: {} }));
    } catch (error) {
      if (error.status === 401) { signOut('Сессия истекла. Войдите снова.'); return; }
      setHistoryState((previous) => ({ ...previous, [dbId]: { error: error.message } }));
    }
  };

  if (booting) return null;

  if (!user) {
    return <Login
      bootError={bootError}
      retry={() => { setBooting(true); setBootError(''); restore(); }}
      onLogin={(account) => {
        const normalized = { id: account.id, name: account.full_name, role: account.role.toLowerCase() };
        setUser(normalized);
        const saved = window.localStorage.getItem(`kcr_page_${account.id}`);
        const allowed = normalized.role === 'admin'
          ? adminMenus.some(([id]) => id === saved) : operatorMenus.some(([id]) => id === saved);
        setPage(allowed ? saved : (normalized.role === 'admin' ? 'clients' : 'today'));
      }}
    />;
  }

  const admin = user.role === 'admin';
  const operatorNames = users.filter((item) => item.role === 'OPERATOR').map((item) => item.full_name);
  const pooled = data.clients.filter((client) => client.queued);
  const client = (admin ? data.clients : pooled).find((item) => item.id === clientId);

  const open = (id) => {
    const target = data.clients.find((item) => item.id === id);
    setClientId(id);
    setBack(page);
    nav('client');
    if (target) loadCallsFor(target.dbId);
  };

  const take = async (id, takeover = false) => {
    const target = data.clients.find((item) => item.id === id);
    if (!target || admin) return;
    try {
      await api.take(target.dbId, takeover);
      await refresh();
      setNotice(takeover ? 'Клиент перехвачен в работу' : 'Клиент взят в работу');
    } catch (error) {
      if (error.status === 401) { signOut('Сессия истекла. Войдите снова.'); return; }
      setNotice(error.message);
      if (error.status === 409) await refresh();
    }
  };

  const assign = async (ids, ownerName, replace) => {
    if (!admin) return;
    const operator = users.find((item) => item.full_name === ownerName && item.role === 'OPERATOR');
    if (!operator) { setNotice('Оператор не найден'); return; }
    let saved = 0;
    try {
      for (const id of ids) {
        const target = data.clients.find((item) => item.id === id);
        if (!target) continue;
        const takeover = Boolean(target.ownerId) && target.ownerId !== operator.id;
        if (takeover && !replace) continue;
        await api.take(target.dbId, takeover);
        saved++;
      }
      if (saved) setNotice(replace ? 'Ответственный изменён' : 'Клиенты назначены');
    } catch (error) {
      if (error.status === 401) { signOut('Сессия истекла. Войдите снова.'); return; }
      setNotice(saved ? `Обновлено клиентов: ${saved}. ${error.message}` : error.message);
    } finally {
      await refresh();
    }
  };

  const saveCall = async (form) => {
    if (!client || admin || client.ownerId !== user.id) return false;
    try {
      await api.addCall(client.dbId, {
        promised_date: form.due,
        result: form.result || null,
        comment: [form.agreement, form.comment].filter(Boolean).join(' · ') || null,
        called_at: form.backdated && form.date ? `${form.date}T12:00:00` : null,
        stage: form.stage || null,
      });
      setData((previous) => ({
        ...previous, clients: previous.clients.map((item) => item.dbId === client.dbId
          ? { ...item, next: form.next } : item),
      }));
      await refresh();
      await loadCallsFor(client.dbId);
      setNotice('Звонок сохранён');
      return true;
    } catch (error) {
      if (error.status === 401) { signOut('Сессия истекла. Войдите снова.'); return false; }
      setNotice(error.message);
      if (error.status === 409) await refresh();
      return false;
    }
  };

  const handleImport = async (meta, file) => {
    const result = meta.kind === 'clients' ? await api.importClients(file)
      : await api.importSnapshot(file, meta.date, toApiPeriod(meta.period));
    await refreshBatches();
    await refresh();
    return result;
  };

  const title = page === 'client' ? client?.name || 'Карточка клиента' : menus.find(([id]) => id === page)?.[1];
  const subtitle = page === 'client' && client ? 'Код КЦР ' + client.id + ' · ИНН ' + client.inn :
    page === 'today' ? dateText(today) + ' · задачи на обзвон и проверку' : subtitles[page];

  return <div className="app">
    <aside className="sidebar">
      <div className="brand"><div className="wordmark">КОНТУР</div><strong>Контроль документов</strong></div>
      <nav aria-label="Основная навигация">
        {menus.map(([id, label]) => <button key={id} type="button"
          className={page === id || (page === 'client' && back === id) ? 'active' : ''} aria-current={page === id ? 'page' : undefined} onClick={() => nav(id)}>{label}</button>)}
      </nav>
      <div className="profile"><strong>{user.name}</strong><span>{roleLabel[user.role] || user.role}</span><button className="text-button" type="button" onClick={() => { setNotice(''); signOut(); }}>Выйти</button></div>
    </aside>
    <main className="main">
      <header className="topbar">
        <div><h1>{title}</h1><p>{subtitle}</p></div>
        {page === 'assistant' ? <Badge>Только для чтения · демо</Badge> : <Button onClick={() => setHelp(true)}>Помощь</Button>}
      </header>
      {dataError && <div className="notice red" role="alert">Не удалось загрузить данные: {dataError} <Button onClick={refresh}>Повторить</Button></div>}
      {loading && <p className="muted">Обновляем данные…</p>}
      <div className="content" key={page}>
        {page === 'clients' && admin && <ClientList clients={data.clients} open={open} onQueue={() => nav('queue')} />}
        {page === 'pool' && !admin && <ClientList clients={data.clients} open={open} />}
        {page === 'queue' && admin && <Queue clients={data.clients} open={open} assign={assign} operators={operatorNames} />}
        {page === 'imports' && admin && <ImportScreen batches={data.batches} openClients={() => nav('clients')} onImport={handleImport} />}
        {page === 'today' && <TodayScreen clients={pooled} user={user} open={open} take={take} />}
        {page === 'assistant' && admin && <Assistant clients={data.clients} open={open} />}
        {page === 'client' && client && <div className="stack">
          <div><Button onClick={() => nav(back)}>Назад к списку</Button></div>
          <ClientCard key={client.id} client={client} user={user} operators={operatorNames}
            historyState={historyState[client.dbId]}
            retryHistory={() => loadCallsFor(client.dbId)}
            take={take}
            assign={(owner) => assign([client.id], owner, Boolean(client.owner))}
            save={saveCall}
            claim={(value) => {
              if (!admin) return;
              setData((previous) => ({ ...previous, clients: previous.clients.map((item) => item.dbId !== client.dbId ? item : {
                ...item, claims: [value, ...item.claims],
              }) }));
              setNotice('Претензия сохранена (демо)');
            }} />
        </div>}
      </div>
    </main>
    {notice && <div className="toast" role="status"><Badge tone="green">Готово</Badge><strong>{notice}</strong></div>}
    {help && <Panel title="Помощь" modal onClose={() => setHelp(false)}>
      <p>{admin ? 'Начните с загрузки Excel или откройте список клиентов, чтобы подготовить обзвон.' : 'Откройте «Общий пул» или «Сегодня нужно», выберите клиента и запишите результат контакта в карточке.'}</p>
      <p>Клиенты, срезы, звонки и сессии хранятся на сервере. После повторного входа данные и раздел сохраняются. ИИ-помощник, претензии и дата следующего контакта работают в деморежиме.</p>
      <div className="actions"><Button primary onClick={() => setHelp(false)}>Понятно</Button></div>
    </Panel>}
  </div>;
}

createRoot(document.getElementById('root')).render(<App />);
