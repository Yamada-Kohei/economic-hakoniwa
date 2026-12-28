// 島の画面の試験用に /jsi18n/ のカタログを代用する。訳のない文は日本語のまま出す。
export function catalogStubs(catalog = {}) {
  return {
    gettext: (msgid) => catalog[msgid] ?? msgid,
    pgettext: (context, msgid) => catalog[`${context}|${msgid}`] ?? msgid,
    ngettext: (one, many, count) => catalog[one]?.[count === 1 ? 0 : 1] ?? (count === 1 ? one : many),
    interpolate: (fmt, obj, named) =>
      named ? fmt.replace(/%\((\w+)\)s/g, (_match, key) => String(obj[key])) : fmt,
  };
}
