import { useEffect, useRef, useState } from 'react';

export function Button({ primary, danger, className = '', type = 'button', ...props }) {
  return <button type={type} className={`button ${primary ? 'primary' : ''} ${danger ? 'danger-button' : ''} ${className}`} {...props} />;
}

export function Badge({ children, tone }) {
  const tones = { 'Не работать': 'red', 'Претензия': 'red', 'Просрочен': 'red', 'Хронический': 'red', 'Без улучшения': 'red', 'Новичок': 'violet', 'Все переданы': 'green', 'Работа завершена': 'green', 'Не наступил': 'green', 'Ожидание срока': 'amber', 'Уменьшается': 'amber' };
  return <span className={`badge ${tone || tones[children] || 'blue'}`}>{children}</span>;
}

const stageLabels = {
  'Выявлены непереданные документы': 'Ожидает начала работы',
  'Повторная проверка': 'Проверка по новому срезу',
  'Претензия': 'Претензионная работа',
};

export function stageLabel(stage) {
  return stageLabels[stage] || stage;
}

export function CallRestriction({ tags }) {
  if (tags.includes('Не работать')) return <Badge tone="red">Запрет из справочника</Badge>;
  if (tags.includes('Претензия')) return <Badge tone="red">Обзвон приостановлен</Badge>;
  return <span className="muted" aria-label="Нет отметки об ограничении">—</span>;
}

export function ClientTypes({ types = [] }) {
  // Saved import reports created before the rule change can contain both types.
  const visible = types.includes('Новичок') ? types.filter((type) => type !== 'Хронический') : types;
  return visible.length
    ? <div className="row wrap badges">{visible.map((type) => <Badge key={type}>{type}</Badge>)}</div>
    : '—';
}

export function Metric({ label, value, note }) {
  return <div className="metric"><div className="muted">{label}</div><strong>{value}</strong>{note && <div className="muted">{note}</div>}</div>;
}

export function Field({ label, children, error }) {
  return <label className={`field ${error ? 'invalid' : ''}`}><span>{label}</span>{children}{error && <small role="alert">{error}</small>}</label>;
}

export function Select({ value, onChange, options, empty, formatOption = (option) => option, ...props }) {
  return <select value={value} onChange={(event) => onChange(event.target.value)} {...props}>
    {empty && <option value="">{empty}</option>}{options.map((option) => <option key={option} value={option}>{formatOption(option)}</option>)}
  </select>;
}

export function Table({ headers, children, empty, label, pageSize }) {
  const [page, setPage] = useState(0);
  const count = pageSize ? children.length : 0;
  const pages = count ? Math.ceil(count / pageSize) : 1;
  const selected = Math.min(page, pages - 1);
  const first = pageSize ? selected * pageSize : 0;
  const rows = pageSize ? children.slice(first, first + pageSize) : children;

  return <>
    <div className="table-wrap"><table aria-label={label}><thead><tr>{headers.map((header) => <th key={header} scope="col">{header}</th>)}</tr></thead>
      <tbody>{empty ? <tr><td className="empty" colSpan={headers.length}>Ничего не найдено.</td></tr> : rows}</tbody>
    </table></div>
    {pages > 1 && <div className="between wrap" aria-label="Страницы таблицы">
      <span className="muted">{first + 1}–{Math.min(first + pageSize, count)} из {count}</span>
      <div className="row"><Button onClick={() => setPage(selected - 1)} disabled={selected === 0}>Предыдущая</Button>
        <Button onClick={() => setPage(selected + 1)} disabled={selected === pages - 1}>Следующая</Button></div>
    </div>}
  </>;
}

export function Panel({ title, subtitle, onClose, children, modal = false }) {
  const ref = useRef(null);
  useEffect(() => {
    const dialog = ref.current;
    dialog.showModal();
    return () => dialog.close();
  }, []);
  return <dialog ref={ref} className={modal ? 'modal' : 'drawer'} onCancel={(event) => { event.preventDefault(); onClose(); }}
    onClick={(event) => { if (event.target === event.currentTarget) onClose(); }}>
    <div className="panel-inner">
      <header className="panel-header"><div><h2>{title}</h2>{subtitle && <p>{subtitle}</p>}</div><button type="button" className="close" aria-label="Закрыть" onClick={onClose}>×</button></header>
      <div className="panel-body">{children}</div>
    </div>
  </dialog>;
}
