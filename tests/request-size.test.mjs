// The page's limit for one request counts the owner's words, not the list of lines on screen (send.seen).
import test from "node:test";
import assert from "node:assert/strict";
import { boundedRequest } from "../web/editor-state.js";

const seen = Array.from({ length: 200 }, (_, i) => 1790000000000 + i * 61000);
const q = (n, extra = {}) => ({ kind: "send", id: "a", rid: "r1", text: "x".repeat(n), ...extra });
const room = 1900 - JSON.stringify(q(0)).length;

test("the limit without seen stays", () => {
  assert.ok(boundedRequest(q(room)));
  assert.throws(() => boundedRequest(q(room + 1)), /Shorten/);
});
test("200 lines on screen take nothing from the reply", () => {
  assert.deepEqual(boundedRequest(q(room, { seen })).seen, seen);
  assert.throws(() => boundedRequest(q(room + 1, { seen })), /Shorten/);
  assert.ok(JSON.stringify(q(room, { seen })).length < 20000);   // the core's limit for a post
});
