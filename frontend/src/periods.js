const quarters = ['I', 'II', 'III', 'IV'];
const percentFormat = new Intl.NumberFormat('ru-RU', { maximumFractionDigits: 2 });

export function periodKey(value = '') {
  const match = /^(\d{4})-Q([1-4])$/.exec(value);
  if (match) return value;
  const local = /^(IV|III|II|I)\s+(?:кв\.|квартал)\s+(\d{4})$/iu.exec(value);
  return local ? `${local[2]}-Q${quarters.indexOf(local[1].toUpperCase()) + 1}` : '';
}

export function periodLabel(key) {
  return `${quarters[Number(key.at(-1)) - 1]} квартал ${key.slice(0, 4)}`;
}

export function availablePeriods(clients) {
  return [...new Set(clients.flatMap((client) => Object.keys(client.periods)))].sort().reverse();
}

export function documentCount(snapshot) {
  if (!snapshot) return 'Нет данных';
  return snapshot.total == null ? String(snapshot.missing) : `${snapshot.missing} из ${snapshot.total}`;
}

export function documentPercent(snapshot) {
  return snapshot?.percent == null ? '—' : `${percentFormat.format(snapshot.percent)}%`;
}
