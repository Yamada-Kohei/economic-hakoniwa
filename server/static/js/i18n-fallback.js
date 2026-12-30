// 訳のカタログ（/jsi18n/）が読めなかった時の代わり。訳の無い文と同じに、元の日本語のまま出して、
// 画面を止めない。カタログが読めていれば同じ名前の関数がもうあるので、何も変えない。
// カタログのすぐ後、gettext を使うスクリプトより前に読む（base.html と map-preview.html）。
globalThis.gettext ??= (text) => text;
globalThis.pgettext ??= (context, text) => text;
globalThis.ngettext ??= (one, many, count) => (count === 1 ? one : many);
globalThis.interpolate ??= (text, values) => text.replace(/%\((\w+)\)s/g, (_, name) => String(values[name]));
