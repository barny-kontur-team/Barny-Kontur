import { useEffect, useRef, useState } from 'react';
import { Badge, Button, ClientTypes, Field, Metric, Select, Table } from './ui';
import { dateText, inspectRows, today } from './demo';
import { api } from './api';
import { periodKey, periodLabel } from './periods';

const quarters = ['I', 'II', 'III', 'IV'];
const snapshotMode = 'Срез документов';
const clientMode = 'Справочник клиентов';
const sampleNames = ['С ошибками строк', 'С дубликатом'];
const sampleClients = [{ id: '1000001', name: 'Клиент 1' }, { id: '1000003', name: 'Клиент 2' }];

function downloadErrors(errors) {
  const escape = (value) => {
    const cell = String(value ?? '');
    return '"' + (/^[\s]*[=+@-]|^[\t\r\n]/.test(cell) ? "'" : '') + cell.replaceAll('"', '""') + '"';
  };
  const csv = ['Строка;Код КЦР;Причина', ...errors.map(({ row, kcr_code, reason }) =>
    [row, kcr_code, reason].map(escape).join(';'))].join('\r\n');
  const url = URL.createObjectURL(new Blob(['\uFEFF', csv], { type: 'text/csv;charset=utf-8' }));
  const link = document.createElement('a');
  link.href = url;
  link.download = 'отчёт-ошибок.csv';
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function demoReport(duplicate) {
  const rows = [['Код КЦР', 'Всего документов', 'Не передано документов'], ['1000001', 30, 1], ['1000003', 10, 0],
    duplicate ? ['1000001', 30, 1] : ['9990001', 20, 3], [null, 12, 2]];
  const report = inspectRows(rows, sampleClients);
  const errors = report.errors.map(({ row, id, reason }) => ({ row, kcr_code: id, reason }));
  if (duplicate) errors.unshift({ row: 2, kcr_code: '1000001', reason: 'Повтор кода КЦР в одном файле' });
  return {
    status: duplicate ? 'REJECTED' : 'PREVIEW',
    message: duplicate ? 'В файле повторяется код КЦР.' : null,
    count: report.count, created: duplicate ? 0 : report.accepted.length, updated: 0, unchanged: 0,
    error_count: errors.length, errors,
    changes: duplicate ? [] : report.accepted.map(({ id, missing }) => ({
      kcr_code: id, client: sampleClients.find((client) => client.id === id).name,
      after_missing_documents: missing, dynamics_name: 'Нет сравнения',
    })),
  };
}

function valueText(value) {
  if (value == null) return '—';
  if (typeof value === 'boolean') return value ? 'Да' : 'Нет';
  return value;
}

function Changes({ changes, snapshots, done }) {
  const headers = ['Код КЦР', 'Клиент', snapshots ? 'Непереданные документы, было → стало' : 'Поля, было → стало'];
  if (snapshots && done) headers.push('Тип клиента', 'Новая динамика');
  return <Table headers={headers} pageSize={50} label="Изменения по клиентам">
    {changes.map((change) => <tr key={change.kcr_code}>
      <td>{change.kcr_code}</td>
      <td>{change.client}</td>
      <td>{snapshots
        ? <>{valueText(change.before_missing_documents)} → {change.after_missing_documents}
          {change.previous_snapshot_date && <div className="muted">Предыдущий срез {dateText(change.previous_snapshot_date)}</div>}</>
        : change.fields.map(({ field, before, after }) => before !== after &&
          <div key={field}><strong>{field}</strong>{' · '}{valueText(before)} → {valueText(after)}</div>)}</td>
      {snapshots && done && <><td><ClientTypes types={change.client_types} /></td>
        <td><Badge>{change.dynamics_name}</Badge></td></>}
    </tr>)}
  </Table>;
}

export default function ImportScreen({ onImport, openClients }) {
  const [mode, setMode] = useState(snapshotMode);
  const [quarter, setQuarter] = useState('IV');
  const [year, setYear] = useState('2026');
  const [date, setDate] = useState('2026-11-20');
  const [source, setSource] = useState(null);
  const [sheet, setSheet] = useState('');
  const [sheets, setSheets] = useState([]);
  const [view, setView] = useState(null);
  const [message, setMessage] = useState('');
  const [busy, setBusy] = useState(false);
  const input = useRef(null);
  const [batches, setBatches] = useState([]);
  const [historyError, setHistoryError] = useState('');
  const [historyLoading, setHistoryLoading] = useState(true);

  async function loadHistory() {
    setHistoryLoading(true);
    setHistoryError('');
    try {
      setBatches((await api.imports()).batches);
    } catch (error) {
      setHistoryError(error.message);
    } finally {
      setHistoryLoading(false);
    }
  }

  useEffect(() => { void loadHistory(); }, []);

  async function openBatch(id) {
    setBusy(true);
    setHistoryError('');
    try {
      const { meta, report } = await api.importDetails(id);
      setMessage('');
      setView({ meta, report, done: true });
    } catch (error) {
      setHistoryError(error.message);
    } finally {
      setBusy(false);
    }
  }

  function choose(file) {
    setMessage('');
    setSource(null);
    setSheets([]);
    setSheet('');
    if (!file) return;
    if (!/\.xlsx$/i.test(file.name) || file.size > 10 * 1024 * 1024) {
      setMessage('Выберите файл .xlsx размером до 10 МБ.');
      return;
    }
    setSource({ file, name: file.name });
  }

  async function inspect(event) {
    event.preventDefault();
    if (!source || busy) return;
    setMessage('');
    setBusy(true);
    const kind = mode === clientMode ? 'clients' : 'snapshots';
    const meta = { name: source.name, kind, sheet, demo: !source.file,
      date: kind === 'snapshots' ? date : '', period: kind === 'snapshots' ? quarter + ' квартал ' + year : '' };
    try {
      const report = source.file ? await onImport(meta, source.file, true) : demoReport(source.duplicate);
      if (report.sheets?.length) {
        setSheets(report.sheets);
        setMessage(report.message);
      } else {
        setView({ meta, report, done: false });
      }
    } catch (error) {
      setMessage(error.message);
    } finally {
      setBusy(false);
    }
  }

  async function commit() {
    if (busy) return;
    const { meta, report } = view;
    setBusy(true);
    setMessage('');
    try {
      const result = meta.demo ? { ...report, status: 'PARTIAL' } : await onImport(meta, source.file);
      setView({ meta, report: result, done: true });
      if (result.batch_id) void loadHistory();
    } catch (error) {
      if (error.detail?.status === 'REJECTED') setView({ meta, report: error.detail, done: false });
      else setMessage(error.message);
    } finally {
      setBusy(false);
    }
  }

  const { done, report, meta } = view || {};
  const step = done ? 2 : view ? 1 : 0;
  const rejected = report?.status === 'REJECTED';
  const saveCount = report ? report.created + report.updated : 0;
  return <>
    <nav className="tabs steps" aria-label="Шаги загрузки">{['1 Параметры', '2 Предпросмотр', '3 Результат'].map((item, index) =>
      <span key={item} className={index === step ? 'selected' : ''} aria-current={index === step ? 'step' : undefined}>{item}</span>)}</nav>
    {message && <p className="notice red" role="alert">{message}</p>}
    {!view ? <div className="split">
      <form className="card" onSubmit={inspect}>
        <h2>Импорт Excel</h2>
        <Field label="Тип файла"><Select disabled={busy} value={mode} onChange={(value) => { setMode(value); choose(null); }}
          options={[snapshotMode, clientMode]} /></Field>
        {mode === snapshotMode && <>
          <div className="row wrap">
            <Field label="Квартал"><Select value={quarter} onChange={setQuarter} options={quarters} disabled={busy} /></Field>
            <Field label="Год отчётного периода"><input type="number" min="1000" max="9999" required value={year}
              onChange={(event) => setYear(event.target.value)} disabled={busy} /></Field>
          </div>
          <Field label="Дата среза"><input type="date" required max={today} value={date}
            onInvalid={({ currentTarget }) => {
              if (currentTarget.validity.rangeOverflow) setMessage('Дата среза не может быть позже сегодняшней.');
            }}
            onChange={(event) => { setDate(event.target.value); setMessage(''); }} disabled={busy} /></Field>
        </>}
        <div className="field"><span>Excel-файл</span>
          <input ref={input} type="file" accept=".xlsx" hidden onChange={(event) => { choose(event.target.files[0]); event.target.value = ''; }} />
          <button type="button" className="dropzone" disabled={busy} onClick={() => input.current.click()} onDragOver={(event) => event.preventDefault()}
            onDrop={(event) => { event.preventDefault(); if (!busy) choose(event.dataTransfer.files[0]); }}>
            <strong>{source?.name || 'Перетащите .xlsx сюда или выберите файл'}</strong><small>До 10 МБ</small>
          </button>
        </div>
        {!!sheets.length && <Field label="Лист Excel"><Select value={sheet} onChange={setSheet} options={sheets}
          empty="Выберите лист" required disabled={busy} /></Field>}
        <div className="between"><Button disabled={busy} onClick={() => input.current.click()}>Выбрать файл</Button>
          <Button type="submit" primary disabled={!source || busy || (sheets.length > 0 && !sheet)}>{busy ? 'Проверяем…' : 'Предпросмотр'}</Button></div>
      </form>
      <aside className="card stack">
        <h2>Требования к файлу</h2>
        <ul>
          <li>{mode === clientMode ? 'Код КЦР, ИНН, Название организации или отдельный список с одним столбцом «Идентификатор».' : '«Не передано документов» и один ключ — «Код КЦР» из справочника или «Идентификатор».'}</li>
          {mode === snapshotMode && <li>Для обезличенного среза справочник не нужен. Оставьте только идентификатор и количества документов. До 61 символа, ведущие нули сохраняйте как текст. При подтверждении появятся карточки с префиксом ID:.</li>}
          {mode === snapshotMode && <li>В первом срезе клиента за квартал укажите «Документов всего».</li>}
          <li>При повторе кода или идентификатора файл отклоняется целиком.</li>
        </ul>
        {mode === snapshotMode && <><h3>Демо · примеры срезов</h3>
          <div className="row wrap">{sampleNames.map((name, index) => <Button disabled={busy} key={name} onClick={() => {
            choose(null);
            setSource({ name: 'Демо · ' + name, duplicate: index === 1 });
          }}>{name}</Button>)}</div></>}
        <h3>История загрузок</h3>
        {historyLoading && <p>Загружаем историю…</p>}
        {historyError && <p className="notice red" role="alert">{historyError} <Button onClick={loadHistory}>Повторить</Button></p>}
        {batches.map((batch) => <div className="inset" key={batch.id}>
          <strong>{batch.name}</strong>
          <div className="muted">{dateText(batch.imported_at)}
            {batch.period && ' · ' + periodLabel(periodKey(batch.period))}
            {batch.error_count != null && ` · строк с ошибками: ${batch.error_count}`}</div>
          {batch.has_report ? <Button disabled={busy} onClick={() => openBatch(batch.id)}>Открыть отчёт</Button> :
            <div className="muted">Подробный отчёт недоступен</div>}
        </div>)}
        {!historyLoading && !historyError && !batches.length && <p>Загрузок пока нет.</p>}
      </aside>
    </div> : <section className="card stack">
      <div className="between">
        <div><h2>{done ? 'Импорт завершён' : rejected ? 'Файл отклонён' : 'Предварительный просмотр'}</h2>
          <p>{meta.name}{meta.sheet && ' · ' + meta.sheet}{meta.date && ' · ' + periodLabel(periodKey(meta.period)) + ' · ' + dateText(meta.date)}</p></div>
        {meta.demo && <Badge>Демо</Badge>}
      </div>
      <div className="metrics">
        <Metric label="Строк в файле" value={report.count} />
        {done && <Metric label="Сохранено строк" value={saveCount} />}
        <Metric label={done ? 'Добавлено' : 'Будет добавлено'} value={report.created} />
        <Metric label={done ? 'Обновлено' : 'Будет обновлено'} value={report.updated} />
        <Metric label="Строк с ошибками" value={report.error_count} />
        {report.unchanged > 0 && <Metric label="Без изменений" value={report.unchanged} />}
      </div>
      {report.message && <p className="notice red" role="alert">{report.message}</p>}
      {!done && !rejected && !saveCount && <p>Все данные из файла уже совпадают со справочником.</p>}
      {!rejected && !!report.error_count && <p className="notice">{done ? 'Строки с ошибками пропущены.' : 'Будут сохранены только строки без ошибок.'}</p>}
      {!!report.errors.length && <section className="stack">
        <div className="between"><h3>Ошибки импорта</h3><Button onClick={() => downloadErrors(report.errors)}>Скачать ошибки CSV</Button></div>
        <Table headers={['Строка Excel', 'Код КЦР', 'Причина']} pageSize={50} label="Ошибки импорта">
          {report.errors.map(({ row, kcr_code, reason }) => <tr key={row}><td>{row}</td><td>{kcr_code || '—'}</td><td>{reason}</td></tr>)}
        </Table>
      </section>}
      {!!report.changes.length && <section className="stack">
        <h3>Изменения по клиентам</h3>
        <Changes changes={report.changes} snapshots={meta.kind === 'snapshots'} done={done} />
      </section>}
      <div className="between">
        <Button disabled={busy} onClick={() => { if (done) choose(null); setView(null); setMessage(''); }}>
          {done ? 'Новая загрузка' : 'Назад к файлу'}</Button>
        {done ? <Button primary onClick={() => openClients(meta, report)} disabled={meta.demo || !report.changes.length}>Показать клиентов из загрузки</Button> :
          !rejected && saveCount > 0 && <Button disabled={busy} primary onClick={commit}>
            {busy ? 'Сохраняем…' : 'Сохранить строки (' + saveCount + ')'}</Button>}
      </div>
    </section>}
  </>;
}
