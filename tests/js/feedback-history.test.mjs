// node --test tests/js/feedback-history.test.mjs
// 実際の報告窓のスクリプトを読み、本人の報告と返事の表示を確かめる。
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { catalogStubs } from "./island-catalog.mjs";

const source = readFileSync(new URL("../../server/static/js/feedback.js", import.meta.url), "utf8");
const flush = () => new Promise((resolve) => setImmediate(resolve));

class Element {
  constructor(tag = "div") {
    this.tagName = tag;
    this.children = [];
    this.handlers = {};
    this.style = {};
    this.text = "";
  }
  set textContent(value) { this.text = String(value); this.children = []; }
  get textContent() { return this.text + this.children.map((child) => child.textContent).join(""); }
  set innerHTML(_) { throw new Error("返事や状態を HTML として挿入しない"); }
  append(...children) { this.children.push(...children); }
  replaceChildren(...children) { this.text = ""; this.children = [...children]; }
  addEventListener(type, handler) { this.handlers[type] = handler; }
  fire(type, event = {}) { return this.handlers[type]?.(event); }
}

function browser({ mounted = true, catalog = {}, lang = "ja" } = {}) {
  const history = new Element();
  const status = new Element();
  const send = new Element("button");
  const form = new Element("form");
  let focused = false;
  let reset = false;
  const what = new Element("textarea");
  what.value = "表示が崩れます";
  what.focus = () => { focused = true; };
  const shot = new Element("input");
  shot.value = "";
  shot.files = [];
  form.elements = { what, kind: { value: "display" }, shot };
  form.querySelector = () => send;
  form.reportValidity = () => true;
  form.reset = () => { reset = true; };
  const dialog = new Element("dialog");
  dialog.dataset = { url: "/api/bug-reports" };
  const previewImg = new Element("img");
  const preview = new Element("div");
  preview.hidden = true;
  preview.querySelector = () => previewImg;
  const clearButton = new Element("button");
  const parts = {
    form,
    ".bug-report-status": status,
    "[data-bug-history]": history,
    ".bug-report-shot-preview": preview,
    "[data-bug-shot-clear]": clearButton,
  };
  dialog.querySelector = (selector) => parts[selector];
  dialog.showModal = () => { dialog.open = true; };
  dialog.close = () => { dialog.open = false; };
  const document = new Element();
  document.documentElement = { lang };
  document.getElementById = () => mounted ? dialog : null;
  document.createElement = (tag) => new Element(tag);
  document.querySelector = () => ({ value: "csrf-test" });
  const requests = [];
  const timers = [];
  const context = vm.createContext({
    document,
    window: new Element(),
    location: { pathname: "/islands/2/", search: "?x=3&y=4" },
    innerWidth: 390, innerHeight: 800, devicePixelRatio: 1,
    screen: { width: 390, height: 844 },
    navigator: { userAgent: "test", language: "ja-JP" },
    sessionStorage: { getItem() { return null; } },
    ...catalogStubs(catalog),
    URL: { createObjectURL: () => "blob:test", revokeObjectURL() {} },
    Image: class {
      set src(_) { this.naturalWidth = 390; this.naturalHeight = 844; setImmediate(() => this.onload()); }
    },
    FileReader: class {
      readAsDataURL(blob) { this.result = `data:${blob.type};base64,${blob.base64}`; setImmediate(() => this.onload()); }
    },
    setTimeout(handler, delay) { timers.push({ handler, delay }); },
    fetch(url, options) {
      return new Promise((resolve, reject) => requests.push({ url, options, resolve, reject }));
    },
  });
  vm.runInContext(source, context);
  return {
    history, status, requests, dialog, send, timers, form, preview, clearButton,
    get focused() { return focused; },
    get reset() { return reset; },
    open() {
      document.fire("click", { target: { closest: (selector) => selector === "[data-bug-open]" } });
    },
    submit() { return form.fire("submit", { preventDefault() {} }); },
    async reply(data, status = 200, request = requests.at(-1)) {
      request.resolve({ status, ok: status >= 200 && status < 300, json: async () => data });
      await flush();
    },
    async fail() { requests.at(-1).reject(new Error("通信失敗")); await flush(); },
  };
}

function report(id, status = "未読", reply = "") {
  return { id, created_at: "2026-11-08T09:00:00+09:00", status_name: status, reply };
}

test("窓を開くと本人のAPIを読み、新しい10件の番号・日付・状態・返事を文字で出す", async () => {
  const b = browser();
  assert.equal(b.requests.length, 0, "窓を開く前には読み込まない");
  b.open();
  assert.equal(b.dialog.open, true);
  assert.equal(b.focused, true);
  assert.equal(b.requests.length, 1);
  assert.equal(b.requests[0].url, "/api/bug-reports");
  assert.equal(b.requests[0].options.credentials, "same-origin");
  assert.equal(b.requests[0].options.method, undefined, "GET で本人の一覧を読む");
  const reply = '<img src=x onerror="alert(1)">\nPR #123 で直しました';
  const states = ["未読", "読んだ", "対応中", "済み"];
  const rows = Array.from({ length: 14 }, (_, i) => report(14 - i, states[i % 4], i === 0 ? reply : ""));
  await b.reply({ reports: rows });
  assert.equal(b.history.children.length, 1);
  const list = b.history.children[0];
  assert.equal(list.tagName, "ul");
  assert.equal(list.children.length, 10);
  const sentDate = new Date(rows[0].created_at).toLocaleDateString("ja-JP");
  assert.equal(list.children[0].children[0].textContent, `#14 ・ ${sentDate} ・ 未読`);
  assert.equal(list.children[0].children[1].textContent, reply);
  assert.equal(list.children[0].children[1].style.whiteSpace, "pre-wrap");
  for (const state of states) assert.ok(b.history.textContent.includes(state));
  assert.match(list.children.at(-1).textContent, /#5 ・/);
  assert.ok(!b.history.textContent.includes("#4 ・"), "11件目以降は並べない");
  assert.equal(list.children[1].children.length, 1, "空の返事は空欄を増やさない");
});

test("英語の報告履歴は日付と区切りを訳し、送信失敗には状態番号を入れる", async () => {
  const b = browser({ lang: "en", catalog: {
    "読み込んでいます…": "Loading...",
    "#%(id)s ・ %(date)s ・ %(status)s": "#%(id)s · %(date)s · %(status)s",
    "送れませんでした（%(status)s）": "Could not send report (%(status)s)",
  } });
  b.open();
  assert.equal(b.history.textContent, "Loading...");
  const row = report(3, "Open", "Checking");
  await b.reply({ reports: [row] });
  const date = new Date(row.created_at).toLocaleDateString("en");
  assert.equal(b.history.children[0].children[0].children[0].textContent, `#3 · ${date} · Open`);
  const sent = b.submit();
  await b.reply({}, 503);
  await sent;
  assert.equal(b.status.textContent, "Could not send report (503)");
});

test("送った報告がなければ空の案内を出す", async () => {
  const b = browser();
  b.open();
  await b.reply({ reports: [] });
  assert.equal(b.history.textContent, "送った報告はありません");
  assert.equal(b.history.children.length, 0);
});

test("APIが断ったときと通信失敗は案内を出し、開き直せば読み直す", async () => {
  const b = browser();
  b.open();
  await b.reply({ error: "ログインしてください" }, 403);
  assert.match(b.history.textContent, /送った報告を読み込めませんでした/);
  b.open();
  await b.fail();
  assert.match(b.history.textContent, /通信を確かめて/);
  b.open();
  await b.reply({ reports: [report(8, "読んだ", "確認しました")] });
  assert.equal(b.requests.length, 3);
  assert.match(b.history.textContent, /#8/);
  assert.ok(b.history.textContent.includes("確認しました"));
  assert.ok(!b.history.textContent.includes("読み込めませんでした"));
});

test("状態もHTMLにせず文字として表示する", async () => {
  const b = browser();
  b.open();
  await b.reply({ reports: [report(1, "<script>state</script>", "<b>返事</b>")] });
  assert.ok(b.history.textContent.includes("<script>state</script>"));
  assert.ok(b.history.textContent.includes("<b>返事</b>"));
});

test("送信成功後は履歴を読み直し、送った報告をすぐ表示する", async () => {
  const b = browser();
  b.open();
  await b.reply({ reports: [] });
  const submitted = b.submit();
  assert.equal(b.send.disabled, true);
  const request = b.requests.at(-1);
  assert.equal(request.options.method, "POST");
  assert.equal(request.options.headers["X-CSRFToken"], "csrf-test");
  await b.reply({ id: 19, message: "報告番号は19です" }, 201, request);
  await submitted;
  assert.equal(b.send.disabled, false);
  assert.equal(b.reset, true);
  assert.equal(b.requests.length, 3);
  assert.equal(b.requests[2].options.method, undefined);
  await b.reply({ reports: [report(19)] });
  assert.match(b.history.textContent, /#19 ・/);
});

test("ログインしておらず報告窓がないページでは通信しない", () => {
  const b = browser({ mounted: false });
  assert.equal(b.requests.length, 0);
});

test("画面の写真を選ぶと、収まる PNG はそのまま base64 で送り、外せば付けない", async () => {
  const b = browser();
  b.open();
  await b.reply({ reports: [] });
  const file = { type: "image/png", size: 2048, base64: "iVBORw0KGgo=" };
  b.form.elements.shot.files = [file];
  b.form.elements.shot.handlers.change();
  assert.equal(b.preview.hidden, false, "選ぶと小さな見本を出す");
  const submitted = b.submit();
  for (let i = 0; i < 5; i++) await flush();
  const request = b.requests.at(-1);
  assert.equal(JSON.parse(request.options.body).screenshot, "iVBORw0KGgo=");
  await b.reply({ id: 20, message: "ok" }, 201, request);
  await submitted;
  assert.equal(b.preview.hidden, true, "送ったあとは写真を外す");

  b.open();
  await b.reply({ reports: [] });
  b.form.elements.shot.files = [file];
  b.form.elements.shot.handlers.change();
  b.clearButton.fire("click");
  assert.equal(b.preview.hidden, true);
  assert.equal(b.form.elements.shot.value, "");
});
