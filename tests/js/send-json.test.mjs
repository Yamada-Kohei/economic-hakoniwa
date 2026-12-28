// 実際の Response は、本文を読み終えた後は二度目の読み取りができない。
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

test("sendJson は JSON でない短い説明を一度だけ読んで返す", async (t) => {
  const response = new Response("  Maintenance in progress\n", { status: 503 });
  const read = t.mock.method(response, "text");
  assert.deepEqual(await send(t, response), {
    ok: false, status: 503, data: { error: "Maintenance in progress" },
  });
  assert.equal(read.mock.callCount(), 1);
});

for (const [name, status, type, body] of [
  ["HTML", 502, "text/html; charset=utf-8", "Proxy error <b>Bad gateway</b>"],
  ["種類が違う HTML", 503, "text/plain", "  <!doctype html><title>Unavailable</title>"],
  ["長い返事", 503, "text/plain", "x".repeat(201)],
  ["空の返事", 502, "text/plain", ""],
]) {
  test(`sendJson は${name}を画面に流さず HTTP 状態を返す`, async (t) => {
    const response = new Response(body, { status, headers: { "Content-Type": type } });
    assert.deepEqual(await send(t, response), { ok: false, status, data: { error: `HTTP ${status}` } });
  });
}
