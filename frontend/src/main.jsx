import { createRoot } from 'react-dom/client';
import { useCallback, useEffect, useRef, useState } from 'react';
import '@fontsource-variable/inter';
import './styles.css';
import { Badge, Button, Field, Panel } from './ui';
import { Assistant, ClientList, Queue, TodayScreen } from './ClientScreens';
import ClientCard from './ClientCard';
import ImportScreen from './ImportScreen';
import { api } from './api';
import { stages } from './demo';
import { periodKey } from './periods';

const roleLabel = { ADMIN: 'Администратор', OPERATOR: 'Оператор' };
const menus = [
  ['clients', 'Клиенты'],
  ['queue', 'Список на обзвон'],
  ['today', 'Клиенты в работе'],
  ['imports', 'Загрузки'],
  ['assistant', 'ИИ-помощник'],
];
const subtitles = {
  clients: 'Непереданные документы по отчётным периодам',
  queue: 'Подготовьте общий список для операторов',
  today: 'Текущий список, переданный администратором',
  imports: 'Проверка Excel и история загрузок',
  assistant: 'Сводки и приоритеты по данным сервиса',
};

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

function toClient(item, work, previous, workSnapshotId) {
  const history = (item.history || []).map((snapshot) => ({
    id: snapshot.snapshot_id,
    date: snapshot.date,
    period: snapshot.period,
    missing: snapshot.missing,
    total: snapshot.total,
    percent: snapshot.percent,
    novice: snapshot.is_novice,
    trend: snapshot.dynamics_name || 'Нет данных',
  }));
  const snapshots = history.length
    ? [...history].reverse()
    : [{ date: '', missing: 0, total: 0, trend: 'Нет данных' }];
  const periods = {};
  for (const snapshot of snapshots) {
    const key = periodKey(snapshot.period);
    if (key && !periods[key]) periods[key] = snapshot;
  }
  const tags = [];
  if (item.do_not_call) tags.push('Не работать');
  if ((work?.stage || '') === 'Претензия') tags.push('Претензия');
  const lastCall = item.last_call;
  return {
    dbId: item.id,
    id: item.kcr_code,
    inn: item.inn || '',
    name: item.name,
    owner: work?.operator_name || '',
    ownerId: work?.operator_id || null,
    stage: work?.stage || item.last_closed_stage || stages[0],
    types: item.client_types || [],
    tags,
    due: lastCall?.promised_date || '',
    lastCallDate: lastCall?.date || '',
    workSnapshot: snapshots.find((snapshot) => snapshot.id === workSnapshotId),
    snapshots,
    periods,
    calls: previous?.calls || [],
    claims: previous?.claims ?? (item.client_type === 'Демо H-08' && item.kcr_code === '1000005'
      ? [{ number: 'П-014', date: '2026-09-25', status: 'Получена клиентом', sanction: '' }] : []),
  };
}

function Login({ onLogin, bootError, booting, retry }) {
  const [login, setLogin] = useState('');
  const [secret, setSecret] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function submit(event) {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      onLogin(await api.login(login.trim(), secret));
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  return <main className="login">
    <section className="login-cover">
      <div className="wordmark">КОНТУР</div>
      <h1>Контроль передачи<br />оригиналов документов</h1>
      <p>Единая история клиента, списки на обзвон и контроль повторных контактов.</p>
    </section>
    <section className="login-content">
      <form className="login-form" onSubmit={submit}>
        <h1>Вход в сервис</h1><p>Используйте рабочую почту.</p>
        {bootError && <div className="notice red" role="alert">Сервис недоступен: {bootError} <Button onClick={retry}>Повторить</Button></div>}
        <Field label="Почта"><input autoComplete="username" placeholder="Введите логин" value={login} onChange={(event) => { setLogin(event.target.value); setError(''); }} required /></Field>
        <Field label="Пароль" error={error}><input type="password" autoComplete="current-password" value={secret} onChange={(event) => { setSecret(event.target.value); setError(''); }} required /></Field>
        <Button type="submit" primary disabled={busy || booting}>{busy ? 'Входим…' : 'Войти'}</Button>
      </form>
    </section>
  </main>;
}

function App() {
  const [user, setUser] = useState(null);
  const [booting, setBooting] = useState(true);
  const [loggingOut, setLoggingOut] = useState(false);
  const [bootError, setBootError] = useState('');
  const [data, setData] = useState({ clients: [], callList: null });
  const [loading, setLoading] = useState(false);
  const [dataError, setDataError] = useState('');
  const [page, setPage] = useState('clients');
  const [clientId, setClientId] = useState('');
  const [cardPeriods, setCardPeriods] = useState([]);
  const [imported, setImported] = useState(null);
  const [queuePeriod, setQueuePeriod] = useState('');
  const [back, setBack] = useState('clients');
  const [notice, setNotice] = useState(null);
  const [help, setHelp] = useState(false);
  const [historyState, setHistoryState] = useState({});

  const requestId = useRef(0);
  const onLogin = useCallback((account) => {
    const role = account.role.toLowerCase();
    setUser({ id: account.id, name: account.full_name, role, label: roleLabel[account.role] });
    setPage(role === 'admin' ? 'clients' : 'today');
    setBootError('');
  }, []);

  const resetSession = useCallback(() => {
    requestId.current++;
    setUser(null);
    setImported(null);
    setData({ clients: [], callList: null });
    setHistoryState({});
    setDataError('');
    setNotice(null);
    setHelp(false);
  }, []);

  const restore = useCallback(async () => {
    setBootError('');
    setBooting(true);
    try {
      onLogin(await api.me());
    } catch (failure) {
      if (failure.status !== 401) setBootError(failure.message);
    } finally {
      setBooting(false);
    }
  }, [onLogin]);
  useEffect(() => { void restore(); }, [restore]);
  useEffect(() => {
    window.addEventListener('barny-session-ended', resetSession);
    return () => window.removeEventListener('barny-session-ended', resetSession);
  }, [resetSession]);

  const refresh = useCallback(async () => {
    if (!user) return;
    const id = ++requestId.current;
    setLoading(true);
    try {
      const admin = user.role === 'admin';
      const callList = admin ? null : (await api.currentCallList()).list;
      const [clientsResponse, workResponse] = admin || callList
        ? await Promise.all([api.clients(callList?.id), api.work(callList?.id)])
        : [{ clients: [] }, { work: [] }];
      if (requestId.current !== id) return;
      const work = new Map(workResponse.work.map((item) => [item.client_id, item]));
      const members = new Map(callList?.members.map((entry) => [entry.client_id, entry.snapshot_id]));
      setData((previous) => {
        const cache = new Map(previous.clients.map((client) => [client.dbId, client]));
        return { callList, clients: clientsResponse.clients.map((item) =>
          toClient(item, work.get(item.id), cache.get(item.id), members.get(item.id))) };
      });
      setDataError('');
    } catch (error) {
      if (requestId.current === id) setDataError(error.message);
    } finally {
      if (requestId.current === id) setLoading(false);
    }
  }, [user]);

  useEffect(() => { void refresh(); }, [refresh]);

  useEffect(() => {
    if (!notice) return;
    const timeout = setTimeout(() => setNotice(null), 4500);
    return () => clearTimeout(timeout);
  }, [notice]);

  const notify = (message, error = false) => setNotice({ message, error });

  const nav = (next) => { setPage(next); window.scrollTo(0, 0); };

  const loadCallsFor = async (dbId) => {
    if (!dbId) return;
    setHistoryState((previous) => ({ ...previous, [dbId]: { loading: true } }));
    try {
      const response = await api.calls(dbId, data.callList?.id);
      setData((previous) => ({
        ...previous,
        clients: previous.clients.map((client) => client.dbId === dbId
          ? { ...client, calls: response.calls.map(toCall) }
          : client),
      }));
      setHistoryState((previous) => ({ ...previous, [dbId]: {} }));
    } catch (error) {
      setHistoryState((previous) => ({ ...previous, [dbId]: { error: error.message } }));
      if (error.status === 409) void refresh();
    }
  };

  async function logout() {
    setLoggingOut(true);
    try {
      await api.logout();
      resetSession();
    } catch (failure) {
      if (failure.status === 401) resetSession();
      else notify(failure.message, true);
    } finally {
      setLoggingOut(false);
    }
  }

  if (!user) {
    return <Login booting={booting} bootError={bootError} retry={restore} onLogin={onLogin} />;
  }

  const admin = user.role === 'admin';
  const client = data.clients.find((item) => item.id === clientId);

  const open = (id, periods = []) => {
    const target = data.clients.find((item) => item.id === id);
    setClientId(id);
    setCardPeriods(periods);
    setBack(page);
    nav('client');
    if (target) loadCallsFor(target.dbId);
  };

  const take = async (id, expectedOwner) => {
    const target = data.clients.find((item) => item.id === id);
    if (!target || admin || !data.callList) return;
    try {
      await api.take(target.dbId, expectedOwner, data.callList.id);
      await refresh();
      notify(expectedOwner ? 'Вы стали ответственным за клиента' : 'Клиент взят в работу');
    } catch (error) {
      notify(error.message, true);
      await refresh();
    }
  };

  const publish = async (period, ids, threshold) => {
    await api.publishCallList(period, ids, threshold);
    notify('Список передан операторам');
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
      }, data.callList?.id);
      await refresh();
      await loadCallsFor(client.dbId);
      notify('Звонок сохранён');
      return true;
    } catch (error) {
      notify(error.message, true);
      if (error.status === 409) await refresh();
      return false;
    }
  };

  const handleImport = async (meta, file, preview = false) => {
    const result = await api.importFile(meta.kind, file, {
      preview, sheet: meta.sheet, date: meta.date, period: meta.period.replace('квартал', 'кв.'),
    });
    if (!preview && result.batch_id) void refresh();
    return result;
  };

  const title = page === 'client' ? client?.name || 'Карточка клиента' : menus.find(([id]) => id === page)?.[1];
  const subtitle = page === 'client' && client ? (client.inn ? 'Код КЦР ' + client.id + ' · ИНН ' + client.inn : 'Идентификатор ' + client.id) :
    subtitles[page];

  return <div className="app">
    <aside className="sidebar">
      <div className="brand"><div className="wordmark">КОНТУР</div><strong>Контроль документов</strong></div>
      <nav aria-label="Основная навигация">
        {menus.filter(([id]) => admin ? id !== 'today' : id === 'today').map(([id, label]) => <button key={id} type="button"
          className={page === id || (page === 'client' && back === id) ? 'active' : ''} aria-current={page === id ? 'page' : undefined} onClick={() => { if (id === 'clients') setImported(null); nav(id); }}>{label}</button>)}
      </nav>
      <div className="profile"><strong>{user.name}</strong><span>{user.label}</span>
        <button className="text-button" type="button" disabled={loggingOut} onClick={logout}>Выйти</button></div>
    </aside>
    <main className="main">
      <header className="topbar">
        <div><h1>{title}</h1><p>{subtitle}</p></div>
        {page === 'assistant' ? <Badge>Только для чтения</Badge> : <Button onClick={() => setHelp(true)}>Помощь</Button>}
      </header>
      {dataError && <div className="notice red" role="alert">Не удалось загрузить данные: {dataError} <Button onClick={refresh}>Повторить</Button></div>}
      {loading && <p className="muted">Обновляем данные…</p>}
      <div className="content" key={page}>
        {page === 'clients' && admin && <ClientList
          key={imported?.key || 'all'} imported={imported} clearImport={() => setImported(null)}
          clients={imported ? data.clients.filter((item) => imported.changes.has(item.id)) : data.clients}
          open={open} onQueue={(period) => { setQueuePeriod(period); nav('queue'); }} />}
        {page === 'queue' && admin && <Queue clients={data.clients} open={open} period={queuePeriod} setPeriod={setQueuePeriod} onPublish={publish} refresh={refresh} />}
        {page === 'imports' && admin && <ImportScreen openClients={(meta, report) => {
          setImported({ name: meta.name, period: meta.period, key: report.batch_id,
            changes: new Map(report.changes.map((item) => [item.kcr_code, item.snapshot_id])) });
          nav('clients');
        }} onImport={handleImport} />}
        {page === 'today' && !admin && <TodayScreen clients={data.clients} callList={data.callList} user={user} open={open} take={take} refresh={refresh} />}
        {page === 'assistant' && admin && <Assistant clients={data.clients} open={open} />}
        {page === 'client' && !client && !loading && <div className="notice">
          Карточка недоступна в текущем списке. <Button onClick={() => nav(back)}>Вернуться к списку</Button>
        </div>}
        {page === 'client' && client && <div className="stack">
          <div><Button onClick={() => nav(back)}>Назад к списку</Button></div>
          <ClientCard key={client.id} client={client} user={user} selectedPeriods={cardPeriods}
            historyState={historyState[client.dbId]}
            retryHistory={() => loadCallsFor(client.dbId)}
            take={take}
            save={saveCall}
            claim={(value) => {
              if (!admin) return;
              setData((previous) => ({ ...previous, clients: previous.clients.map((item) => item.dbId !== client.dbId ? item : {
                ...item, claims: [value, ...item.claims],
              }) }));
              notify('Претензия сохранена (демо)');
            }} />
        </div>}
      </div>
    </main>
    {notice && <div className="toast" role="status"><Badge tone={notice.error ? "red" : "green"}>{notice.error ? "Ошибка" : "Готово"}</Badge><strong>{notice.message}</strong></div>}
    {help && <Panel title="Помощь" modal onClose={() => setHelp(false)}>
      <p>{admin ? 'Начните с загрузки Excel или откройте список клиентов, чтобы подготовить обзвон.' : 'Откройте «Клиенты в работе», возьмите клиента и запишите результат контакта в карточке.'}</p>
      <p>Клиенты, срезы и звонки сохраняются в базе. ИИ-помощник использует локальную модель. Претензии доступны в деморежиме.</p>
      <div className="actions"><Button primary onClick={() => setHelp(false)}>Понятно</Button></div>
    </Panel>}
  </div>;
}

createRoot(document.getElementById('root')).render(<App />);
