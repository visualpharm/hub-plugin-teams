// Язык подписей: страница главнее языка сообщений владельца (owner.lang ядро считает по переписке, он меняется сам).
import test from "node:test";
import assert from "node:assert/strict";
import { T, bindHub } from "../web/ui-text.js";

const say = (hub, html) => {
  globalThis.document = html === undefined ? undefined : { documentElement: { lang: html } };
  bindHub(hub);
  try { return T("Отправить", "Send", "Enviar"); } finally { delete globalThis.document; bindHub(null); }
};
const owner = (lang) => () => ({ owner: { lang } });

test("русская страница остаётся русской, когда владелец пишет по-английски", () => {
  assert.equal(say({ lang: "ru", snapshot: owner("en") }, "ru"), "Отправить");
  assert.equal(say({ lang: "en", snapshot: owner("ru") }, "en"), "Send");
  assert.equal(say({ lang: "es", snapshot: owner("ru") }, "es"), "Enviar");
});

test("ядро без hub.lang: язык из <html lang>, не из owner.lang", () => {
  assert.equal(say({ snapshot: owner("en") }, "ru"), "Отправить");
  assert.equal(say(null, "en"), "Send");
});

test("языка страницы нет: owner.lang; снимка ещё нет: русский", () => {
  assert.equal(say({ snapshot: owner("en") }, ""), "Send");
  assert.equal(say({ snapshot: owner("en") }), "Send");
  assert.equal(say({ snapshot: () => { throw new Error("no snapshot"); } }), "Отправить");
});
