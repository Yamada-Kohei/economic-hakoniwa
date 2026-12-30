// サーバーの答え（JSON のオブジェクト）でない物は、200 でも失敗として扱い、本文を画面に出さない。
import test from "node:test";
import assert from "node:assert/strict";
import { sendJson } from "../../server/static/js/island/api.js";

globalThis.document = { querySelector: () => ({ value: "csrf-test" }) };

async function send(t, response) {
  t.mock.method(globalThis, "fetch", async () => response);
  const result = await sendJson("/orders", "POST", {});
  assert.ok(response.bodyUsed);
  return result;
}

test("sendJson は確認待ちの JSON をエラーの詳細ごと返す", async (t) => {
  const data = { error: "確認", confirm: [{ text: "建設", notes: [] }] };
  assert.deepEqual(await send(t, Response.json(data, { status: 428 })), { ok: false, status: 428, data });
});

test("sendJson は受け付けた答えの JSON をそのまま返す", async (t) => {
  const data = { orders: [] };
  assert.deepEqual(await send(t, Response.json(data)), { ok: true, status: 200, data });
});

for (const [name, status, type, body] of [
  ["HTML", 502, "text/html; charset=utf-8", "Proxy error <b>Bad gateway</b>"],
  ["種類が違う HTML", 503, "text/plain", "  <!doctype html><title>Unavailable</title>"],
  ["サーバーの中の短い文", 500, "text/plain", "KeyError: 'secret'"],
  ["空の返事", 502, "text/plain", ""],
  ["200 で返った HTML", 200, "text/html; charset=utf-8", "<!doctype html><title>Login</title>"],
  ["200 で途切れた JSON", 200, "application/json", '{"orders": ['],
  ["200 の null", 200, "application/json", "null"],
  ["200 の一覧だけの JSON", 200, "application/json", "[]"],
]) {
  test(`sendJson は${name}を失敗として扱い、画面に流さず HTTP 状態を返す`, async (t) => {
    const response = new Response(body, { status, headers: { "Content-Type": type } });
    assert.deepEqual(await send(t, response), { ok: false, status, data: { error: `HTTP ${status}` } });
  });
}
