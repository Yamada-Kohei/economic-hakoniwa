// node --test tests/js/amount-note.test.mjs
// 額の欄の下の注意（UI-131）: 額を入れた後に、通貨が替わったら見直すよう知らせる
import test from "node:test";
import assert from "node:assert/strict";

const NAMES = { 1: "円", 3: "ドラクマ", 4: "リラ" };
globalThis.gettext = (msgid) => msgid;
globalThis.interpolate = (fmt, obj) => fmt.replace(/%\((\w+)\)s/g, (_m, k) => String(obj[k]));
globalThis.document = {
  getElementById: (id) => (id === "currency-names" ? { textContent: JSON.stringify(NAMES) } : null),
  querySelectorAll: () => [],
  addEventListener() {},
};
const { AmountNote, confirmAmounts, currencies } = await import("../../server/static/js/reports/amount-note.js");
const { watchAmounts } = await import("../../server/static/js/reports/diplomacy.js");

/** 入力欄の代わり。type(名前, 値) は人が打ったか選んだとき、note(名前) はその欄の下に出ている注意。 */
function form(values, own = "1") {
  const f = new EventTarget();
  f.dataset = { island: own };
  f.elements = {};
  for (const [name, value] of Object.entries(values)) {
    const field = new EventTarget();
    const note = { textContent: "", dataset: { changed: "{was}→{now}", lost: "{was}は選べず{now}", lostChanged: "{was}は選べず{now}。見直す" } };
    field.parentElement = { querySelector: () => note };
    Object.assign(field, { name, value, off: false, focused: 0 });
    field.matches = () => field.off;
    field.focus = () => { field.focused += 1; };
    f.elements[name] = field;
  }
  f.type = (name, value) => {
    f.elements[name].value = value;
    f.elements[name].dispatchEvent(new Event("input"));
    f.dispatchEvent(new Event("change"));
  };
  f.note = (name) => f.elements[name].parentElement.querySelector().textContent;
  return f;
}

/** 払う国 payer の通貨での額 amount。通貨の欄 currency を選べば、その通貨。 */
function payment(values = {}) {
  const f = form({ payer: "3", currency: "", amount: "", side: "buy", ...values });
  const currencyOf = currencies();
  const value = (name) => f.elements[name].value;
  f.watch = new AmountNote(f, "amount", () => {
    const id = value("currency") || value("payer");
    return id ? currencyOf(id) : null;
  });
  return f;
}

test("額を入れた後に通貨が替わったら知らせ、元の通貨に戻すと消える", () => {
  const f = payment();
  f.type("amount", "100");
  assert.equal(f.note("amount"), "");
  f.type("side", "sell"); // 通貨に関わらない欄
  assert.equal(f.note("amount"), "");
  f.type("payer", "4");
  assert.equal(f.note("amount"), "ドラクマ→リラ");
  f.type("payer", "1"); // 知らせるのは、額を入れた時の通貨から
  assert.equal(f.note("amount"), "ドラクマ→円");
  f.type("payer", "3");
  assert.equal(f.note("amount"), "");
});

test("額を入れ直すと消える", () => {
  const f = payment();
  f.type("amount", "100");
  f.type("payer", "4");
  f.type("amount", "120");
  assert.equal(f.note("amount"), "");
  f.type("payer", "3");
  assert.equal(f.note("amount"), "リラ→ドラクマ");
});

test("通貨を自分で選び直しても知らせ、額を入れ直すまで消えない", () => {
  const f = payment();
  f.type("currency", "1"); // 額より前に選ぶ
  f.type("amount", "100");
  assert.equal(f.note("amount"), "");
  f.type("payer", "4"); // 通貨を選んであれば、払う国が替わっても通貨は同じ
  assert.equal(f.note("amount"), "");
  f.type("currency", "3");
  assert.equal(f.note("amount"), "円→ドラクマ");
  f.type("currency", "4"); // 3 つめの通貨へ替えても、額は初めの通貨のつもりの数のまま
  assert.equal(f.note("amount"), "円→リラ");
  f.type("currency", "1");
  assert.equal(f.note("amount"), "");
});

test("選んであった通貨が外れたら、見直す額が無くても知らせる。聞くのは見直す額がある時だけ", () => {
  const asked = [];
  globalThis.confirm = (text) => { asked.push(text); return false; };
  const lose = (f) => { // 相手を替えて選べなくなり、払う国の通貨に戻った（contract-currency.js）
    f.elements.currency.value = "";
    f.watch.lost = [4, "リラ"];
    f.dispatchEvent(new Event("change"));
  };
  const empty = payment({ currency: "4" }); // 額をまだ入れていない
  lose(empty);
  assert.equal(empty.note("amount"), "リラは選べずドラクマ");
  assert.equal(confirmAmounts(empty), true);
  const same = payment(); // 今の通貨のつもりで入れた額
  same.type("amount", "100");
  same.type("currency", "4");
  lose(same);
  assert.equal(same.note("amount"), "リラは選べずドラクマ");
  assert.equal(confirmAmounts(same), true);
  assert.deepEqual(asked, []);
  const typed = payment({ currency: "4" }); // 外れた通貨のつもりで入れた額
  typed.type("amount", "100");
  lose(typed);
  assert.equal(typed.note("amount"), "リラは選べずドラクマ。見直す");
  assert.equal(confirmAmounts(typed), false);
  assert.equal(asked.length, 1);
  typed.type("amount", "120");
  assert.equal(typed.note("amount"), "");
});

test("額がまだ無いか 0 なら知らせず、額を入れた時の通貨から見る", () => {
  const f = payment();
  f.type("payer", "4");
  f.type("amount", "0");
  f.type("payer", "3");
  assert.equal(f.note("amount"), "");
  f.type("amount", "50");
  f.type("payer", "1");
  assert.equal(f.note("amount"), "ドラクマ→円");
  f.type("amount", "");
  assert.equal(f.note("amount"), "");
  f.type("payer", "4"); // 消した額の通貨は残らない
  assert.equal(f.note("amount"), "");
});

test("通貨が決まる前に入れた額は、初めに決まった通貨のつもりの数と見る", () => {
  const f = payment({ payer: "" });
  f.type("amount", "100");
  f.type("payer", "3");
  assert.equal(f.note("amount"), "");
  f.type("payer", "");
  assert.equal(f.note("amount"), "");
  f.type("payer", "4");
  assert.equal(f.note("amount"), "ドラクマ→リラ");
});

test("画面を開いたときに入っていた額も見張る", () => {
  const f = payment({ amount: "100" }); // 前の画面に戻ったとき、ブラウザが入れ直す
  assert.equal(f.note("amount"), "");
  f.type("payer", "4");
  assert.equal(f.note("amount"), "ドラクマ→リラ");
});

test("使っていない欄（選んでいない条項）では知らせず、使うと知らせる", () => {
  const f = payment();
  f.type("amount", "100");
  f.elements.amount.off = true;
  f.type("payer", "4");
  assert.equal(f.note("amount"), "");
  f.elements.amount.off = false;
  f.type("side", "sell");
  assert.equal(f.note("amount"), "ドラクマ→リラ");
});

test("通貨の名前に置き換えの記号が入っていても、そのまま出す", () => {
  NAMES[5] = "$&{now}";
  const f = payment({ payer: "5" });
  f.type("amount", "100");
  f.type("payer", "4");
  assert.equal(f.note("amount"), "$&{now}→リラ");
});

test("見直していない額があれば、命令に足す前に聞く", () => {
  const asked = [];
  let answer = false;
  globalThis.confirm = (text) => { asked.push(text); return answer; };
  const f = payment();
  assert.equal(confirmAmounts(form({})), true); // 見張っていない入力欄
  f.type("amount", "100");
  assert.equal(confirmAmounts(f), true);
  assert.deepEqual(asked, []);
  f.type("payer", "4");
  assert.equal(confirmAmounts(f), false); // 足さないなら、額の欄へ移り、注意も残る
  assert.deepEqual(asked, ["ドラクマ→リラ\n\nこのまま命令に追加しますか？"]);
  assert.equal(f.elements.amount.focused, 1);
  assert.equal(f.note("amount"), "ドラクマ→リラ");
  answer = true;
  assert.equal(confirmAmounts(f), true); // 足すなら、その額でよいと見て、次からは聞かない
  assert.equal(f.note("amount"), "");
  assert.equal(confirmAmounts(f), true);
  assert.equal(asked.length, 2);
});

test("命令に足したら、外した通貨の知らせも消え、次の命令で外した通貨に戻らない", () => {
  globalThis.confirm = () => assert.fail("見直す額は無いので聞かない");
  const f = payment();
  f.type("amount", "100");
  f.type("currency", "4");
  f.elements.currency.value = ""; // 相手を替えて選べなくなり、額を入れた時の通貨に戻った
  f.watch.lost = [4, "リラ"];
  f.dispatchEvent(new Event("change"));
  assert.equal(f.note("amount"), "リラは選べずドラクマ");
  assert.equal(confirmAmounts(f), true);
  assert.equal(f.note("amount"), "");
  assert.equal(f.watch.lost, null); // これが残ると、相手を戻した時に選び直される（contract-currency.js）
});

test("欄を離れずに送って change がまだ届いていなくても、今の欄の値で聞く", () => {
  const asked = [];
  globalThis.confirm = (text) => { asked.push(text); return false; };
  const f = payment();
  f.type("side", "sell");
  f.elements.currency.value = "4"; // 額はまだ空
  assert.equal(confirmAmounts(f), true);
  f.type("amount", "0");
  f.elements.currency.value = "1";
  assert.equal(confirmAmounts(f), true);
  assert.deepEqual(asked, []);
  f.type("amount", "100");
  f.elements.currency.value = "4";
  assert.equal(confirmAmounts(f), false);
  assert.deepEqual(asked, ["円→リラ\n\nこのまま命令に追加しますか？"]);
  assert.equal(f.note("amount"), "円→リラ"); // やめた後も、欄の下に出ている
});

test("選んでいない条項の額は、ほかの条項だけの命令を足しても、見直した事にならない", () => {
  globalThis.confirm = () => assert.fail("使っていない欄の額は聞かない");
  const f = payment();
  f.type("amount", "100");
  f.type("payer", "4");
  f.elements.amount.off = true;
  assert.equal(confirmAmounts(f), true);
  f.elements.amount.off = false;
  f.type("side", "sell");
  assert.equal(f.note("amount"), "ドラクマ→リラ");
});

/** 条約の提案の欄（自国は 1）。賠償の「相手の国」の選びの値は、相手を替えると syncProposal が入れ替える。 */
function treaty() {
  const f = form({
    partner: "", payer: "", currency: "", amount: "", contract_seller: "", contract_price: "", contract_currency: "",
    peg_pegger: "", peg_rate: "", aid_payer: "", aid_amount: "", aid_currency: "",
  });
  watchAmounts(f);
  return f;
}

test("条約の額は、選んだ通貨か、払う国・売る国の通貨で見る", () => {
  for (const [amount, currency, country] of [
    ["amount", "currency", "payer"],
    ["contract_price", "contract_currency", "contract_seller"],
    ["aid_amount", "aid_currency", "aid_payer"],
  ]) {
    const f = treaty();
    f.type(country, "3");
    f.type(amount, "10");
    f.type(country, "1");
    assert.equal(f.note(amount), "ドラクマ→円");
    f.type(currency, "9"); // 名前の分からない国の番号
    assert.equal(f.note(amount), "ドラクマ→国 9 番の通貨");
    f.type(amount, "20");
    f.type(country, "3");
    assert.equal(f.note(amount), "");
    f.elements[currency].value = "4"; // 相手を替えて、選んであった「相手の国の通貨」が替わった
    f.dispatchEvent(new Event("change"));
    assert.equal(f.note(amount), "国 9 番の通貨→リラ");
  }
});

test("固定相場のレートは、固定する国と相手の通貨の組で見る", () => {
  const f = treaty();
  f.type("peg_pegger", "1");
  f.type("peg_rate", "2"); // 相手がまだ決まっていない
  f.type("partner", "3");
  assert.equal(f.note("peg_rate"), "");
  f.type("peg_pegger", "3");
  assert.equal(f.note("peg_rate"), "ドラクマ 1 あたりの円→円 1 あたりのドラクマ");
  f.type("peg_pegger", "1");
  f.type("partner", "4");
  assert.equal(f.note("peg_rate"), "ドラクマ 1 あたりの円→リラ 1 あたりの円");
});
