// 訳のカタログ（/jsi18n/）が読めない時も、日本語のまま動く。読めた時は、カタログの関数を使う。
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { createContext, runInContext } from "node:vm";

const code = readFileSync(new URL("../../server/static/js/i18n-fallback.js", import.meta.url), "utf8");

function load(globals = {}) {
  const context = createContext({ ...globals });
  runInContext(code, context);
  return context;
}

test("カタログが無ければ、元の文を日本語のまま出す", () => {
  const { gettext, pgettext, ngettext, interpolate } = load();
  assert.equal(gettext("保存しました。"), "保存しました。");
  assert.equal(pgettext("産業の分類", "農業"), "農業");
  assert.equal(ngettext("%(count)s人", "%(count)s人", 2), "%(count)s人");
  assert.equal(interpolate("%(name)s が %(count)s 個", { name: "鋼", count: 0 }, true), "鋼 が 0 個");
});

test("カタログの関数があれば、替えない", () => {
  const gettext = () => "Saved.";
  assert.equal(load({ gettext }).gettext, gettext);
});
