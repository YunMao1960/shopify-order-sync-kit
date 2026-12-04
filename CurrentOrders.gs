/**
 * Show one row per Shopify order, using the most recent Shopify update time.
 * @param {Array<Array<*>>} events Events rows in columns A:K, without headers.
 * @return {Array<Array<*>>} Latest known order details.
 * @customfunction
 */
function FW_ORDERS(events) {
  const latest = new Map();
  for (const source of events) {
    const row = source.slice(0, 11);
    const [key, , , changed] = row;
    if (!key || !row[10]) continue;
    const previous = latest.get(key);
    if (!previous || String(changed) > String(previous[3])) {
      latest.set(key, row);
    } else if (String(changed) === String(previous[3]) && row[10] !== previous[10]) {
      row[8] = "REVIEW";
      row[9] = [row[9], "sameTimestampConflict"].filter(Boolean).join(", ");
      latest.set(key, row);
    }
  }
  const result = Array.from(latest.values());
  result.sort((a, b) => String(a[0]).localeCompare(String(b[0])));
  return result.length ? result : [[""]];
}
