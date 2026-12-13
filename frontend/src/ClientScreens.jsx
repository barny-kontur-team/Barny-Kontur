import { useEffect, useState } from 'react';
import { availablePeriods, documentCount, documentPercent, periodKey, periodLabel } from './periods';
import { api } from './api';
import { Badge, Button, CallRestriction, ClientTypes, Field, Metric, Panel, Select, stageLabel, Table } from './ui';
import { canCall, clientTags, clientTypes, dateStatus, dateText, dynamics, stages } from './demo';

function ClientLink({ client, open }) {
  return <button type="button" className="text-button" onClick={(event) => { event.stopPropagation(); open(client.id); }}>{client.name}</button>;
}

function matches(client, { query = '', trend, type, tag }, snapshot = client.snapshots[0]) {
  const needle = query.trim().toLowerCase();
  return (!needle || [client.name, client.id, client.inn].some((value) => value.toLowerCase().includes(needle)))
    && (!trend || trend === snapshot?.trend)
    && (!type || client.types.includes(type))
    && (!tag || client.tags.includes(tag));
}

function Filters({ query, setQuery, trend, setTrend, type, setType, tag, setTag, showTags = true }) {
  return <div className="row wrap client-filters">
    <input className="search" aria-label="Поиск клиентов" placeholder="Поиск по коду КЦР или ИНН" value={query} onChange={(event) => setQuery(event.target.value)} />
    <Select aria-label="Динамика" value={trend} onChange={setTrend} options={dynamics} empty="Динамика" />
    <Select aria-label="Тип клиента" value={type} onChange={setType} options={clientTypes} empty="Тип клиента" />
    {showTags && <Select aria-label="Ограничения обзвона" value={tag} onChange={setTag} options={clientTags} empty="Ограничения обзвона"
      formatOption={(option) => option === "Не работать" ? "Запрет из справочника" : stageLabel(option)} />}
  </div>;
}

function filterKey(filters) {
  return JSON.stringify([filters.query, filters.trend, filters.type, filters.tag]);
}

function useFilters() {
  const [query, setQuery] = useState('');
  const [trend, setTrend] = useState('');
  const [type, setType] = useState('');
  const [tag, setTag] = useState('');
  return { query, setQuery, trend, setTrend, type, setType, tag, setTag };
}

export function ClientList({ clients, open, onQueue, imported, clearImport }) {
  const filters = useFilters();
  const periods = availablePeriods(clients);
  const years = [...new Set(periods.map((key) => key.slice(0, 4)))];
  const [pickedYear, setYear] = useState('');
  const [pickedPeriod, setPeriod] = useState(null);
  const importPeriod = periodKey(imported?.period);
  const year = pickedYear || importPeriod.slice(0, 4) || years[0] || '';
  const inYear = periods.filter((period) => period.startsWith(year));
  const period = pickedPeriod ?? (importPeriod || inYear[0] || '');
  const displayed = period ? [period] : [...inYear].reverse();
  function snapshotFor(client, key) {
    const importedSnapshot = imported?.changes.get(client.id);
    if (importedSnapshot != null && key === importPeriod) {
      return client.snapshots.find((snapshot) => snapshot.id === importedSnapshot);
    }
    return client.periods[key];
  }

  const filtered = clients.filter((client) =>
    matches(client, { ...filters, trend: '' }) && (!filters.trend ||
      displayed.some((key) => snapshotFor(client, key)?.trend === filters.trend)
    )
  );

  return <div className="stack">
    {imported && <div className="notice between wrap">
      <span>Клиенты из загрузки «{imported.name}»</span><Button onClick={clearImport}>Показать всех клиентов</Button>
    </div>}
    <div className="between wrap">
      <div className="row wrap">
        <Field label="Год"><Select value={year} options={years} empty={!years.length ? 'Нет срезов' : undefined} disabled={!years.length}
          onChange={(value) => { setYear(value); setPeriod(''); }} /></Field>
        <Field label="Отчётный период"><select value={period} disabled={!inYear.length} onChange={(event) => setPeriod(event.target.value)}>
          <option value="">Весь год по кварталам</option>
          {inYear.map((key) => <option key={key} value={key}>{periodLabel(key)}</option>)}
        </select></Field>
      </div>
      <Button primary onClick={() => onQueue(period)}>Сформировать список</Button>
    </div>
    <div className="between wrap"><Filters {...filters} /><span>Найдено: {filtered.length}</span></div>
    <Table key={period + year + filterKey(filters)} pageSize={50} headers={['Код КЦР', 'Организация', 'Тип клиента', 'Этап работы', 'Ограничение обзвона', ...displayed.map(periodLabel)]} label="Клиенты" empty={!filtered.length}>
      {filtered.map((client) => {
        const openForPeriod = () => open(client.id, displayed.map((key) => ({ key, snapshot: snapshotFor(client, key) })));
        return <tr key={client.id} onClick={openForPeriod} className="clickable">
          <td>{client.id}</td><td><ClientLink client={client} open={openForPeriod} /></td>
          <td><ClientTypes types={client.types} /></td>
          <td>{stageLabel(client.stage)}</td>
          <td><CallRestriction tags={client.tags} /></td>
          {displayed.map((key) => {
            const snapshot = snapshotFor(client, key);
            return <td key={key}>{snapshot ? <>
              <div className="nowrap">{documentCount(snapshot)} · {documentPercent(snapshot)}</div>
              <div className="muted">{dateText(snapshot.date)}</div>
              <Badge>{snapshot.trend}</Badge>
            </> : 'Нет данных'}</td>;
          })}
        </tr>;
      })}
    </Table>
  </div>;
}

function ownership(client, user) {
  if (!client.ownerId) return 'Свободные';
  return client.ownerId === user.id ? 'Мои' : 'У коллег';
}

export function TakeDialog({ client, onTake, onClose }) {
  const [busy, setBusy] = useState(false);
  async function confirm() {
    setBusy(true);
    try {
      await onTake(client.id, client.ownerId);
      onClose();
    } finally {
      setBusy(false);
    }
  }
  return <Panel modal title={client.ownerId ? 'Перехватить клиента' : 'Взять в работу'}
    subtitle={client.name} onClose={() => { if (!busy) onClose(); }}>
    <p>{client.ownerId ? `Сейчас ответственный — ${client.owner}. После подтверждения клиент перейдёт к вам.`
      : 'Клиент закрепится за вами после подтверждения.'}</p>
    <div className="actions"><Button disabled={busy} onClick={onClose}>Отмена</Button>
      <Button primary disabled={busy} onClick={confirm}>Подтвердить</Button></div>
  </Panel>;
}

export function TodayScreen({ clients, callList, user, open, take, refresh }) {
  const filters = useFilters();
  const [tab, setTab] = useState('Все');
  const [pending, setPending] = useState(null);
  const tabs = ['Все', 'Свободные', 'Мои', 'У коллег'];
  const filtered = clients.filter((client) => matches(client, filters, client.workSnapshot));
  const shown = filtered.filter((client) => tab === 'Все' || ownership(client, user) === tab);

  return <div className="stack">
    <div className="between wrap">
      <strong>{callList ? `${periodLabel(callList.period)} · ${callList.count} в списке` : 'Список пока не передан'}</strong>
      <Button onClick={refresh}>Обновить список</Button>
    </div>
    {callList && <>
      <div className="tabs" aria-label="Ответственные">{tabs.map((name) =>
        <Button key={name} aria-pressed={tab === name} primary={tab === name} onClick={() => setTab(name)}>
          {name} · {name === 'Все' ? filtered.length : filtered.filter((client) => ownership(client, user) === name).length}
        </Button>)}</div>
      <Filters {...filters} />
      <Table key={tab + callList.id + filterKey(filters)} pageSize={50} headers={['Клиент', 'Непереданные документы', 'Тип клиента', 'Динамика', 'Этап работы', 'Ограничение обзвона', 'Ответственный', 'Обещанный срок', 'Действие']}
        label="Клиенты в работе" empty={!shown.length}>
        {shown.map((client) => <tr key={client.id} onClick={() => open(client.id)} className="clickable">
          <td><ClientLink client={client} open={open} /><div className="muted">{client.id}</div></td>
          <td>{documentCount(client.workSnapshot)} · {documentPercent(client.workSnapshot)}</td>
          <td><ClientTypes types={client.types} /></td><td><Badge>{client.workSnapshot?.trend || 'Нет данных'}</Badge></td>
          <td>{stageLabel(client.stage)}</td><td><CallRestriction tags={client.tags} /></td><td>{client.owner || 'Свободен'}</td>
          <td className="nowrap">{dateText(client.due)}{client.due && <div className="muted">{dateStatus(client.due)}</div>}</td>
          <td>{client.ownerId === user.id ? <Badge tone="green">В работе у вас</Badge> :
            <Button primary={!client.ownerId} disabled={!canCall(client, 0)} onClick={(event) => {
              event.stopPropagation(); setPending(client);
            }}>{client.ownerId ? 'Перехватить' : 'Взять в работу'}</Button>}</td>
        </tr>)}
      </Table>
    </>}
    {pending && <TakeDialog client={pending} onTake={take} onClose={() => setPending(null)} />}
  </div>;
}

function PublicationDetails({ item, close }) {
  return <Panel title={item.current ? 'Текущий список на обзвон' : 'Переданный список на обзвон'}
    subtitle={`${periodLabel(item.period)} · ${item.count} клиентов`} onClose={close}>
    <Table pageSize={50} headers={['Код КЦР', 'Клиент', 'Непереданные документы', 'Доля', 'Дата среза']} label="Состав списка">
      {item.members.map((member) => <tr key={member.client_id}>
        <td>{member.kcr_code}</td><td>{member.name}</td><td>{member.missing}</td>
        <td>{documentPercent(member)}</td><td>{dateText(member.date)}</td>
      </tr>)}
    </Table>
  </Panel>;
}

export function Queue({ clients, open, period, setPeriod, onPublish, refresh }) {
  const filters = useFilters();
  const periods = availablePeriods(clients);
  const selectedPeriod = period || periods[0] || '';
  const [threshold, setThreshold] = useState('5');
  const [stage, setStage] = useState('');
  const [checked, setChecked] = useState(() => new Set());
  const [preview, setPreview] = useState(null);
  const [lists, setLists] = useState([]);
  const [details, setDetails] = useState(null);
  const [historyError, setHistoryError] = useState('');
  const [publishError, setPublishError] = useState('');
  const [busy, setBusy] = useState(false);

  async function loadHistory() {
    setHistoryError('');
    try {
      setLists((await api.callLists()).lists);
    } catch (error) {
      setHistoryError(error.message);
    }
  }

  useEffect(() => { void loadHistory(); }, []);
  const visible = clients.filter((client) => {
    const snapshot = client.periods[selectedPeriod];
    return snapshot && snapshot.percent != null && snapshot.missing > 0
      && (snapshot.novice || snapshot.percent >= Number(threshold))
      && !client.tags.some((tag) => clientTags.includes(tag))
      && (!client.due || (snapshot.date >= client.due && snapshot.date > client.lastCallDate))
      && (!stage || stage === client.stage) && matches(client, filters, snapshot);
  });
  const selected = visible.filter((client) => checked.has(client.id));
  const allSelected = visible.length > 0 && selected.length === visible.length;
  const clear = () => setChecked(new Set());
  const changeFilter = (set) => (value) => { set(value); clear(); };
  const filterProps = { ...filters, setQuery: changeFilter(filters.setQuery), setTrend: changeFilter(filters.setTrend),
    setType: changeFilter(filters.setType) };

  async function publish() {
    setBusy(true);
    try {
      await onPublish(preview.period, preview.snapshotIds, preview.threshold);
      setPreview(null);
      clear();
      await loadHistory();
    } catch (error) {
      setPublishError(error.message);
    } finally {
      setBusy(false);
    }
  }

  async function viewPublication(id) {
    setHistoryError('');
    try {
      setDetails(await api.callList(id));
    } catch (error) {
      setHistoryError(error.message);
    }
  }

  function previewSelection() {
    setPublishError('');
    setPreview({ period: selectedPeriod, threshold: Number(threshold),
      snapshotIds: selected.map((client) => client.periods[selectedPeriod].id), clients: selected });
  }

  return <div className="stack">
    <section className="card stack">
      <h2>Условия выборки</h2>
      <div className="row wrap">
        <Field label="Отчётный период"><select value={selectedPeriod} disabled={!periods.length}
          onChange={(event) => changeFilter(setPeriod)(event.target.value)}>
          {!periods.length && <option value="">Нет срезов</option>}
          {periods.map((key) => <option key={key} value={key}>{periodLabel(key)}</option>)}
        </select></Field>
        <Field label="Доля непереданных, от %"><input type="number" min="0" max="100" step="any"
          value={threshold} onChange={(event) => changeFilter(setThreshold)(event.target.value)} /></Field>
        <Field label="Этап"><Select value={stage} onChange={changeFilter(setStage)} options={stages} empty="Все этапы" formatOption={stageLabel} /></Field>
      </div>
      <Filters {...filterProps} showTags={false} />
    </section>
    <div className="between wrap">
      <strong>Найдено: {visible.length} · выбрано: {selected.length}</strong>
      <div className="row wrap"><Button disabled={!visible.length} onClick={() =>
        setChecked(allSelected ? new Set() : new Set(visible.map((client) => client.id)))}>
        {allSelected ? 'Снять выбор' : 'Выбрать всех по фильтрам'}</Button>
        <Button primary disabled={!selected.length || Number(threshold) < 0 || Number(threshold) > 100} onClick={previewSelection}>Предпросмотр списка</Button></div>
    </div>
    <Table key={JSON.stringify([selectedPeriod, threshold, stage, filterKey(filters)])} pageSize={50} headers={['Выбор', 'Код КЦР', 'Клиент', 'Непереданные документы', 'Тип клиента', 'Динамика', 'Этап работы']}
      label="Список на обзвон" empty={!visible.length}>
      {visible.map((client) => {
        const snapshot = client.periods[selectedPeriod];
        return <tr key={client.id}><td><input aria-label={`Выбрать ${client.name}`} type="checkbox" checked={checked.has(client.id)}
          onChange={(event) => setChecked((previous) => {
            const updated = new Set(previous);
            if (event.target.checked) updated.add(client.id);
            else updated.delete(client.id);
            return updated;
          })} /></td>
          <td>{client.id}</td><td><ClientLink client={client} open={open} /></td>
          <td>{documentCount(snapshot)} · {documentPercent(snapshot)}<div className="muted">{dateText(snapshot.date)}</div></td>
          <td><ClientTypes types={client.types} /></td><td><Badge>{snapshot.trend}</Badge></td><td>{stageLabel(client.stage)}</td>
        </tr>;
      })}
    </Table>
    <section className="card stack">
      <h2>Переданные списки</h2>
      {historyError && <p className="notice red" role="alert">{historyError} <Button onClick={loadHistory}>Повторить</Button></p>}
      <Table headers={['Передан', 'Период', 'Клиенты', 'Статус', 'Состав']} label="История списков" empty={!lists.length}>
        {lists.map((item) => <tr key={item.id}>
          <td>{dateText(item.published_at)}</td><td>{periodLabel(item.period)}</td><td>{item.count}</td>
          <td>{item.current ? <Badge tone="green">Текущий</Badge> : 'Архив'}</td>
          <td><Button onClick={() => viewPublication(item.id)}>Открыть список</Button></td>
        </tr>)}
      </Table>
    </section>
    {preview && <Panel title="Предпросмотр списка" subtitle={`${periodLabel(preview.period)} · ${preview.clients.length} клиентов`}
      onClose={() => { if (!busy) setPreview(null); }}>
      <div className="stack">
        <p>После передачи этот список станет текущим для всех операторов.</p>
        <div className="actions"><Button disabled={busy} onClick={() => setPreview(null)}>Вернуться</Button>
          <Button primary disabled={busy} onClick={publish}>{busy ? 'Передаём…' : 'Передать на обзвон'}</Button></div>
        {publishError && <p className="notice red" role="alert">{publishError} <Button onClick={() => {
          setPreview(null); clear(); void refresh();
        }}>Вернуться и обновить</Button></p>}
        <Table pageSize={50} headers={['Код КЦР', 'Клиент', 'Непереданные документы']} label="Клиенты к передаче">
          {preview.clients.map((client) => <tr key={client.id}><td>{client.id}</td><td>{client.name}</td>
            <td>{documentCount(client.periods[preview.period])} · {documentPercent(client.periods[preview.period])}</td></tr>)}
        </Table>
      </div>
    </Panel>}
    {details && <PublicationDetails item={details} close={() => setDetails(null)} />}
  </div>;
}

export function Assistant({ clients, open }) {
  const [criteria, setCriteria] = useState({});
  const [query, setQuery] = useState('');
  const [result, setResult] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function search(event) {
    event.preventDefault();
    setBusy(true);
    setError('');
    try {
      const response = await api.searchClients(query.trim(), criteria);
      setResult({
        ...response,
        choose_dates: response.choose_dates || Boolean(criteria.started_from),
        claim_statuses: response.claim_statuses || result?.claim_statuses,
      });
    } catch (failure) {
      setResult(null);
      setCriteria({});
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  const codes = new Set(result?.codes);
  const found = clients.filter((client) => codes.has(client.id));
  return <section className="card stack">
    <h2>Подбор клиентов по запросу</h2>
    <form className="row wrap" onSubmit={search}>
      <input className="grow" aria-label="Условия отбора" value={query} maxLength={400}
        disabled={busy} onChange={(event) => {
          setQuery(event.target.value);
          setResult(null);
          setError('');
          setCriteria({});
        }} placeholder="Например, клиенты с остатком больше 25%" />
      {result?.choose_dates && <>
        <Field label="Начало периода"><input type="date" required disabled={busy}
          value={criteria.started_from || ''} onChange={e => setCriteria({ ...criteria, started_from: e.target.value })} /></Field>
        <Field label="Конец периода"><input type="date" required disabled={busy} min={criteria.started_from}
          value={criteria.started_to || ''} onChange={e => setCriteria({ ...criteria, started_to: e.target.value })} /></Field>
      </>}
      {result?.claim_statuses && <Field label="Статус претензии">
        <Select required disabled={busy} value={criteria.claim_status || ''} empty="Выберите статус"
          options={result.claim_statuses} onChange={claim_status => setCriteria({ claim_status })} />
      </Field>}
      <Button primary type="submit" disabled={busy || !query.trim()}>{busy ? 'Подбираем…' : 'Найти'}</Button>
    </form>
    {error && <p role="alert">{error}</p>}
    {result && !busy && <>
      {result.message ? <p>{result.message}</p> : <>
        <ul>{result.conditions.map((condition) => <li key={condition}>{condition}</li>)}</ul>
        <p>Найдено: {found.length}</p>
        <Table label="Результаты подбора" headers={result.details ? ['Код КЦР', 'Клиент', 'Начало и этап цикла'] : ['Код КЦР', 'Клиент']} empty={!found.length} pageSize={50}>
          {found.map((client) => <tr key={client.id}><td>{client.id}</td><td><ClientLink client={client} open={open} /></td>
            {result.details && <td>{result.details[client.id].join(' · ')}</td>}</tr>)}
        </Table>
      </>}
    </>}
  </section>;
}
