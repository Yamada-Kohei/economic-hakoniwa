// node --test tests/js/*.test.mjs
// 地図のマスの窓から施設のページ（UI-72・UI-78）へのリンク。
import test from "node:test";
import assert from "node:assert/strict";
import { TilePanel } from "../../server/static/js/island/panel.js";

// /jsi18n/ のカタログ（Django の JavaScriptCatalog）の代わり。訳が無い文言は原文のまま出る
globalThis.gettext = (msgid) => msgid;
globalThis.interpolate = (fmt, obj, named) => (named ? fmt.replace(/%\((\w+)\)s/g, (_m, k) => String(obj[k] ?? "")) : fmt);

test("マスの窓の施設に、施設のページへのリンクを添える", () => {
  const panel = Object.create(TilePanel.prototype);
  panel.el = { dataset: { facilityUrl: "/islands/3/facilities/0/" } };
  panel.orders = {};
  assert.equal(
    panel.facilityLink({ number: 15 }),
    '<p class="facility-page-link"><a href="/islands/3/facilities/15/">施設のページで命令を出す</a></p>',
  );
  panel.orders = null; // ほかの国の島（命令の欄なし）
  assert.match(panel.facilityLink({ number: 15 }), />施設のページを開く</);
  panel.el = { dataset: {} }; // URL を渡さない画面ではリンクを出さない
  assert.equal(panel.facilityLink({ number: 15 }), "");
});

test("施設のマスの窓には施設ごとの命令の欄を出さず、場所の命令と施設のページへの案内を出す（UI-78）", () => {
  const panel = Object.create(TilePanel.prototype);
  panel.el = { dataset: { facilityUrl: "/islands/3/facilities/0/" } };
  panel.orders = {};
  panel.defs = { housing: "housing", facilities: {} };
  const factory = {
    number: 17, kind: "factory", priority: 5, priority_hint: "", custom_name: "",
    accounting_target: "self_supporting", accounting_target_name: "独立採算", accounting_name: "国庫直轄",
    ownership_target: "privatize", ownership_target_name: "民営化", owner_name: "国営",
    recipe_choices: [{ recipe: "wood", name: "木材", inputs: [], outputs: [] }],
    subsidy_target: true, emergency_loan: true, resolve_methods: { transfer: "引き継ぎ" },
    expand: { label: "建て増し", facility: "factory", materials: [], turns: 3 },
  };
  const html = panel.actionsHtml({ x: 1, y: 2, place: "北村", facility: factory });
  for (const form of ["rename", "priority", "accounting", "recipe", "ownership", "subsidy", "emergency", "resolve"]) {
    assert.doesNotMatch(html, new RegExp(`data-form="${form}"`));
  }
  assert.doesNotMatch(html, /data-action="demolish"/);
  // 建て増し（工事）と地名は場所の命令なので地図に残す
  assert.match(html, /data-form="expand"/);
  // 工期は、資材と人手がそろったときの長さだと書く（掲示板 t/25 #194）
  assert.match(html, /工期 3 ターン（資材と人手がそろった場合）/);
  assert.match(html, /data-form="place"/);
  assert.match(html, /<a href="\/islands\/3\/facilities\/17\/#actions">施設のページで命令を出す<\/a>/);
  // 町（住宅地）は施設のページを持たないので、撤去と国の住宅は地図に残す（UI-77）
  const town = panel.actionsHtml({ x: 1, y: 2, facility: { number: 3, kind: "housing" } });
  assert.match(town, /data-action="demolish"/);
  assert.match(town, /data-form="housing"/);
  assert.doesNotMatch(town, /施設のページ/);
  assert.doesNotMatch(panel.actionsHtml({ x: 1, y: 2, capital: true, facility: { number: 3, kind: "housing" } }), /data-action="demolish"/);
});

test("命令で出した生産方式の切り替えと補助金は、窓の施設の表に出す", () => {
  globalThis.document = { getElementById: () => ({ dataset: { change: "生産方式の切り替え", next: "次のターンに「{name}」に切り替えます。" } }) };
  const panel = Object.create(TilePanel.prototype);
  panel.el = { dataset: {} };
  panel.orders = {};
  panel.defs = { facilities: { factory: { recipes: {} } } };
  const html = panel.facilityHtml({
    number: 17, kind: "factory", name: "工場", kind_name: "工場", owner_name: "国営", accounting_name: "国庫直轄",
    built: true, stock: [], recipe_next_name: "木材", subsidies: ["生産補助 10%（あと 12 ターン）"],
  });
  assert.match(html, /<th>生産方式の切り替え<\/th><td>次のターンに「木材」に切り替えます。<\/td>/);
  assert.match(html, /<th>補助金<\/th><td>生産補助 10%（あと 12 ターン）<\/td>/);
});

test("「規模」の行はサーバーが作った文をそのまま出し、ふつうの大きさ（空）なら出さない（UI-125）", () => {
  const panel = Object.create(TilePanel.prototype);
  panel.el = { dataset: {} };
  panel.orders = {};
  panel.defs = { facilities: { factory: { recipes: {} } } };
  const base = {
    number: 17, kind: "factory", name: "工場", kind_name: "工場", owner_name: "民営", accounting_name: "独立採算",
    built: true, stock: [], size: 1,
  };
  const small = "全力の 12.5% の大きさ（小さく建てた施設）";
  assert.match(panel.facilityHtml({ ...base, share: 12.5, size_text: small }), new RegExp(`<th>規模</th><td>${small}</td>`));
  assert.match(panel.facilityHtml({ ...base, size: 3, size_text: "3" }), /<th>規模<\/th><td>3<\/td>/);
  assert.doesNotMatch(panel.facilityHtml({ ...base, size_text: "" }), /<th>規模<\/th>/);
});

test("設備の割合は 100 未満を切り捨てる（99.7% が 100% と出ない）", () => {
  const panel = Object.create(TilePanel.prototype);
  panel.el = { dataset: {} };
  panel.orders = {};
  panel.defs = { facilities: { factory: { recipes: {} } } };
  const base = {
    number: 17, kind: "factory", name: "工場", kind_name: "工場", owner_name: "国営", accounting_name: "国庫直轄",
    built: true, stock: [], workers: 10, workers_needed: 10, operating_rate: 1,
  };
  assert.match(panel.facilityHtml({ ...base, equipment: 0.997 }), /<th>設備<\/th><td>99%（傷んだ分は作れません）<\/td>/);
  assert.match(panel.facilityHtml({ ...base, equipment: 1 }), /<th>設備<\/th><td>100%<\/td>/);
});

test("設備を直す資材は、施設のページと同じ文をそのまま出す（UI-124）", () => {
  const before = globalThis.gettext;
  globalThis.gettext = (msgid) => msgid;
  try {
    const panel = Object.create(TilePanel.prototype);
    panel.el = { dataset: {} };
    panel.orders = {};
    panel.defs = { facilities: { factory: { recipes: {} } } };
    const base = {
      number: 17, kind: "factory", name: "工場", kind_name: "工場", owner_name: "国営", accounting_name: "国庫直轄",
      built: true, stock: [], workers: 10, workers_needed: 10, operating_rate: 1, equipment: 0.8,
    };
    const worn = panel.facilityHtml({ ...base, equipment_repair: { now: [], full: [], text: "機械 20 台、鋼鉄 40 トン" } });
    assert.match(worn, /<th>設備を直す資材<\/th><td>機械 20 台、鋼鉄 40 トン<\/td>/);
    // 新品の設備と、ほかの国の施設では、API が返さない
    assert.doesNotMatch(panel.facilityHtml(base), /設備を直す資材/);
  } finally {
    globalThis.gettext = before;
  }
});

test("水力発電所の水は、施設のページと同じ行を稼働率の下にそのまま出す（UI-127）", () => {
  const panel = Object.create(TilePanel.prototype);
  panel.el = { dataset: {} };
  panel.orders = {};
  panel.defs = { facilities: { hydro_power_plant: { recipes: {} } } };
  const plant = {
    number: 17, kind: "hydro_power_plant", name: "水力発電所", kind_name: "水力発電所", owner_name: "国営",
    accounting_name: "国庫直轄", built: true, stock: [], workers: 30, workers_needed: 30, operating_rate: 0.88,
  };
  const water = { percent: 75, rows: [{ label: "今月の水の量", text: "75%。" }, { label: "ダムの湖の水", text: "0.1 か月分" }] };
  assert.match(
    panel.facilityHtml(plant, water),
    /<th>稼働率<\/th><td>88%<\/td><\/tr><tr><th>今月の水の量<\/th><td>75%。<\/td><\/tr><tr><th>ダムの湖の水<\/th><td>0.1 か月分<\/td>/,
  );
  assert.doesNotMatch(panel.facilityHtml(plant), /水の量/);
});

test("企業向けサービス: 買った設備の保守と事業所の売れ行きは、施設のページと同じ文をそのまま出す", () => {
  const before = globalThis.gettext;
  globalThis.gettext = (msgid) => msgid; // /jsi18n/ のカタログの代わり（訳が無ければ原文）
  try {
    const panel = Object.create(TilePanel.prototype);
    panel.el = { dataset: {} };
    panel.orders = {};
    panel.defs = { facilities: { factory: { recipes: {} }, service_office: { recipes: {}, name: "サービス事業所" } } };
    const base = {
      number: 17, kind: "factory", name: "工場", kind_name: "工場", owner_name: "国営", accounting_name: "国庫直轄",
      built: true, stock: [], workers: 10, workers_needed: 10, operating_rate: 1, equipment: 1,
    };
    const bought = panel.facilityHtml({ ...base, upkeep: { text: "要る手間 100 人月のうち 40 人月を ¤1 で買い…" } });
    assert.match(bought, /<th>設備の保守<\/th><td>要る手間 100 人月のうち 40 人月を ¤1 で買い…<\/td>/);
    const office = panel.facilityHtml({ ...base, kind: "service_office", office: { text: "料金は 1 人月 ¤2。" } });
    assert.match(office, /<th>サービスの売れ行き<\/th><td>料金は 1 人月 ¤2。<\/td>/);
    // 切の世界と、ほかの国の施設では、API がどちらも返さない
    assert.doesNotMatch(panel.facilityHtml(base), /設備の保守|サービスの売れ行き/);
  } finally {
    globalThis.gettext = before;
  }
});

test("回収業者の窓に、都市鉱山の量と集まる見込みの行を出す（UI-122）", () => {
  const panel = Object.create(TilePanel.prototype);
  panel.el = { dataset: {} };
  panel.orders = {};
  panel.defs = { facilities: { scrap_yard: { recipes: {} } } };
  const yard = {
    number: 21, kind: "scrap_yard", name: "回収業者", kind_name: "回収業者", owner_name: "国営",
    accounting_name: "国庫直轄", built: true, stock: [],
    urban_mine: [{ good: "iron_scrap", rows: [
      { label: "都市鉱山の鉄くず", text: "1,200.0 トン（1 ターンに島全体で 60.0 トンまで集められます）" },
      { label: "続けて集められる見込み", text: "1 ターンに 90.0 トン（島の回収業者の全力は 6.2 トン）" },
    ] }],
  };
  const html = panel.facilityHtml(yard);
  assert.match(html, /<th>都市鉱山の鉄くず<\/th><td>1,200\.0 トン（1 ターンに島全体で 60\.0 トンまで集められます）<\/td>/);
  assert.match(html, /<th>続けて集められる見込み<\/th><td>1 ターンに 90\.0 トン（島の回収業者の全力は 6\.2 トン）<\/td>/);
  assert.doesNotMatch(panel.facilityHtml({ ...yard, urban_mine: undefined }), /都市鉱山/);
});
