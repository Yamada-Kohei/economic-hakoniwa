// タッチ操作で別のスレッドの書き込みを開き、本文と掲示板が付けた文を区別する。
import test from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import vm from "node:vm";
import { catalogStubs } from "./island-catalog.mjs";

const source = readFileSync(new URL("../../server/static/js/board.js", import.meta.url), "utf8");

test("掲示板の返信先の見出し・非表示・移動ボタンは英語になり、投稿本文はそのまま", async () => {
  const handlers = {};
  const element = () => ({
    dataset: {}, children: [], style: {},
    append(...children) { this.children.push(...children); },
    remove() {},
  });
  const document = {
    addEventListener(type, fn) { handlers[type] = fn; },
    getElementById: () => null, createElement: element, body: element(),
    documentElement: { clientWidth: 500 },
  };
  const anchor = {
    dataset: { thread: "2", n: "5" },
    closest: (selector) => selector === "a.anchor" ? anchor : null,
    getAttribute: () => "#p5",
    getBoundingClientRect: () => ({ left: 0, top: 10, bottom: 20 }),
  };
  const post = { number: 5, name: "Guest", id: "abc", created_at: "2026-01-02T03:04:05" };
  vm.runInNewContext(source, {
    document, window: { matchMedia: () => ({ matches: true }), scrollX: 0, scrollY: 0 },
    fetch: async () => Response.json(post),
    ...catalogStubs({
      "　": " · ", "ID:%(id)s": "ID: %(id)s", "（非表示）": "(Hidden)",
      "（NG の書き込み）": "(Blocked post)", "その書き込みへ移動": "Go to post",
    }),
  });
  for (const [hidden, body, expected] of [
    [true, "text", "(Hidden)"], [false, null, "(Blocked post)"], [false, "<b>本文</b>", "<b>本文</b>"],
  ]) {
    Object.assign(post, { hidden, body });
    await handlers.click({ target: anchor, preventDefault() {} });
    const [article, link] = document.body.children.at(-1).children;
    const [heading, content] = article.children;
    assert.equal(heading.textContent, "5 · Guest · 2026-01-02 03:04 · ID: abc");
    assert.equal(link.textContent, "Go to post");
    assert.equal(content.textContent, expected);
  }
});
