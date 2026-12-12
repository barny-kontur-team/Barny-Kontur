import { useState } from 'react';
import { api } from './api';
import { TakeDialog } from './ClientScreens';
import { documentCount, documentPercent, periodLabel } from './periods';
import { Button, CallRestriction, ClientTypes, Field, Metric, Panel, Select, stageLabel } from './ui';
import { canCall, dateStatus, dateText, recommendation, stages, today } from './demo';

function CallForm({ client, close, onSave }) {
  const [form, setForm] = useState({ result: 'Дозвонились', comment: '', agreement: '', due: '', stage: client.stage, backdated: false, date: '' });
  const [errors, setErrors] = useState({});
  const [saving, setSaving] = useState(false);
  const set = (key, value) => {
    setForm((previous) => ({ ...previous, [key]: value }));
    setErrors((previous) => ({ ...previous, [key]: undefined }));
  };
  async function save(event) {
    event.preventDefault();
    if (saving) return;
    const invalid = {};
    if (!form.due) invalid.due = 'Укажите обещанный срок.';
    if (form.backdated && (!form.date || form.date > today)) invalid.date = 'Укажите фактическую дату, не позднее сегодняшней.';
    if (Object.keys(invalid).length) { setErrors(invalid); return; }
    setSaving(true);
    try {
      if (await onSave(form)) close();
      else setErrors({ save: 'Звонок не сохранён. Проверьте данные и попробуйте ещё раз.' });
    } finally {
      setSaving(false);
    }
  }
  return <Panel title="Записать звонок" subtitle={client.name + ' · КЦР ' + client.id} onClose={() => { if (!saving) close(); }}>
    <form className="stack" onSubmit={save} noValidate>
      <h3>Контакт</h3>
      <Field label="Результат контакта"><Select value={form.result} onChange={(value) => set('result', value)} options={['Дозвонились', 'Не дозвонились', 'Отказ']} /></Field>
      <Field label="Комментарий"><textarea rows="2" value={form.comment} onChange={(event) => set('comment', event.target.value)} /></Field>
      <Field label="Договорённость"><input value={form.agreement} onChange={(event) => set('agreement', event.target.value)} /></Field>
      <h3>Договорённость о документах</h3>
      <Field label="Обещанный срок *" error={errors.due}><input aria-invalid={!!errors.due} required type="date" value={form.due} onChange={(event) => set('due', event.target.value)} /></Field>
      <Field label="Следующий этап"><Select value={form.stage} onChange={(value) => set('stage', value)} options={stages} formatOption={stageLabel} /></Field>
      <label className="switch"><input type="checkbox" checked={form.backdated} onChange={(event) => {
        set('backdated', event.target.checked);
        if (!event.target.checked) setErrors((previous) => ({ ...previous, date: undefined }));
      }} /><span>Звонок задним числом</span></label>
      {form.backdated && <Field label="Фактическая дата звонка *" error={errors.date}><input aria-invalid={!!errors.date} required type="date" max={today} value={form.date} onChange={(event) => set('date', event.target.value)} /></Field>}
      {errors.save && <p className="notice red" role="alert">{errors.save}</p>}
      <div className="actions"><Button onClick={close} disabled={saving}>Отмена</Button><Button primary type="submit" disabled={saving || !!(errors.due || errors.date)}>Сохранить звонок</Button></div>
    </form>
  </Panel>;
}

function ClaimForm({ client, close, save }) {
  const [status, setStatus] = useState('Подготовлена');
  return <Panel title="Добавить претензию" subtitle={client.name} onClose={close}>
    <form className="stack" onSubmit={(event) => {
      event.preventDefault();
      const values = new FormData(event.currentTarget);
      const number = values.get('number').trim();
      if (number) save({ number, date: values.get('date'), status, sanction: values.get('sanction').trim() });
    }}>
      <Field label="Номер претензии"><input name="number" required pattern=".*\S.*" /></Field>
      <Field label="Дата"><input name="date" type="date" defaultValue={today} required /></Field>
      <Field label="Статус"><Select value={status} onChange={setStatus} options={['Подготовлена', 'Направлена', 'Получена клиентом']} /></Field>
      <Field label="Санкции"><input name="sanction" placeholder="Если применены" /></Field>
      <div className="actions"><Button onClick={close}>Отмена</Button><Button primary type="submit">Сохранить претензию</Button></div>
    </form>
  </Panel>;
}

function SummaryPanel({ client, selectedPeriods, close }) {
  const periods = Object.keys(client.periods).sort().reverse();
  const [period, setPeriod] = useState(selectedPeriods.length === 1 ? selectedPeriods[0].key : '');
  const [summary, setSummary] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  async function summarize(event) {
    event.preventDefault();
    setSummary(null);
    setError('');
    setBusy(true);
    try {
      setSummary(await api.clientSummary(client.dbId, period));
    } catch (failure) {
      setError(failure.message);
    } finally {
      setBusy(false);
    }
  }

  return <Panel title="Сводка ИИ" subtitle={client.name} onClose={close}>
    <form className="stack" onSubmit={summarize}>
      <Field label="Период срезов">
        <select value={period} disabled={busy} onChange={(event) => { setPeriod(event.target.value); setSummary(null); setError(''); }}>
          <option value="">Последние срезы</option>
          {periods.map((key) => <option key={key} value={key}>{periodLabel(key)}</option>)}
        </select>
      </Field>
      <Button primary type="submit" disabled={busy}>{busy ? 'Готовим сводку…' : 'Получить сводку'}</Button>
      {error && <p role="alert">{error}</p>}
      {summary && <div className="stack">
        <h3>Данные из карточки</h3>
        <p>Последний звонок {dateText(summary.facts.calls.last_call_date)}. Обещанный срок {dateText(summary.facts.calls.promised_date)}.</p>
        {summary.facts.snapshots.length > 0 && <ul>
          {summary.facts.snapshots.map((row) => <li key={row.slice_id}>
            {dateText(row.date)} · {documentCount(row)} · {documentPercent({ percent: row.share })} · {row.change}
          </li>)}
        </ul>}
        <h3>Вывод ИИ</h3>
        <p role="status" style={{ whiteSpace: 'pre-wrap' }}>{summary.answer}</p>
      </div>}
    </form>
  </Panel>;
}

export default function ClientCard({ client, user, save, take, claim, historyState, retryHistory, selectedPeriods }) {
  const [panel, setPanel] = useState('');
  const close = () => setPanel('');
  const snapshot = client.workSnapshot || client.snapshots[0];
  const last = client.calls[0];
  const admin = user.role === 'admin';
  const mayRecord = !admin && client.ownerId === user.id && canCall(client, 0);
  const events = [...client.snapshots.map((item) => ({ ...item, kind: 'snapshot' })),
    ...client.calls.map((item) => ({ ...item, kind: 'call' }))]
    .sort((a, b) => b.date.localeCompare(a.date) || Number(b.kind === 'call') - Number(a.kind === 'call'));
  return <div className="stack">
    <dl className="card client-overview">
      <div><dt className="muted">Тип клиента</dt><dd><ClientTypes types={client.types} /></dd></div>
      <div><dt className="muted">Этап работы</dt><dd>{stageLabel(client.stage)}</dd></div>
      <div><dt className="muted">Ответственный</dt><dd>{client.owner || 'Не назначен'}</dd></div>
      <div><dt className="muted">Ограничение обзвона</dt><dd><CallRestriction tags={client.tags} /></dd></div>
    </dl>
    <div className="metrics compact">
      {selectedPeriods.length ? selectedPeriods.map(({ key, snapshot: periodSnapshot }) =>
        <Metric key={key} label={periodLabel(key)} value={documentCount(periodSnapshot)}
          note={periodSnapshot && [documentPercent(periodSnapshot), dateText(periodSnapshot.date), periodSnapshot.trend].join(' · ')} />) : <>
        <Metric label="Не передано" value={documentCount(snapshot)}
          note={snapshot && documentPercent(snapshot) + ' · ' + snapshot.trend} />
        <Metric label="Прошлый срез" value={documentCount(client.snapshots[1])} />
      </>}
      <Metric label="Обещанный срок" value={dateText(client.due)} note={dateStatus(client.due)} />
    </div>
    <div className="split card-split">
      <div className="stack">
        <section className="card"><h2>Текущая договорённость</h2><p>{last?.agreement || 'Договорённость пока не зафиксирована.'}</p>{last && <p>Последний контакт: {dateText(last.date)} · {last.author}</p>}</section>
        <section className="card"><h2>История клиента</h2>
          {historyState?.loading && <p>Обновляем историю звонков…</p>}
          {historyState?.error && <div className="notice red" role="alert">{historyState.error} <Button onClick={retryHistory}>Повторить</Button></div>}
          <ul className="timeline">{events.map((event) => <li key={event.kind + '-' + (event.id ?? event.date)}>
            <strong>{dateText(event.date)}{event.time && ' · ' + event.time} · {event.kind === 'call' ? 'Звонок' : 'Срез'}{event.period && ' · ' + event.period}</strong>
            {event.kind === 'call' ? <><p>{event.result} · {event.author}</p>{event.agreement && <p>{event.agreement}</p>}{event.comment && <p>{event.comment}</p>}<p>Обещанный срок: {dateText(event.due)}</p></> :
              <p>{documentCount(event)} не передано · {event.trend}</p>}
          </li>)}</ul>
        </section>
      </div>
      <aside className="stack">
        <section className="card"><h2>Сводка перед звонком</h2><p>{recommendation(client)}</p><Button disabled={historyState?.loading || !!historyState?.error} onClick={() => setPanel('summary')}>Сводка ИИ</Button></section>
        <section className="card"><h2>Действия</h2><div className="row wrap">
          {!admin && <Button primary disabled={!mayRecord} onClick={() => setPanel('call')}>Зафиксировать звонок</Button>}
          {!admin && client.ownerId !== user.id && canCall(client, 0) && <Button onClick={() => setPanel('take')}>{client.ownerId ? 'Перехватить' : 'Взять в работу'}</Button>}
          {admin && <Button onClick={() => setPanel('claim')}>Добавить претензию</Button>}
        </div>{!admin && client.ownerId && client.ownerId !== user.id && <p>Ответственный — {client.owner}.</p>}
          {!canCall(client, 0) && <p>{recommendation(client)}</p>}</section>
        <section className="card"><h2>Претензии и санкции · демо</h2>{client.claims.length ? client.claims.map((item, index) => <div className="inset" key={index}><strong>{item.number} · {dateText(item.date)}</strong><p>{item.status}. {item.sanction || 'Санкции не применены.'}</p></div>) : <p>Демонстрационных претензий нет.</p>}</section>
      </aside>
    </div>
    {panel === 'call' && <CallForm client={client} close={close} onSave={save} />}
    {panel === 'claim' && admin && <ClaimForm client={client} close={close} save={(value) => { claim(value); close(); }} />}
    {panel === 'summary' && <SummaryPanel client={client} selectedPeriods={selectedPeriods} close={close} />}
    {panel === 'take' && !admin && <TakeDialog client={client} onTake={take} onClose={close} />}
  </div>;
}
