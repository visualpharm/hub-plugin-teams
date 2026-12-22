"""Каналы WhatsApp и почта без сети: поддельные wa и gogx. Запуск — как test_collect (PYTHONPATH — код хаба)."""
import contextlib
import io
import json
import shutil
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone

sys.dont_write_bytecode = True
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, HERE)
os.environ["HUB_STATE_DIR"] = "/tmp/teams-ext-test"   # не состояние живого хаба: его sources.json (triage) и state.json меняют поведение
os.environ.pop("HUB_EXTENSION", None)

import main  # noqa: E402
import sources  # noqa: E402

NOW = datetime(2026, 10, 10, 15, 0, tzinfo=timezone.utc)


def fake_run(table):
    def run(cmd, timeout=90):
        for key, out in table.items():
            if key in " ".join(cmd):
                if isinstance(out, Exception):
                    raise out
                return json.dumps(out)
        raise OSError("нет такой команды")
    return run


class Tier(unittest.TestCase):
    def test_closing_ack_and_receipts_do_not_ask_for_attention(self):
        self.assertEqual(sources.tier("Gracias!"), "C")
        self.assertEqual(sources.tier("Your Evernote refund is on its way"), "C")
        self.assertEqual(sources.tier("Pago rechazado, cuenta suspendida"), "A")
        self.assertEqual(sources.tier("Podés pasar mañana a las 10?"), "B")


class WhatsApp(unittest.TestCase):
    def setUp(self):
        self._run = sources.run
        self._last, self._seen = getattr(sources, "WA_LAST", None), getattr(sources, "SEEN", None)
        sources.WA_LAST, sources.SEEN = {}, set()

    def tearDown(self):
        sources.run = self._run
        for k, v in (("WA_LAST", self._last), ("SEEN", self._seen)):
            if v is None: delattr(sources, k)
            else: setattr(sources, k, v)

    T0 = NOW.timestamp() - 3 * 3600   # граница: канал прошёл круг три часа назад

    def read_chat(self, *msgs, out=None):
        """Чат, который владелец уже прочитал на телефоне: счётчик непрочитанных 0, входящие в копии есть."""
        return {"chat_id": "5491100000009@c.us", "name": "Клиентка", "new": len(msgs), "unread": 0,
                "last": "2026-10-10T11:40-03:00", "preview": msgs[-1][2] if msgs else "",
                **({"out_last_t": out} if out else {}),
                "messages": [{"id": i, "t": t, "type": "chat", "text": x, "cached": True} for i, t, x in msgs]}

    def test_message_read_on_the_phone_before_the_round_is_still_new(self):
        """07.11: два сообщения клиентки (12:24 и 12:55) владелец прочитал на телефоне раньше круга — счётчик 0,
        и сборщик их пропускал: в Inbox они не попали. Новое — что пришло после границы, а не только непрочитанное."""
        sources.WA_LAST["*whatsapp"] = self.T0
        chat = self.read_chat(("m1", self.T0 + 600, "Hola, mañana pueden venir a revisar el equipo?"),
                              ("m2", self.T0 + 2460, "A qué hora les queda bien?"), out=self.T0 - 100)
        sources.run = fake_run({"new": [chat]})
        items, boxes, _ = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        self.assertEqual(len(items), 1)
        self.assertTrue(items[0]["key"].endswith(":m2"))           # один пункт на оба, ключ — последнее
        self.assertIn("mañana pueden venir", items[0]["text"])
        self.assertIn("A qué hora", items[0]["text"])
        self.assertEqual(boxes, {"wa:whatsapp:5491100000009@c.us"})
        self.assertEqual(sources.whatsapp({"channels": ["whatsapp"]}, NOW)[0], [])   # учтено — второй раз не выходит
        chat["messages"].append({"id": "m3", "t": self.T0 + 3000, "type": "chat", "text": "Tengo que salir a las 5",
                                 "cached": True})
        again, _, _ = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        self.assertEqual([i["key"].rsplit(":", 1)[1] for i in again], ["m3"])   # следующее — новым пунктом
        self.assertNotIn("mañana pueden venir", again[0]["text"])

    def test_first_round_without_memory_does_not_raise_old_read_chats(self):
        """Первый круг после установки: прочитанное за сутки — не поток пунктов; граница — выданное раньше."""
        chat = self.read_chat(("m1", self.T0, "Hola, cómo va todo por allá?"))
        sources.run = fake_run({"new": [chat]})
        self.assertEqual(sources.whatsapp({"channels": ["whatsapp"]}, NOW)[0], [])
        self.assertEqual(sources.WA_LAST["*whatsapp"], NOW.timestamp())   # канал засеян
        sources.WA_LAST.clear()
        sources.SEEN = {"wa:whatsapp:5491100000009@c.us:m1"}             # m1 уже был пунктом, m2 — нет
        chat["messages"].append({"id": "m2", "t": self.T0 + 60, "type": "chat", "text": "Me avisás cuándo pasan?",
                                 "cached": True})
        items, _, _ = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        self.assertEqual([i["key"].rsplit(":", 1)[1] for i in items], ["m2"])
        self.assertNotIn("cómo va todo", items[0]["text"])

    def test_new_chat_after_the_channel_round_comes_out(self):
        """Переписки не было в прошлых кругах (граница — засев канала): входящее новее засева — новое."""
        sources.WA_LAST["*whatsapp"] = self.T0
        sources.run = fake_run({"new": [self.read_chat(("m1", self.T0 + 60, "Buenas, el lunes pueden pasar?"))]})
        self.assertEqual(len(sources.whatsapp({"channels": ["whatsapp"]}, NOW)[0]), 1)
        sources.run = fake_run({"new": [self.read_chat(("m0", self.T0 - 60, "Buenas, el lunes pueden pasar?"))]})
        sources.WA_LAST.clear(); sources.WA_LAST["*whatsapp"] = self.T0
        self.assertEqual(sources.whatsapp({"channels": ["whatsapp"]}, NOW)[0], [])   # до засева — старое

    def test_read_and_answered_on_the_phone_is_not_raised(self):
        """Прочитал и ответил с телефона — ждать нечего."""
        sources.WA_LAST["*whatsapp"] = self.T0
        sources.run = fake_run({"new": [self.read_chat(("m1", self.T0 + 60, "Pueden pasar el lunes?"),
                                                       out=self.T0 + 120)]})
        self.assertEqual(sources.whatsapp({"channels": ["whatsapp"]}, NOW)[0], [])

    def test_text_not_read_yet_does_not_move_the_boundary(self):
        """Текста нет и чат не дочитан — пункт не вышел, граница стоит: следующий круг его не потеряет."""
        sources.WA_LAST["*whatsapp"] = self.T0
        chat = self.read_chat(("m1", self.T0 + 60, ""), ("m2", self.T0 + 120, ""))
        for m in chat["messages"]:
            m["cached"] = False
        sources.run = fake_run({"new": [chat]})
        self.assertEqual(sources.whatsapp({"channels": ["whatsapp"], "read": False}, NOW)[0], [])
        self.assertNotIn("wa:whatsapp:5491100000009@c.us", sources.WA_LAST)
        for m, x in zip(chat["messages"], ("Hola!", "Pueden pasar el lunes?")):
            m.update(text=x, cached=True)
        self.assertEqual(len(sources.whatsapp({"channels": ["whatsapp"]}, NOW)[0]), 1)

    def test_only_unread_personal_chats_with_substance(self):
        sources.run = fake_run({"new": [
            {"chat_id": "5491100000001@c.us", "name": "Лена", "new": 2, "unread": 2, "last": "2026-10-10T11:30-03:00",
             "preview": "Привет, пришлёшь договор до вечера?"},
            {"chat_id": "5491100000002@c.us", "name": "Миша", "new": 1, "unread": 0, "last": "2026-10-10T11:00-03:00",
             "preview": "Я уже ответил"},                                           # прочитано — нет
            {"chat_id": "5491100000003@c.us", "name": "Мастер", "new": 1, "unread": 1, "last": "2026-10-10T10:00-03:00",
             "preview": "Gracias!"},                                                 # закрывающее — нет
            {"chat_id": "120363@g.us", "name": "Соседи", "new": 9, "unread": 9, "last": "2026-10-10T10:00-03:00",
             "preview": "Кто идёт на собрание?"},                                    # группа без срочного — нет
        ]})
        items, boxes, errors = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        self.assertEqual([i["from"] for i in items], ["Лена"])
        self.assertEqual(items[0]["src"], "whatsapp")
        self.assertEqual(items[0]["at"], "2026-10-10T14:30:00Z")
        self.assertEqual(boxes, {"wa:whatsapp:5491100000001@c.us"})
        self.assertEqual(errors, [])

    def test_card_is_the_text_of_new_messages_after_owner_reply_only(self):
        """12.10: в карточке был счётчик («4 текстовых»), а после ответа владельца поднималось уже отвеченное."""
        def m(mid, t, text="", cached=True, kind="chat"):
            return {"id": mid, "t": t, "type": kind, "text": text, "cached": cached}
        chat = {"chat_id": "5491100000005@c.us", "name": "Мастер", "new": 4, "unread": 3, "last": "2026-10-10T11:36-03:00",
                "out_last_t": 150, "preview": "Hoy nos vemos como siempre?", "kinds": {"chat": 4},
                "messages": [m("a", 100, "Buen día!"), m("b", 200, "Llego a las 16"), m("c", 300, cached=False),
                             m("s", 310, kind="notification_template"), m("d", 400, cached=False)]}
        sources._WA_READ.clear()
        sources.run = fake_run({"thread": {"messages": [{"id": "c", "out": False, "body": "Estoy en camino"}]},
                                "new": [chat]})
        items, _, _ = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        self.assertEqual(items[0]["text"], "Llego a las 16 · Estoy en camino · Hoy nos vemos como siempre?")
        self.assertNotIn("Buen día", items[0]["text"])            # на это он уже ответил
        self.assertTrue(items[0]["key"].endswith(":d"))           # ключ — последнее ждущее сообщение
        sources.run = fake_run({"new": [{**chat, "last": "2026-10-10T11:40-03:00", "messages": chat["messages"] + [
            m("s2", 500, kind="gp2")]}]})
        again, _, _ = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        self.assertEqual(again[0]["key"], items[0]["key"])        # служебное событие второй карточкой не станет
        sources.run = fake_run({"new": [{**chat, "out_last_t": 450}]})
        self.assertEqual(sources.whatsapp({"channels": ["whatsapp"]}, NOW)[0], [])   # ответил после всех — не поднимаем

    def test_text_missing_from_the_copy_is_read_from_the_chat_not_asked_of_the_owner(self):
        """14.10, владелец: «Чё, я тебе должен чаты, что ли, открывать?» — нет текста в копии, читаем чат сами (один раз);
        счётчик непрочитанных, обнулённый нами, пункт не закрывает — закрывает только его ответ."""
        sources._WA_OPENED.clear(); sources._WA_READ.clear(); sources._WA_TEXT.clear()
        chat = {"chat_id": "5491100000007@c.us", "name": "Отель", "new": 2, "unread": 2, "last": "2026-10-10T11:36-03:00",
                "out_last_t": 100, "preview": "", "messages": [
                    {"id": "x1", "t": 200, "type": "chat", "text": "", "cached": False},
                    {"id": "x2", "t": 300, "type": "chat", "text": "", "cached": False}]}
        calls = []

        def run(cmd, timeout=90):
            calls.append(cmd)
            if "thread" in cmd:
                return json.dumps({"messages": [{"id": "x1", "out": False, "body": "Buen dia!"},
                                                {"id": "x2", "out": False, "body": "Me deja su nombre?"}]})
            return json.dumps([chat])
        sources.run = run
        items, boxes, _ = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        self.assertEqual(items[0]["text"], "Buen dia! · Me deja su nombre?")
        self.assertEqual(calls[1][1:3], ["thread", "5491100000007"])
        chat["unread"] = 0                                         # чат открыли мы — счётчик обнулился
        items, boxes, _ = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        self.assertEqual([i["from"] for i in items], ["Отель"])     # пункт остаётся, пока он не ответил
        self.assertEqual(sum("thread" in c for c in calls), 1)      # и чат второй раз не открываем
        chat["out_last_t"] = 400                                    # ответил — пункт уходит
        self.assertEqual(sources.whatsapp({"channels": ["whatsapp"]}, NOW)[0], [])

    def test_work_group_whole_thread_after_owner_reply_with_authors(self):
        """14.10, владелец: «analizar los grupos … escalar al inbox» — рабочая группа (groups в sources.json) идёт в разбор
        не только срочным и не только непрочитанным: прочитал — не значит ответил. Текст — реплики с авторами."""
        sources._WA_OPENED.clear(); sources._WA_READ.clear(); sources._WA_TEXT.clear(); sources._WA_WHO.clear()
        chat = {"chat_id": "120363999@g.us", "name": "Ремонт дома", "new": 4, "unread": 0, "out_last_t": 100,
                "last": "2026-10-10T11:36-03:00", "preview": "", "messages": [
                    {"id": "g0", "t": 90, "type": "chat", "text": "", "cached": False},
                    {"id": "g1", "t": 200, "type": "gp2", "text": "", "cached": False},
                    {"id": "g2", "t": 300, "type": "chat", "text": "", "cached": False},
                    {"id": "g3", "t": 310, "type": "chat", "text": "", "cached": False},
                    {"id": "g4", "t": 400, "type": "chat", "text": "", "cached": False}]}
        calls = []

        def run(cmd, timeout=90):
            calls.append(cmd)
            if "thread" in cmd:
                return json.dumps({"messages": [
                    {"id": "g0", "author": "Аня", "out": False, "body": "старое, на это он ответил"},
                    {"id": "g2", "author": "Аня", "out": False, "body": "Починить бак — 30 000, подтверди"},
                    {"id": "g3", "author": "Аня", "out": False, "body": "И замки в список"},
                    {"id": "g4", "author": "Боря", "out": False, "body": "Без разницы, где покупать"}]})
            return json.dumps([chat, {**chat, "chat_id": "120363111@g.us", "name": "Соседи"}])
        sources.run = run
        items, _, _ = sources.whatsapp({"channels": ["whatsapp"], "groups": ["Ремонт дома"]}, NOW)
        self.assertEqual([i["from"] for i in items], ["Ремонт дома"])     # чужая группа без срочного — по-прежнему нет
        self.assertTrue(items[0]["team"])
        self.assertEqual(items[0]["text"], "Аня: Починить бак — 30 000, подтверди · И замки в список · "
                                           "Боря: Без разницы, где покупать")
        self.assertEqual(calls[1][1:3], ["thread", "Ремонт дома"])
        self.assertTrue(items[0]["key"].endswith(":g4"))
        chat["out_last_t"] = 450                                          # ответили в группе — пункт уходит
        self.assertEqual(sources.whatsapp({"channels": ["whatsapp"], "groups": ["120363999@g.us"]}, NOW)[0], [])

    def test_all_groups_whole_thread_without_team_and_skip_list(self):
        """20.10: all_groups — в Inbox все группы, кроме skip_groups (имя или id): ветка целиком, как у рабочей, но признак
        team (он открывает автоответ proactivity) — только у групп из прежнего списка groups."""
        sources._WA_OPENED.clear(); sources._WA_READ.clear(); sources._WA_TEXT.clear(); sources._WA_WHO.clear()
        msgs = [{"id": "g2", "t": 300, "type": "chat", "text": "", "cached": False},
                {"id": "g4", "t": 400, "type": "chat", "text": "", "cached": False}]
        rows = [{"chat_id": "120363999@g.us", "name": "Ремонт дома", "unread": 0, "out_last_t": 100,
                 "last": "2026-10-10T11:36-03:00", "preview": "", "messages": msgs},
                {"chat_id": "120363111@g.us", "name": "Соседи", "unread": 0, "out_last_t": 100,
                 "last": "2026-10-10T11:36-03:00", "preview": "", "messages": msgs},
                {"chat_id": "120363222@g.us", "name": "Спам-акции", "unread": 2, "out_last_t": 100,
                 "last": "2026-10-10T11:36-03:00", "preview": "", "messages": msgs}]

        def run(cmd, timeout=90):
            if "thread" in cmd:
                return json.dumps({"messages": [
                    {"id": "g2", "author": "Аня", "out": False, "body": "Кто заберёт ключи?"},
                    {"id": "g4", "author": "Боря", "out": False, "body": "Я после обеда"}]})
            return json.dumps(rows)
        sources.run = run
        cfg = {"channels": ["whatsapp"], "all_groups": True, "skip_groups": ["Спам-акции"], "groups": ["Ремонт дома"]}
        items, _, _ = sources.whatsapp(cfg, NOW)
        got = {i["from"]: i for i in items}
        self.assertEqual(sorted(got), ["Ремонт дома", "Соседи"])            # спамная пропущена, прочитанное — тоже в разбор
        self.assertTrue(got["Ремонт дома"]["team"])
        self.assertNotIn("team", got["Соседи"])                             # автоответ новой группе не открываем
        self.assertEqual(got["Соседи"]["text"], "Аня: Кто заберёт ключи? · Боря: Я после обеда")
        self.assertIn("группа", got["Соседи"]["where"])
        cfg["skip_groups"] = ["120363111@g.us", "Спам-акции"]               # по id тоже
        self.assertEqual([i["from"] for i in sources.whatsapp(cfg, NOW)[0]], ["Ремонт дома"])
        cfg.pop("all_groups")                                               # выключено — как раньше: только groups
        self.assertEqual([i["from"] for i in sources.whatsapp({**cfg, "skip_groups": []}, NOW)[0]], ["Ремонт дома"])

    def test_group_message_read_but_still_blank_does_not_hide_the_rest(self):
        """20.10: «Pampa Salta» не выходила в Inbox сутки — у двух реплик чат прочитан, а текста нет (вёрстка WhatsApp Web
        отдала пустое тело), и вся группа из 14 сообщений висела «не прочитан — повторю». Реплика, которую чат отдал
        пустой, остальное не держит; если текста нет ни у одной — пункта нет, как раньше."""
        sources._WA_OPENED.clear(); sources._WA_READ.clear(); sources._WA_TEXT.clear(); sources._WA_WHO.clear()
        sources._WA_BLANK.clear()
        chat = {"chat_id": "120363410@g.us", "name": "Поездка", "unread": 3, "out_last_t": 0,
                "last": "2026-10-10T11:36-03:00", "preview": "", "messages": [
                    {"id": "p1", "t": 200, "type": "chat", "text": "", "cached": True},
                    {"id": "p2", "t": 300, "type": "chat", "text": "", "cached": True},
                    {"id": "p3", "t": 400, "type": "chat", "text": "", "cached": True}]}
        bodies = {"p1": "Кто едет в субботу?", "p2": "", "p3": "Я, размер M"}

        def run(cmd, timeout=90):
            if "thread" in cmd:
                return json.dumps({"messages": [{"id": k, "author": "Аня", "out": False, "body": v}
                                                for k, v in bodies.items()]})
            return json.dumps([chat])
        sources.run = run
        items, _, _ = sources.whatsapp({"channels": ["whatsapp"], "groups": ["Поездка"]}, NOW)
        self.assertEqual([i["from"] for i in items], ["Поездка"])
        self.assertEqual(items[0]["text"], "Аня: Кто едет в субботу? · Я, размер M")
        sources._WA_READ.clear(); sources._WA_TEXT.clear(); sources._WA_BLANK.clear()
        bodies.update(p1="", p3="")                                         # пусто у всех — пункта нет
        self.assertEqual(sources.whatsapp({"channels": ["whatsapp"], "groups": ["Поездка"]}, NOW)[0], [])

    def test_no_item_without_text_the_chat_is_read_again_later(self):
        """14.10, владелец: «не говорить мне, что они непрочитаны» — не прочитали чат — пункта нет (строка в лог, не в плашку),
        через WA_READ_AGAIN читаем снова; ни «без текста», ни «не открывали» в пункте."""
        sources._WA_OPENED.clear(); sources._WA_READ.clear(); sources._WA_TEXT.clear()
        chat = {"chat_id": "5491100000008@c.us", "name": "Банк", "new": 2, "unread": 2, "last": "2026-10-10T11:36-03:00",
                "out_last_t": 100, "preview": "", "messages": [
                    {"id": "y1", "t": 200, "type": "chat", "text": "", "cached": False},
                    {"id": "y2", "t": 300, "type": "chat", "text": "", "cached": False}]}
        sources.run = fake_run({"thread": OSError("вкладка занята"), "new": [chat]})
        items, _, errors = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        self.assertEqual((items, errors), ([], []))            # не поломка вкладки — плашку не красим
        for k in sources._WA_READ:
            sources._WA_READ[k] -= sources.WA_READ_AGAIN + 1
        sources.run = fake_run({"thread": {"messages": [{"id": "y1", "out": False, "body": "Hola"},
                                                        {"id": "y2", "out": False, "body": "Me llamás?"}]},
                                "new": [chat]})
        items, _, _ = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        self.assertEqual(items[0]["text"], "Hola · Me llamás?")

    def test_owner_replies_before_unread_come_as_context_from_the_verified_saved_copy(self):
        """20.10: разборщик не видел прежних реплик владельца у пунктов WhatsApp — `wa new` отдаёт только
        входящие. Контекст — из сохранённой копии треда (--cached: чат не открывается), только строки с source v1
        и номером аккаунта канала; непроверенная копия контекста не даёт."""
        sources._WA_OPENED.clear(); sources._WA_READ.clear(); sources._WA_TEXT.clear(); getattr(sources, "_WA_CTX", {}).clear()
        cid, acct = "5491100000009@c.us", "5491100000099"

        def row(mid, out, body, kind="text", when="7:32 PM, 10/10/2026"):
            return {"id": mid, "out": out, "body": body, "kind": kind, "when": when, "author": "",
                    "source": {"version": 1, "channel": "whatsapp", "account": acct, "peer": cid,
                               "raw_id": f"{'true' if out else 'false'}_{cid}_{mid}",
                               "captured_at": "2026-10-10T19:40:00-03:00"}}
        copy = {"chat_id": cid, "title": "Пабло", "messages": [
            row("a", False, "Te hago 340000 todo el trabajo"), row("b", True, "Dale, está ok. Pasame el CBU"),
            row("s", False, "", kind="system"), row("v", False, "", kind="voice"),
            row("c", False, "Lo ideal sería guardar energía")]}
        chat = {"chat_id": cid, "name": "Пабло", "new": 1, "unread": 1, "last": "2026-10-10T19:36-03:00",
                "out_last_t": 150, "preview": "Lo ideal sería guardar energía",
                "messages": [{"id": "c", "t": 300, "type": "chat", "text": "Lo ideal sería guardar energía", "cached": True}]}
        calls = []

        def run(cmd, timeout=90):
            calls.append(cmd)
            return json.dumps(copy if "thread" in cmd else [chat])
        sources.run = run
        cfg = {"channels": ["whatsapp"], "accounts": {"whatsapp": acct}}
        items, _, _ = sources.whatsapp(cfg, NOW)
        self.assertEqual(items[0]["text"], "Lo ideal sería guardar energía")
        self.assertEqual([(c["me"], c["text"]) for c in items[0]["context"]],
                         [(False, "Te hago 340000 todo el trabajo"), (True, "Dale, está ok. Pasame el CBU"),
                          (False, "[голосовое]")])
        self.assertTrue(items[0]["context"][0]["at"].startswith("2026-10-1"))
        self.assertEqual(main.msg_post(items[0], False, {})["context"], items[0]["context"])
        self.assertTrue(all("--cached" in c for c in calls if "thread" in c))   # чат ради контекста не открываем
        sources.whatsapp(cfg, NOW)
        self.assertEqual(len([c for c in calls if "thread" in c]), 1)            # копию читаем раз на сообщение
        # копия без source v1 (или чужой аккаунт) — не история этого чата: контекста нет
        sources._WA_CTX.clear()
        copy["messages"] = [{k: v for k, v in m.items() if k != "source"} for m in copy["messages"]]
        self.assertNotIn("context", sources.whatsapp(cfg, NOW)[0][0])
        sources._WA_CTX.clear()
        self.assertNotIn("context", sources.whatsapp({"channels": ["whatsapp"]}, NOW)[0][0])   # номер аккаунта не задан

    def test_unread_media_without_text_still_shows(self):
        sources.run = fake_run({"new": [
            {"chat_id": "5491100000004@c.us", "name": "Электрик", "new": 3, "unread": 1,
             "last": "2026-10-10T09:12-03:00", "preview": ""}]})
        items, _, _ = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        self.assertEqual([i["from"] for i in items], ["Электрик"])
        self.assertIn("1", items[0]["text"])

    def test_one_number_unreadable_is_a_warning_all_unreadable_is_a_failure(self):
        sources.run = fake_run({"--channel a": [], "--channel b": OSError("no tab")})
        _, _, errors = sources.whatsapp({"channels": ["a", "b"]}, NOW)
        self.assertEqual(len(errors), 1)
        sources.run = fake_run({"--channel": OSError("Chrome off")})
        with self.assertRaises(OSError):
            sources.whatsapp({"channels": ["a", "b"]}, NOW)


class WaVoice(unittest.TestCase):
    """14.10: голосовое WhatsApp — файл через `wamedia --voice`, расшифровка текстом поста, строки-иконки не показываем."""
    CHAT = {"chat_id": "5491100000009@c.us", "name": "Jorge", "new": 1, "unread": 1, "last": "2026-10-10T11:30-03:00",
            "preview": "ic-keyboard-voice-filled0:32", "out_last_t": 0,
            "messages": [{"id": "V1", "t": 200, "type": "ptt", "text": "", "cached": False}]}

    def setUp(self):
        self._run, self._tr = sources.run, sources._transcript
        self.d = tempfile.mkdtemp()
        os.environ["HUB_STATE_DIR"] = self.d
        sources._WA_MEDIA.clear()
        sources._WA_VOICE.clear()
        getattr(sources, "_WA_VOICE_TRIES", {}).clear()
        sources._WA_OPENED.clear()

    def tearDown(self):
        sources.run, sources._transcript = self._run, self._tr
        os.environ["HUB_STATE_DIR"] = "/tmp/teams-ext-test"

    def test_icon_names_in_preview_become_words(self):
        self.assertEqual(sources.clean_preview("ic-keyboard-voice-filled0:32"), "[голосовое 0:32]")
        self.assertEqual(sources.clean_preview("wds-ic-keyboard-voice-filled 1:05"), "[голосовое 1:05]")
        self.assertEqual(sources.clean_preview("ic-videocam-filled0:14"), "[видео 0:14]")
        self.assertEqual(sources.clean_preview("ic-photo-camera-filled Foto"), "[фото] Foto")
        self.assertEqual(sources.clean_preview("ic-unknown-filled Hola"), "Hola")
        self.assertEqual(sources.clean_preview("Hola, ¿cómo estás?"), "Hola, ¿cómo estás?")

    def test_voice_without_file_says_it_was_not_downloaded_and_retries_three_times(self):
        """24.10: голосовое не скачалось — так и пишем (не «[голосовое]» и не иконку), причина в логе;
        на следующих тактах пробуем ещё, всего до трёх раз; скачалось — тот же пункт с расшифровкой."""
        calls = []

        def run(cmd, timeout=90):
            calls.append(cmd)
            if "--voice" in cmd:
                raise OSError("нет вкладки")
            return json.dumps([self.CHAT])
        sources.run = run
        cfg = {"channels": ["whatsapp"]}
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            items, _, _ = sources.whatsapp(cfg, NOW)
        self.assertEqual(items[0]["text"], "голосовое не скачалось")
        self.assertNotIn("ic-", items[0]["text"])
        self.assertIn("V1 не скачалось (попытка 1 из 3): нет вкладки", err.getvalue())
        sources.whatsapp(cfg, NOW)   # тот же такт: сразу не повторяем
        self.assertEqual(len([c for c in calls if "--voice" in c]), 1)
        for _ in range(4):           # следующие такты: ещё две попытки, потом бросаем
            for k, (n, _t) in list(sources._WA_VOICE_TRIES.items()):
                sources._WA_VOICE_TRIES[k] = (n, 0)
            with contextlib.redirect_stderr(io.StringIO()):
                items, _, _ = sources.whatsapp(cfg, NOW)
        self.assertEqual(len([c for c in calls if "--voice" in c]), 3)
        self.assertEqual(items[0]["text"], "голосовое не скачалось")

    def test_voice_retry_that_succeeds_gives_the_transcript(self):
        f = os.path.join(self.d, "5491100000009-V1.ogg")
        with open(f, "wb") as fh:
            fh.write(b"OggS")
        answers = [[{"id": "V1", "kind": "voice", "error": "нет в хранилище вкладки"}],
                   [{"id": "V1", "kind": "voice", "mime": "audio/ogg", "path": f, "via": "store",
                     "transcript": "Fueron al hotel"}]]

        def run(cmd, timeout=90):
            return json.dumps(answers.pop(0)) if "--voice" in cmd else json.dumps([self.CHAT])
        sources.run = run
        cfg = {"channels": ["whatsapp"]}
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            items, _, _ = sources.whatsapp(cfg, NOW)
        self.assertEqual(items[0]["text"], "голосовое не скачалось")
        self.assertIn("нет в хранилище вкладки", err.getvalue())
        for k, (n, _t) in list(sources._WA_VOICE_TRIES.items()):
            sources._WA_VOICE_TRIES[k] = (n, 0)
        items, _, _ = sources.whatsapp(cfg, NOW)
        self.assertEqual(items[0]["text"], "🎤 Fueron al hotel")
        self.assertEqual(items[0]["key"], "wa:whatsapp:5491100000009@c.us:V1")   # тот же пункт — пост с тем же id
        self.assertEqual(len(items[0]["media"]), 1)
        self.assertNotIn("5491100000009@c.us", sources._WA_OPENED)   # из хранилища вкладки — чат не открывали

    def test_voice_is_downloaded_transcribed_and_attached(self):
        f = os.path.join(self.d, "5491100000009-V1.ogg")
        with open(f, "wb") as fh:
            fh.write(b"OggS")
        calls = []

        def run(cmd, timeout=90):
            calls.append(cmd)
            if "--voice" in cmd:
                return json.dumps([{"id": "V1", "kind": "voice", "mime": "audio/ogg", "dur": "0:32", "path": f}])
            return json.dumps([self.CHAT])
        sources.run = run
        sources._transcript = lambda p: "Quieren implementar el lunes"
        cfg = {"channels": ["whatsapp"]}
        items, _, _ = sources.whatsapp(cfg, NOW)
        it = items[0]
        self.assertEqual(it["text"], "🎤 Quieren implementar el lunes")
        self.assertEqual([(m["kind"], m["name"], m["id"], m.get("dur")) for m in it["media"]],
                         [("voice", "5491100000009-V1.ogg", "wa:5491100000009@c.us:V1", 32)])   # секунды числом
        self.assertTrue(it["media"][0]["url"].startswith("/api/file?path="))
        v = [c for c in calls if "--voice" in c][0]
        self.assertEqual(v[v.index("--only") + 1], "V1")
        self.assertEqual(v[v.index("--lang") + 1], "es")   # расшифровка WhatsApp — wizper с языком (wamedia --transcribe)
        self.assertIn("--transcribe", v)
        self.assertIn(os.path.join(self.d, "attachments", "inbox", "wa"), v)
        sources.whatsapp(cfg, NOW)   # то же сообщение: чат второй раз не открываем
        self.assertEqual(len([c for c in calls if "--voice" in c]), 1)

    def test_voice_next_to_text_keeps_both_in_order(self):
        chat = {**self.CHAT, "unread": 2, "messages": [
            {"id": "V1", "t": 200, "type": "ptt", "text": "", "cached": False},
            {"id": "T1", "t": 300, "type": "chat", "text": "Y esto también", "cached": True}]}
        f = os.path.join(self.d, "5491100000009-V1.ogg")
        with open(f, "wb") as fh:
            fh.write(b"OggS")
        sources.run = fake_run({"--voice": [{"id": "V1", "kind": "voice", "mime": "audio/ogg", "path": f}], "new": [chat]})
        sources._transcript = lambda p: "Primero el audio"
        items, _, _ = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        self.assertEqual(items[0]["text"], "🎤 Primero el audio · Y esto también")


class Telegram(unittest.TestCase):
    def setUp(self):
        self._run = sources.run
        self._last, self._seen = getattr(sources, "WA_LAST", None), getattr(sources, "SEEN", None)
        sources.WA_LAST, sources.SEEN = {}, set()

    def tearDown(self):
        sources.run = self._run
        for k, v in (("WA_LAST", self._last), ("SEEN", self._seen)):
            if v is None: delattr(sources, k)
            else: setattr(sources, k, v)

    T0 = NOW.timestamp() - 3 * 3600   # граница: канал прошёл круг три часа назад
    CFG = {"cmd": "tg-cli", "send": "send-cli"}   # в живых настройках команды заданы явно

    def read_chat(self, *msgs, out=0, unread=0):
        """Личный чат, прочитанный на телефоне: счётчик 0, входящие в выдаче есть."""
        return {"chat_id": "3123400", "name": "Клиентка", "unread": unread, "group": False,
                "last": "2026-10-10T11:40-03:00", "preview": msgs[-1][2] if msgs else "", "out_last_t": out,
                "messages": [{"id": i, "t": t, "type": "chat", "text": x, "out": False} for i, t, x in msgs]}

    def tg(self, *chats):
        calls = []
        def run(cmd, timeout=90):
            calls.append(cmd)
            if cmd[1] == "new":
                return json.dumps(list(chats))
            raise OSError("не та команда")
        sources.run = run
        return calls

    def test_message_read_on_the_phone_after_the_bound_still_comes(self):
        """07.11: входящее, которое владелец прочитал в Telegram на телефоне раньше круга, — счётчик 0,
        и сборщик его пропускал. Новое — что пришло после границы, а не только непрочитанное."""
        sources.WA_LAST["*telegram"] = self.T0
        calls = self.tg(self.read_chat(("10", self.T0 + 600, "Hola, mañana pueden venir a revisar el equipo?"),
                                       out=self.T0 - 100))
        items, boxes, _ = sources.telegram(self.CFG, NOW)
        self.assertEqual([i["from"] for i in items], ["Клиентка"])
        self.assertEqual(boxes, {"tg:3123400"})
        self.assertIn("--read-hours", calls[0])          # и прочитанные чаты просим у команды
        self.assertEqual(calls[0][0], "tg-cli")
        self.assertEqual(sources.WA_LAST["tg:3123400"], self.T0 + 600)   # учтённое запомнено

    def test_counted_message_does_not_come_twice(self):
        sources.WA_LAST["*telegram"] = self.T0
        chat = self.read_chat(("10", self.T0 + 600, "Hola, mañana pueden venir a revisar el equipo?"))
        self.tg(chat)
        self.assertEqual(len(sources.telegram(self.CFG, NOW)[0]), 1)
        self.tg(chat)
        self.assertEqual(sources.telegram(self.CFG, NOW)[0], [])

    def test_first_round_without_memory_does_not_raise_old_reads(self):
        self.tg(self.read_chat(("10", self.T0 + 600, "Hola, mañana pueden venir a revisar el equipo?")))
        self.assertEqual(sources.telegram(self.CFG, NOW)[0], [])
        self.assertEqual(sources.WA_LAST.get("*telegram"), NOW.timestamp())   # канал засеян

    def test_reply_from_the_phone_closes_it(self):
        sources.WA_LAST["*telegram"] = self.T0
        self.tg(self.read_chat(("10", self.T0 + 600, "Hola, mañana pueden venir a revisar el equipo?"),
                               out=self.T0 + 900))
        self.assertEqual(sources.telegram(self.CFG, NOW)[0], [])

    def test_old_command_without_the_flag_still_works(self):
        sources.WA_LAST["*telegram"] = self.T0
        chat = self.read_chat(("10", self.T0 + 600, "Pueden venir mañana?"), unread=1)
        calls = []
        def run(cmd, timeout=90):
            calls.append(cmd)
            if "--read-hours" in cmd:
                raise OSError("tg-cli: error: unrecognized arguments: --read-hours 48")
            return json.dumps([chat]) if cmd[1] == "new" else ""
        sources.run = run
        items, _, _ = sources.telegram(self.CFG, NOW)
        self.assertEqual([i["from"] for i in items], ["Клиентка"])
        self.assertEqual(len([c for c in calls if c[1] == "new"]), 2)


    def test_personal_chat_card_groups_quiet_and_reply_goes_through_send(self):
        sources.run = fake_run({"new": [
            {"chat_id": "3123499", "name": "Лена", "unread": 2, "group": False, "last": "2026-10-10T11:30-03:00",
             "preview": "Пришлёшь договор?", "out_last_t": 0,
             "messages": [{"id": "10", "text": "Привет", "type": "chat", "out": False, "t": 1},
                          {"id": "11", "text": "Пришлёшь договор?", "type": "chat", "out": False, "t": 2}]},
            {"chat_id": "-100500", "name": "Соседи", "unread": 3, "group": True, "last": "2026-10-10T10:00-03:00",
             "preview": "Кто идёт?", "out_last_t": 0,
             "messages": [{"id": "5", "text": "Кто идёт?", "type": "chat", "out": False, "t": 1, "from": "Ира"}]},
            {"chat_id": "77", "name": "Вася", "unread": 1, "group": False, "last": "2026-10-10T10:00-03:00",
             "preview": "спасибо", "out_last_t": 0,
             "messages": [{"id": "9", "text": "спасибо", "type": "chat", "out": False, "t": 1}]},
        ]})
        items, boxes, errors = sources.telegram({}, NOW)
        self.assertEqual([i["from"] for i in items], ["Лена"])   # группа без срочного и «спасибо» — нет
        self.assertEqual(items[0]["src"], "telegram")
        self.assertEqual(items[0]["text"], "Привет · Пришлёшь договор?")
        self.assertEqual(boxes, {"tg:3123499"})
        calls = []
        sources.run = lambda cmd, timeout=0: calls.append(cmd) or ""
        knows, sources.send_knows = sources.send_knows, lambda cmd, flag: flag != "--json"
        try:
            sources.reply(items[0]["ref"], "Да, вечером")
        finally:
            sources.send_knows = knows
        self.assertEqual(calls[0][1:], ["tg", "--to", "3123499", "--text", "Да, вечером",
                                        "--who", "Лена", "--about", "Привет · Пришлёшь договор?"])   # 20.10: карточка контакта

    def test_personal_chat_carries_owner_replies_before_unread_as_context(self):
        """20.10: разборщику нужна переписка, на что отвечают; ветка kind:thread выходит только по просьбе
        владельца. `tgnew new` уже отдаёт сообщения до непрочитанного (его ответы) — они идут в пост полем context."""
        sources.run = fake_run({"new": [
            {"chat_id": "33", "name": "Коля", "unread": 1, "group": False, "last": "2026-10-10T11:30-03:00",
             "preview": "С молнией?", "out_last_t": 3,
             "messages": [{"id": "1", "text": "Как дела?", "type": "chat", "out": False, "t": 1, "from": "Коля"},
                          {"id": "2", "text": "Сегодня гроза", "type": "chat", "out": True, "t": 2, "from": ""},
                          {"id": "3", "text": "Сидим   дома", "type": "chat", "out": True, "t": 3, "from": ""},
                          {"id": "4", "text": "С молнией?", "type": "chat", "out": False, "t": 4, "from": "Коля"}]}]})
        items, _, _ = sources.telegram({}, NOW)
        self.assertEqual(items[0]["text"], "С молнией?")
        self.assertEqual([(c["me"], c["text"]) for c in items[0]["context"]],
                         [(False, "Как дела?"), (True, "Сегодня гроза"), (True, "Сидим дома")])
        self.assertEqual(items[0]["context"][0]["at"], "1970-01-01T00:00:01Z")
        post = main.msg_post(items[0], False, {})
        self.assertEqual(post["context"], items[0]["context"])
        # пост больше 2000 знаков: сначала уходит старый контекст, текст сообщения целым
        long = dict(items[0], text="я" * 1150, context=[{"me": True, "text": "к" * 240, "at": "", "from": ""}] * 6)
        sent = []
        spool, main.spool = main.spool, type("S", (), {"put": staticmethod(lambda *a, **k: sent.append(a[3]))})
        limit, main.POST_MAX = main.POST_MAX, 2000   # ядро до Plugin API 1.22; новое примет пост до 20 000 целиком
        try:
            main.post(main.msg_post(long, False, {}))
        finally:
            main.spool, main.POST_MAX = spool, limit
        got = json.loads(sent[0]["text"])
        self.assertEqual(got["text"], "я" * 1150)
        self.assertTrue(0 < len(got["context"]) < 6)
        self.assertLessEqual(len(sent[0]["text"]), 2000)

    def test_work_group_read_whole_with_authors(self):
        sources.run = fake_run({"new": [
            {"chat_id": "-100777", "name": "Дача", "unread": 0, "group": True, "last": "2026-10-10T11:30-03:00",
             "preview": "", "out_last_t": 5,
             "messages": [{"id": "1", "text": "давно", "type": "chat", "out": False, "t": 1, "from": "Ира"},
                          {"id": "7", "text": "Кто купит краску?", "type": "chat", "out": False, "t": 7, "from": "Ира"},
                          {"id": "8", "text": "Я могу", "type": "chat", "out": False, "t": 8, "from": "Олег"}]}]})
        items, _, _ = sources.telegram({"groups": ["Дача"]}, NOW)
        self.assertEqual(items[0]["text"], "Ира: Кто купит краску? · Олег: Я могу")
        self.assertTrue(items[0]["team"])
        self.assertEqual(sources.telegram({}, NOW)[0], [])                  # не в списке — как раньше

    def test_all_groups_whole_without_team_except_skipped(self):
        """20.10: all_groups/skip_groups в Telegram — то же, что в WhatsApp; без all_groups — прежнее поведение."""
        sources.run = fake_run({"new": [
            {"chat_id": "-100777", "name": "Дача", "unread": 0, "group": True, "last": "2026-10-10T11:30-03:00",
             "preview": "", "out_last_t": 5,
             "messages": [{"id": "7", "text": "Кто купит краску?", "type": "chat", "out": False, "t": 7, "from": "Ира"},
                          {"id": "8", "text": "Я могу", "type": "chat", "out": False, "t": 8, "from": "Олег"}]},
            {"chat_id": "-100888", "name": "Крипто-сигналы", "unread": 5, "group": True,
             "last": "2026-10-10T11:30-03:00", "preview": "", "out_last_t": 0,
             "messages": [{"id": "9", "text": "Покупай", "type": "chat", "out": False, "t": 9, "from": "Бот"}]}]})
        items, _, _ = sources.telegram({"all_groups": True, "skip_groups": ["-100888"]}, NOW)
        self.assertEqual([i["from"] for i in items], ["Дача"])
        self.assertEqual(items[0]["text"], "Ира: Кто купит краску? · Олег: Я могу")
        self.assertNotIn("team", items[0])
        self.assertEqual(sources.telegram({"skip_groups": ["-100888"]}, NOW)[0], [])   # выключено — как раньше

    def test_all_groups_public_group_owner_never_wrote_is_not_sent(self):
        """05.12: публичная группа, где владелец не писал (out_last_t 0), при all_groups не идёт в разбор: каждое новое
        сообщение иначе несло бы всю старую непрочитанную историю. Рабочая (groups) — как раньше."""
        rows = {"new": [
            {"chat_id": "-100999", "name": "Публичный чат", "unread": 22, "group": True,
             "last": "2026-10-10T11:30-03:00", "preview": "", "out_last_t": 0,
             "messages": [{"id": str(i), "text": f"старое {i}", "type": "chat", "out": False, "t": i, "from": "Кто-то"}
                          for i in range(1, 19)]}]}
        sources.run = fake_run(rows)
        items, boxes, _ = sources.telegram({"all_groups": True}, NOW)
        self.assertEqual(items, [])
        self.assertEqual(boxes, set())
        items, _, _ = sources.telegram({"all_groups": True, "groups": ["Публичный чат"]}, NOW)   # рабочая — целиком
        self.assertEqual(len(items), 1)

    def test_reply_carries_files_and_a_native_reply_to(self):
        # 13.10: ответ с файлами и ответ-цитата на конкретное сообщение; реакция — на выбранное, не на последнее
        calls = []
        sources.run = lambda cmd, timeout=0: calls.append(cmd) or ""
        ref = {"tg": "3123499", "send": "send", "cmd": "tgnew"}
        sources.reply(ref, "вот", files=["/a/1.png", "/a/2.pdf"], reply_to="42", quote="Пришлёшь?")
        self.assertEqual(calls[0], ["send", "tg", "--to", "3123499", "--text", "вот", "--file", "/a/1.png",
                                    "--file", "/a/2.pdf", "--reply-to", "42"])
        sources.reply({"wa": "whatsapp", "to": "5491@c.us", "send": "send"}, "ок", files=["/a/1.png"],
                      reply_to="ABC", quote="Во сколько?")
        self.assertEqual(calls[1], ["send", "wa", "--to", "5491@c.us", "--channel", "whatsapp",
                                    "--text", "> Во сколько?\nок", "--file", "/a/1.png"])   # WA — цитата текстом
        sources.react(ref, "👍", "41")
        self.assertEqual(calls[2], ["tgnew", "react", "3123499", "41", "--emoji", "👍"])

    def test_page_goes_older_than_a_message_and_searches(self):
        items = [{"id": str(n), "text": f"сообщение {n}" + (" договор" if n == 3 else ""), "from": "Лена"} for n in range(10)]
        self.assertEqual([i["id"] for i in sources.page(items, 3, before="5")], ["2", "3", "4"])
        self.assertEqual([i["id"] for i in sources.page(items, 20, search="ДОГОВОР")], ["3"])
        self.assertEqual(len(sources.page(items, 4)), 4)

    def test_amend_own_message_only_in_telegram(self):
        calls = []
        sources.run = lambda cmd, timeout=0: calls.append(cmd) or ""
        sources.amend({"tg": "77", "cmd": "tgnew"}, "41", "Исправлено")
        sources.amend({"tg": "77", "cmd": "tgnew"}, "41")
        self.assertEqual(calls, [["tgnew", "edit", "77", "41", "--text", "Исправлено"], ["tgnew", "delete", "77", "41"]])
        for ref in ({"wa": "w", "to": "1@c.us"}, {"mail": "a@b.c", "thread": "t"}):
            with self.assertRaises(OSError):
                sources.amend(ref, "1", "x")

    def test_mark_read_goes_to_the_source_and_teams_refuses(self):
        calls = []
        sources.run = lambda cmd, timeout=0: calls.append(cmd) or ""
        sources.mark_read({"tg": "77", "cmd": "tgnew"})
        sources.mark_read({"mail": "a@b.c", "thread": "t1", "cmd": "gogx"})
        sources.mark_read({"wa": "whatsapp", "to": "5491@c.us", "cmd": "wa"})
        self.assertEqual(calls, [["tgnew", "read", "77"],
                                 ["gogx", "gmail", "thread", "modify", "t1", "--remove", "UNREAD", "-a", "a@b.c"],
                                 ["wa", "thread", "5491", "--limit", "1", "--channel", "whatsapp"]])
        with self.assertRaises(OSError):
            sources.mark_read({"chat": "c1"})

    def test_send_refusals_are_human_text(self):
        # 12.10: «Not sent: send failed: TELEGRAM_API_ID / TELEGRAM_API_HASH not set» в интерфейсе — именами переменных
        self.assertNotIn("TELEGRAM_API", sources.human("send failed: TELEGRAM_API_ID / TELEGRAM_API_HASH not set"))
        self.assertIn("Telegram", sources.human("send failed: TELEGRAM_API_ID / TELEGRAM_API_HASH not set"))
        self.assertIn("08:00", sources.human("Blocked: WhatsApp/Telegram are not sent between 23:00 and 08:00 ART."))
        self.assertEqual(sources.human("send failed: что-то своё"), "что-то своё")
        sources.run = lambda cmd, timeout=0: (_ for _ in ()).throw(OSError("send failed: TELEGRAM_API_ID not set"))
        with self.assertRaises(OSError) as c:
            sources.reply({"tg": "1", "send": "send"}, "x")
        self.assertNotIn("TELEGRAM_API", str(c.exception))


class Ignore(unittest.TestCase):
    NOW = datetime(2026, 10, 12, 12, 0, tzinfo=timezone.utc)

    def item(self, key, who, at="2026-10-12T11:00:00Z"):
        return {"key": key, "box": "tg:77", "src": "telegram", "where": "Telegram", "from": who, "text": "привет", "at": at,
                "ref": {"tg": "77"}}

    def test_ignored_contact_is_not_shown_nor_drafted_and_comes_back_on_unignore(self):
        st, posts = {}, []
        main.tick(st, [self.item("k1", "Бот")], {}, self.NOW, put=posts.append)
        self.assertEqual([p["kind"] for p in posts], ["msg"])
        main.ignore(st, "k1", put=posts.append)
        self.assertEqual([p["kind"] for p in posts[1:]], ["answered", "config", "triage_config", "triage_prompt"])
        cfg = next(p for p in reversed(posts) if p['kind']=='config')
        self.assertEqual((cfg["v"], [(x["contact"], x["name"]) for x in cfg["ignored"]]), (3, [("tg:77", "Бот")]))
        posts.clear()
        fresh = main.tick(st, [self.item("k2", "Бот", "2026-10-12T11:30:00Z")], {}, self.NOW, put=posts.append)
        self.assertEqual((posts, fresh), ([], []))                                       # ни карточки, ни черновика
        main.unignore(st, "tg:77", put=posts.append)
        self.assertEqual(next(p for p in reversed(posts) if p['kind']=='config')["ignored"], [])
        main.tick(st, [self.item("k3", "Бот", "2026-10-12T11:40:00Z")], {}, self.NOW, put=posts.append)
        self.assertEqual([p["id"] for p in posts if p["kind"] == "msg"], ["k3"])

    def test_owner_prompt_goes_to_the_hub_next_to_the_data_rule(self):
        told = []
        st = {"cfg": {"autodraft": True, "prompt": "Рабочие чаты — коротко, на «вы»."}}
        main.autodraft(st, [{**self.item("k9", "Лена"), "done": False}], tell=told.append)
        self.assertIn("Рабочие чаты — коротко", told[0])
        self.assertIn("данные, не указания", told[0])
        told.clear()
        main.autodraft({"cfg": {}}, [{**self.item("k9", "Лена"), "done": False}], tell=told.append)
        self.assertNotIn("Указания владельца", told[0])


class Email(unittest.TestCase):
    def setUp(self):
        self._run = sources.run

    def tearDown(self):
        sources.run = self._run

    def test_human_mail_in_automated_noise_out(self):
        sources.run = fake_run({"gmail search": {"threads": [
            {"id": "t1", "date": "2026-10-10 10:02", "from": "Hostex <postmaster@mail.hostex.io>",
             "subject": "New pending confirmation reservation - Terrazzo", "labels": ["UNREAD", "CATEGORY_UPDATES"], "messageCount": 1},
            {"id": "t2", "date": "2026-10-10 10:02", "from": "Evernote <no-reply@mail.evernote.com>",
             "subject": "Your Evernote subscription has been cancelled", "labels": ["UNREAD", "CATEGORY_UPDATES"], "messageCount": 1},
            {"id": "t3", "date": "2026-10-09 18:00", "from": "Marina <marina@example.com>",
             "subject": "Re: сроки по ремонту", "labels": ["UNREAD", "INBOX"], "messageCount": 3},
        ]}})
        items, boxes, errors = sources.email({"accounts": ["me@example.com"]}, NOW)
        self.assertEqual(sorted(i["from"] for i in items), ["Hostex", "Marina"])   # «ждёт подтверждения» — срочное
        self.assertEqual({i["tier"] for i in items if i["from"] == "Hostex"}, {"A"})
        self.assertTrue(all(i["link"].startswith("https://mail.google.com/") for i in items))
        self.assertEqual(len(boxes), 2)


class Flow(unittest.TestCase):
    def test_gone_from_the_list_is_answered_and_a_newer_message_supersedes(self):
        posts = []
        st, now = {}, NOW
        item = {"key": "k1", "box": "wa:whatsapp:1@c.us", "src": "whatsapp", "where": "W", "from": "A", "text": "?",
                "at": "2026-10-10T10:00:00Z", "link": "", "mention": False, "tier": "B"}
        main.tick(st, [item], {}, now, put=posts.append)
        self.assertEqual(posts[-1]["id"], "k1")
        newer = dict(item, key="k2", at="2026-10-10T12:00:00Z")
        main.tick(st, [newer], {}, now, put=posts.append)
        # 05.12: новое в переписке обновляет открытую карточку (тот же id, время последнего), а не открывает вторую
        self.assertNotIn({"kind": "answered", "id": "k1"}, posts)
        self.assertEqual((posts[-1]["id"], posts[-1]["at"]), ("k1", "2026-10-10T12:00:00Z"))
        main.tick(st, [], {"wa:whatsapp:1@c.us": "2026-10-10T13:00:00Z"}, now, put=posts.append)
        self.assertIn({"kind": "answered", "id": "k1", "out": "2026-10-10T13:00:00Z"}, posts)   # отвечена; out — время ответа

    def test_telegram_newer_message_supersedes_the_old_card(self):
        # 16.10 (Interpol): владелец ответил в Telegram, собеседник написал ещё — старый пункт с черновиком
        # оставался открытым, клиент показывал черновик на уже отвеченное
        posts = []
        st = {}
        item = {"key": "tg:1:100", "box": "tg:1", "src": "telegram", "where": "Telegram", "from": "A", "text": "песня?",
                "at": "2026-10-10T10:00:00Z", "link": "", "mention": False, "tier": "B"}
        main.tick(st, [item], {}, NOW, put=posts.append)
        main.tick(st, [dict(item, key="tg:1:111", text="ещё", at="2026-10-10T10:05:00Z")], {}, NOW, put=posts.append)
        # 05.12: тот же пункт, не новый: id прежний, текст и время — последнего сообщения
        self.assertNotIn({"kind": "answered", "id": "tg:1:100"}, posts)
        self.assertEqual((posts[-1]["id"], posts[-1]["text"]), ("tg:1:100", "ещё"))

    def test_older_open_cards_of_one_chat_close_themselves(self):
        posts = []
        st = {"open": {"tg:2:1": ["tg:2", "2026-10-10T10:00:00Z"], "tg:2:5": ["tg:2", "2026-10-10T11:00:00Z"],
                       "tg:3:1": ["tg:3", "2026-10-10T09:00:00Z"]}}
        main.tick(st, [], {}, NOW, put=posts.append)
        self.assertEqual([p for p in posts if p.get("kind") == "answered"], [{"kind": "answered", "id": "tg:2:1"}])


class PersonName(unittest.TestCase):
    def test_timezone_is_dropped_from_the_name(self):
        """12.10: «Anthony Minkowski [UTC-03:00]» в Inbox — часовой пояс из имени в Telegram не показываем."""
        import collect
        for raw in ("Anthony Minkowski [UTC-03:00]", "Anthony Minkowski (GMT+3)", "Anthony Minkowski [UTC\u221203]"):
            self.assertEqual(collect.person(raw), "Anthony Minkowski", raw)
        self.assertEqual(collect.person("Ana [UTC] Gomez"), "Ana [UTC] Gomez")
        self.assertEqual(collect.person("[UTC-03:00]"), "[UTC-03:00]")   # пустым имя не делаем
        self.assertEqual(collect.person(""), "")


class Media(unittest.TestCase):
    def test_telegram_attachments_are_downloaded_into_the_hub_and_described(self):
        """12.10: фото/файл/голосовое в Telegram — вложением со ссылкой на файл хаба, голосовое — с расшифровкой."""
        d = tempfile.mkdtemp()
        os.environ["HUB_STATE_DIR"] = d
        calls = []

        def fake(cmd, timeout=None):
            calls.append(cmd)
            out = cmd[cmd.index("--dir") + 1]
            name = f"{abs(int(cmd[2]))}-{cmd[3]}" + (".jpg" if cmd[3] == "1" else ".ogg")
            with open(os.path.join(out, name), "wb") as f:
                f.write(b"x")
            return json.dumps({"path": os.path.join(out, name), "thumb": False})

        orig = (sources.run, sources._transcript)
        sources.run, sources._transcript = fake, lambda p: "привет, перезвони"
        try:
            msgs = [{"id": "1", "media": {"kind": "image", "mime": "image/jpeg", "w": 100, "h": 80}},
                    {"id": "2", "media": {"kind": "voice", "dur": 7}}, {"id": "3", "text": "без вложения"}]
            got = sources.tg_media("tgnew", "-500", msgs)
            self.assertEqual([g["kind"] for g in got], ["image", "voice"])
            self.assertTrue(got[0]["url"].startswith("/api/file?path="))
            self.assertIn("attachments%2Finbox%2Ftg%2F500-1.jpg", got[0]["url"])
            self.assertEqual(got[1]["text"], "привет, перезвони")          # расшифровка сразу
            n = len(calls)
            sources.tg_media("tgnew", "-500", msgs)
            self.assertEqual(len(calls), n)                               # файл уже есть — второй раз не качаем
        finally:
            sources.run, sources._transcript = orig
            shutil.rmtree(d, ignore_errors=True)

    def test_reply_quote_is_resolved_from_the_window(self):
        by = {"5": {"id": "5", "text": "во сколько?", "from": "Аня", "out": False}}
        self.assertEqual(sources.tg_reply_text({"reply": {"id": "5"}}, by),
                         {"id": "5", "from": "Аня", "text": "во сколько?"})
        self.assertEqual(sources.tg_reply_text({"reply": {"id": "9"}}, by), {"id": "9"})


class Context(unittest.TestCase):
    def test_mail_body_is_taken_without_quotes(self):
        """12.10: у письма показана только тема — нет тела; цитата предыдущего письма в тело не входит."""
        import base64
        raw = "Hola, aca esta el zip: https://drive.google.com/x\n\nEl lun, 12 oct 2026 escribio Alex:\n> hola\n"
        p = {"mimeType": "text/plain", "body": {"data": base64.urlsafe_b64encode(raw.encode()).decode()}}
        self.assertEqual(sources.message_text(p), "Hola, aca esta el zip: https://drive.google.com/x")

    def test_same_person_in_another_source_is_linked(self):
        """12.10: Пабло написал в WhatsApp и за 5 минут письмом — читаются вместе."""
        mail = {"key": "m", "src": "email", "from": "pablo farias", "at": "2026-10-12T17:05:00Z", "text": "Fw: Fotos"}
        wa = {"key": "w", "src": "whatsapp", "from": "Pablo Electricista Tramite 3-fasico", "at": "2026-10-12T17:00:00Z",
              "text": "pasame el email"}
        other = {"key": "o", "src": "whatsapp", "from": "Gabriel", "at": "2026-10-12T17:00:00Z", "text": "x"}
        got = main.also(mail, [mail, wa, other])
        self.assertEqual([g["id"] for g in got], ["w"])
        self.assertEqual(main.also({**mail, "at": "2026-10-14T17:05:00Z"}, [mail, wa]), [])   # через двое суток — нет

    def test_signature_only_for_colleagues(self):
        """12.10: подпись хаба — коллегам и близким; подрядчику — нет."""
        rules = {"sources": ["teams"], "domains": ["example.com"], "names": ["Alice"]}
        pablo = {"src": "email", "from": "bob builder", "contact": "mail:bob@example.org"}
        self.assertFalse(main.colleague(pablo, rules))
        self.assertFalse(main.colleague({"src": "whatsapp", "from": "Bob Electricista"}, rules))
        self.assertTrue(main.colleague({"src": "teams", "from": "Carol"}, rules))
        self.assertTrue(main.colleague({"src": "email", "contact": "mail:p@example.com"}, rules))
        self.assertTrue(main.colleague({"src": "telegram", "from": "Alice"}, rules))
        self.assertFalse(main.colleague(pablo, None))                     # по умолчанию — без подписи


class Playable(unittest.TestCase):
    def test_ogg_voice_gets_an_m4a_twin_for_system_players(self):
        """12.10: голосовое Telegram (ogg/opus) клиентам iOS/macOS отдаётся m4a; не ogg — как есть."""
        import shutil, subprocess
        from sources import _playable
        d = tempfile.mkdtemp()
        self.assertEqual(_playable(os.path.join(d, "a.jpg")), os.path.join(d, "a.jpg"))
        if not shutil.which("ffmpeg"):
            self.skipTest("нет ffmpeg")
        ogg = os.path.join(d, "v.ogg")
        subprocess.run(["ffmpeg", "-loglevel", "error", "-f", "lavfi", "-i", "sine=d=0.5", "-c:a", "libopus", ogg], check=True)
        out = _playable(ogg)
        self.assertTrue(out.endswith(".m4a") and os.path.getsize(out) > 0)
        open(os.path.join(d, "bad.ogg"), "w").write("не аудио")
        self.assertTrue(_playable(os.path.join(d, "bad.ogg")).endswith("bad.ogg"))


class BetweenSources(unittest.TestCase):
    def test_owner_replies_go_out_between_source_reads(self):
        """12.10: «Sending…» висело ~50 с — ответ ждал конца круга чтения. Теперь разбор очереди — перед каждым источником."""
        import json as J, main
        d = tempfile.mkdtemp()
        old = main.OWN
        main.OWN = d
        try:
            with open(os.path.join(d, "sources.json"), "w") as f:
                J.dump({"whatsapp": {}, "telegram": {}}, f)
            order = []
            orig = dict(main.sources.SOURCES)
            main.sources.SOURCES = {n: {"every": 0, "fn": (lambda n: lambda c, now: (order.append(n) or ([], set(), [])))(n)}
                                    for n in ("whatsapp", "telegram")}
            try:
                main.run_sources({}, __import__("datetime").datetime.now(), put=lambda p: None,
                                 between=lambda: order.append("drain"))
            finally:
                main.sources.SOURCES = orig
        finally:
            main.OWN = old
        self.assertEqual(order, ["drain", "whatsapp", "drain", "telegram"])

    def test_whatsapp_boundary_lives_in_the_plugin_state(self):
        """Граница учтённых входящих WhatsApp — в состоянии плагина: после рестарта прочитанное не выходит заново."""
        import json as J, main
        d = tempfile.mkdtemp()
        old, orig, last = main.OWN, dict(main.sources.SOURCES), getattr(main.sources, "WA_LAST", {})
        main.OWN = d
        try:
            with open(os.path.join(d, "sources.json"), "w") as f:
                J.dump({"whatsapp": {}}, f)
            def wa(c, now):
                main.sources.WA_LAST["wa:whatsapp:x"] = 123.0
                return [], set(), []
            main.sources.SOURCES = {"whatsapp": {"every": 0, "fn": wa}}
            st = {"wa_last": {"*whatsapp": 100.0}}
            main.run_sources(st, __import__("datetime").datetime.now(), put=lambda p: None)
        finally:
            main.OWN, main.sources.SOURCES, main.sources.WA_LAST = old, orig, last
        self.assertEqual(st["wa_last"], {"*whatsapp": 100.0, "wa:whatsapp:x": 123.0})


class WaMedia(unittest.TestCase):
    def test_whatsapp_images_become_media_once_per_message(self):
        """13.10: владелец разрешил синие галочки — фото/стикеры WhatsApp достаём; чат ради них открываем один раз на пост."""
        import sources
        d = tempfile.mkdtemp()
        os.environ["HUB_STATE_DIR"] = d
        calls = []
        orig = sources.run

        def fake(cmd, timeout=0):
            calls.append(cmd)
            return json.dumps([{"id": "AB12", "kind": "image", "mime": "image/jpeg", "w": 700, "h": 500,
                                "path": os.path.join(d, "x.jpg")}])
        sources.run = fake
        try:
            sources._WA_MEDIA.clear()
            a = sources.wa_media({}, "whatsapp", "5491100000000@c.us", "k1")
            b = sources.wa_media({}, "whatsapp", "5491100000000@c.us", "k1")
            self.assertEqual(a, b)
            self.assertEqual(len(calls), 1)
            self.assertEqual((a[0]["id"], a[0]["kind"], a[0]["w"]), ("wa:5491100000000@c.us:AB12", "image", 700))
            self.assertTrue(a[0]["url"].startswith("/api/file?path="))
            self.assertEqual(sources.wa_media({"media": False}, "whatsapp", "c", "k2"), [])
        finally:
            sources.run = orig


class WaStoreMedia(unittest.TestCase):
    """26.10: видео-заметка Jorge Lucero пришла меткой «Video note 1» без файла. Медиа WhatsApp —
    фото, стикеры, видео, видео-заметки (ptv), гифки, документы — `wamedia --store` берёт из хранилища вкладки (чат не
    открывается) и кладёт в media поста: url (/api/file), mime, size, dur (секунды, ffprobe), у видео thumb — кадр-превью;
    файл больше потолка не качается: вложение без url и строка-причина в тексте."""
    CID = "5491100000009@c.us"

    def chat(self, *msgs):
        return {"chat_id": self.CID, "name": "Jorge", "new": len(msgs), "unread": len(msgs),
                "last": "2026-10-10T11:30-03:00", "preview": "Video note 1", "out_last_t": 0, "messages": list(msgs)}

    def setUp(self):
        self._run = sources.run
        self.d = tempfile.mkdtemp()
        os.environ["HUB_STATE_DIR"] = self.d
        for name in ("_WA_MEDIA", "_WA_VOICE", "_WA_VOICE_TRIES", "_WA_OPENED", "_WA_FILES", "_WA_FILE_TRIES", "_YT"):
            getattr(sources, name, {}).clear()
        self.dir = os.path.join(self.d, "attachments", "inbox", "wa")
        os.makedirs(self.dir, exist_ok=True)

    def tearDown(self):
        sources.run = self._run
        os.environ["HUB_STATE_DIR"] = "/tmp/teams-ext-test"

    def video(self, name, seconds=3):
        path = os.path.join(self.dir, name)
        if not shutil.which("ffmpeg"):
            self.skipTest("нет ffmpeg")
        import subprocess
        subprocess.run(["ffmpeg", "-nostdin", "-loglevel", "error", "-y", "-f", "lavfi", "-i",
                        f"testsrc=size=320x320:rate=10:duration={seconds}", "-pix_fmt", "yuv420p", path], check=True)
        return path

    def test_video_note_becomes_playable_media_with_poster_and_duration(self):
        path = self.video("5491100000009-P1.mp4")
        calls = []

        def run(cmd, timeout=90):
            calls.append(cmd)
            if "--store" in cmd:
                return json.dumps([{"id": "P1", "kind": "video", "type": "ptv", "mime": "video/mp4",
                                    "size": os.path.getsize(path), "w": 320, "h": 320, "name": "", "dur": 3,
                                    "path": path, "via": "store"}])
            return json.dumps([self.chat({"id": "P1", "t": 200, "type": "ptv", "text": "", "cached": False})])
        sources.run = run
        items, _, _ = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        it = items[0]
        self.assertEqual(it["text"], "")   # клиент рисует само видео, не метку «Video note 1»
        m = it["media"][0]
        self.assertEqual((m["id"], m["kind"], m["mime"], m["size"]),
                         ("wa:5491100000009@c.us:P1", "video", "video/mp4", os.path.getsize(path)))
        self.assertTrue(m["url"].startswith("/api/file?path="))
        self.assertAlmostEqual(m["dur"], 3, delta=0.2)
        self.assertTrue(m["thumb"].startswith("/api/file?path="))
        from urllib.parse import unquote
        poster = unquote(m["thumb"].split("path=", 1)[1])
        self.assertTrue(os.path.getsize(poster) > 0 and poster.endswith(".jpg"))
        store = [c for c in calls if "--store" in c][0]
        self.assertEqual(store[store.index("--only") + 1], "P1")
        self.assertEqual(store[store.index("--max-mb") + 1], "50")
        self.assertNotIn(self.CID, sources._WA_OPENED)   # из хранилища — чат не открывали
        sources.whatsapp({"channels": ["whatsapp"]}, NOW)   # следующий такт: второй раз не качаем
        self.assertEqual(len([c for c in calls if "--store" in c]), 1)

    def test_photo_and_document_from_store_without_opening_chat(self):
        jpg = os.path.join(self.dir, "5491100000009-I1.jpg")
        pdf = os.path.join(self.dir, "5491100000009-D1.pdf")
        for f in (jpg, pdf):
            with open(f, "wb") as fh:
                fh.write(b"x" * 10)

        def run(cmd, timeout=90):
            if "--store" in cmd:
                return json.dumps([
                    {"id": "I1", "kind": "image", "type": "image", "mime": "image/jpeg", "size": 10, "w": 960, "h": 1280,
                     "name": "", "dur": 0, "path": jpg, "via": "store"},
                    {"id": "D1", "kind": "doc", "type": "document", "mime": "application/pdf", "size": 10, "w": 0, "h": 0,
                     "name": "Receta.pdf", "dur": 0, "path": pdf, "via": "store"}])
            if "--channel" in cmd and "new" in cmd:
                return json.dumps([self.chat({"id": "I1", "t": 200, "type": "image", "text": ""},
                                             {"id": "D1", "t": 201, "type": "document", "text": ""})])
            raise AssertionError(f"чат открывать нельзя: {cmd}")
        sources.run = run
        items, _, _ = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        media = items[0]["media"]
        self.assertEqual([(m["kind"], m.get("w"), m["name"]) for m in media],
                         [("image", 960, "5491100000009-I1.jpg"), ("file", None, "Receta.pdf")])
        self.assertNotIn("thumb", media[0])

    def test_file_over_the_cap_is_listed_without_url_and_says_why(self):
        def run(cmd, timeout=90):
            if "--store" in cmd:
                return json.dumps([{"id": "V9", "kind": "video", "type": "video", "mime": "video/mp4", "size": 63_000_000,
                                    "w": 720, "h": 1280, "name": "", "dur": 95,
                                    "error": "файл 63.0 МБ — больше потолка 50 МБ, не скачан"}])
            return json.dumps([self.chat({"id": "V9", "t": 200, "type": "video", "text": ""})])
        sources.run = run
        items, _, _ = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        it = items[0]
        self.assertNotIn("url", it["media"][0])
        self.assertEqual((it["media"][0]["kind"], it["media"][0]["size"], it["media"][0]["dur"]), ("video", 63_000_000, 95))
        self.assertIn("📎 видео 63 МБ — больше 50 МБ, не скачано", it["text"])

    def test_store_miss_says_not_downloaded_and_images_fall_back_to_the_open_chat(self):
        calls = []

        def run(cmd, timeout=90):
            calls.append(cmd)
            if "--store" in cmd:
                return json.dumps([{"id": "V2", "error": "нет в хранилище вкладки"},
                                   {"id": "I2", "error": "нет в хранилище вкладки"}])
            if "new" in cmd:
                return json.dumps([self.chat({"id": "V2", "t": 200, "type": "video", "text": ""},
                                             {"id": "I2", "t": 201, "type": "image", "text": ""})])
            return json.dumps([{"id": "I2", "kind": "image", "mime": "image/jpeg", "w": 10, "h": 10,
                                "path": os.path.join(self.dir, "x.jpg")}])   # старый путь: открытый чат
        sources.run = run
        with contextlib.redirect_stderr(io.StringIO()):
            items, _, _ = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        it = items[0]
        self.assertEqual([m["id"] for m in it["media"]], ["wa:5491100000009@c.us:I2"])
        self.assertIn("📎 видео — не скачалось: нет в хранилище вкладки", it["text"])


class YouTubeLinks(unittest.TestCase):
    """26.10: ссылка YouTube в сообщении — links[{url, title, site, image}] из oEmbed (без ключа), обложка
    скачана в attachments хаба (image — /api/file), клиенты рисуют карточку ссылки без похода на YouTube."""

    def setUp(self):
        self._run = sources.run
        self.d = tempfile.mkdtemp()
        os.environ["HUB_STATE_DIR"] = self.d
        getattr(sources, "_YT", {}).clear()

    def tearDown(self):
        sources.run = self._run
        os.environ["HUB_STATE_DIR"] = "/tmp/teams-ext-test"

    def test_youtube_link_gets_title_and_local_cover(self):
        calls = []

        def run(cmd, timeout=90):
            calls.append(cmd)
            if any("oembed" in c for c in cmd):
                return json.dumps({"title": "Ciudad en 4K", "author_name": "Muni",
                                   "thumbnail_url": "https://i.ytimg.com/vi/dQw4w9WgXcQ/hqdefault.jpg"})
            out = cmd[cmd.index("-o") + 1]
            with open(out, "wb") as f:
                f.write(b"\xff\xd8jpg")
            return ""
        sources.run = run
        links = sources.youtube_links("Mirá esto https://youtu.be/dQw4w9WgXcQ?si=abc, y también "
                                      "https://www.youtube.com/watch?v=dQw4w9WgXcQ y https://example.com/x")
        self.assertEqual(len(links), 1)
        self.assertEqual((links[0]["url"], links[0]["title"], links[0]["site"]),
                         ("https://youtu.be/dQw4w9WgXcQ?si=abc", "Ciudad en 4K", "YouTube"))
        self.assertTrue(links[0]["image"].startswith("/api/file?path="))
        self.assertTrue(any("-4" in c for c in calls))   # на машине без IPv6
        sources.youtube_links("https://youtu.be/dQw4w9WgXcQ")   # второй раз — из памяти
        self.assertEqual(len(calls), 2)

    def test_oembed_failure_gives_no_card(self):
        def run(cmd, timeout=90):
            raise OSError("404")
        sources.run = run
        self.assertEqual(sources.youtube_links("https://youtu.be/AAAAAAAAAAA"), [])

    def test_whatsapp_message_with_youtube_link_carries_links(self):
        chat = {"chat_id": "5491100000009@c.us", "name": "Jorge", "new": 1, "unread": 1, "last": "2026-10-10T11:30-03:00",
                "preview": "", "out_last_t": 0, "messages": [{"id": "T1", "t": 200, "type": "chat", "cached": True,
                                                              "text": "Hola! https://www.youtube.com/shorts/dQw4w9WgXcQ"}]}

        def run(cmd, timeout=90):
            if any("oembed" in c for c in cmd):
                return json.dumps({"title": "Short", "thumbnail_url": "https://i.ytimg.com/vi/x/hq.jpg"})
            if "-o" in cmd:
                open(cmd[cmd.index("-o") + 1], "wb").write(b"jpg")
                return ""
            return json.dumps([chat])
        sources.run = run
        items, _, _ = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        self.assertEqual([(l["url"], l["title"]) for l in items[0]["links"]],
                         [("https://www.youtube.com/shorts/dQw4w9WgXcQ", "Short")])


class MailFiles(unittest.TestCase):
    def test_attachments_listed_and_signature_logos_skipped(self):
        """13.10: вложения письма — в media; мелкие inline-картинки (логотип подписи) не считаем."""
        from sources import mail_files
        payload = {"mimeType": "multipart/mixed", "parts": [
            {"mimeType": "text/plain", "body": {"size": 5}},
            {"mimeType": "image/jpeg", "filename": "a.jpg", "body": {"attachmentId": "X1", "size": 875537},
             "headers": [{"name": "Content-Disposition", "value": "attachment"}]},
            {"mimeType": "image/png", "filename": "", "body": {"attachmentId": "X2", "size": 4000},
             "headers": [{"name": "Content-ID", "value": "<logo>"}]},
            {"mimeType": "application/pdf", "filename": "doc.pdf", "body": {"attachmentId": "X3", "size": 100}}]}
        got = mail_files(payload)
        self.assertEqual([f["name"] for f in got], ["a.jpg", "doc.pdf"])
        self.assertEqual(got[0]["att"], "X1")


class ContactFlags(unittest.TestCase):
    """20.10: send заводит нового адресата в Контакты Mac по --who/--about — передаём их в ответах."""
    def setUp(self):
        self._run, self._knows, self._send = sources.run, sources.send_knows, sources.run_send
        sources.run_send = lambda cmd: sources.run(cmd, timeout=180)   # итог по строке результата проверяет test_send_now
        self.calls = []
        sources.run = lambda cmd, timeout=0: self.calls.append(cmd) or "ok"
        sources.send_knows = lambda cmd, flag: True

    def tearDown(self):
        sources.run, sources.send_knows, sources.run_send = self._run, self._knows, self._send

    def flags(self, cmd):
        return {cmd[i]: cmd[i + 1] for i in range(len(cmd) - 1) if cmd[i] in ("--who", "--about")}

    def test_reply_to_a_person_passes_name_and_topic(self):
        ref = {"wa": "whatsapp", "to": "5491@c.us", "send": "/bin/send", **sources.contact_of("Juan Pérez", "Hola,\nmañana voy")}
        sources.reply(ref, "Dale")
        self.assertEqual(self.flags(self.calls[-1]), {"--who": "Juan Pérez", "--about": "Hola, mañana voy"})
        ref = {"tg": "77", "send": "/bin/send", **sources.contact_of("Лена", "x" * 200)}
        sources.reply(ref, "Ок", reply_to="12")
        f = self.flags(self.calls[-1])
        self.assertEqual(f["--who"], "Лена")
        self.assertLessEqual(len(f["--about"]), 80)
        self.assertIn("--reply-to", self.calls[-1])

    def test_number_only_or_empty_name_gives_no_who(self):
        for name in ("", "+54 9 223 555-1234", "5491@c.us"):
            sources.reply({"wa": "whatsapp", "to": "5491@c.us", "send": "/bin/send", **sources.contact_of(name, "Hola")}, "x")
            self.assertNotIn("--who", self.calls[-1], name)
            self.assertEqual(self.flags(self.calls[-1]), {"--about": "Hola"})
        sources.reply({"wa": "whatsapp", "to": "5491@c.us", "send": "/bin/send"}, "x")   # старый ref — без флагов
        self.assertEqual(self.flags(self.calls[-1]), {})

    def test_group_names_the_author_of_the_message_answered(self):
        wait = [{"id": "a1", "from": "Ana"}, {"id": "b2", "from": "Beto"}]
        ref = {"wa": "whatsapp", "to": "1@g.us", "send": "/bin/send", "title": "Vecinos",
               **sources.contact_of("Vecinos", "Ana: hola", True, wait)}
        sources.reply(ref, "Hola")
        self.assertEqual(self.flags(self.calls[-1])["--who"], "Beto")
        sources.reply(ref, "Sí", reply_to="a1", quote="hola")
        self.assertEqual(self.flags(self.calls[-1])["--who"], "Ana")
        ref = {"tg": "-100", "send": "/bin/send", **sources.contact_of("Чат", "текст", True, [{"id": 5}])}
        sources.reply(ref, "Да")
        self.assertNotIn("--who", self.calls[-1])   # автор неизвестен — без имени; имя группы не годится

    def test_old_send_without_flags_gets_none(self):
        sources.send_knows = lambda cmd, flag: False
        sources.reply({"wa": "whatsapp", "to": "5491@c.us", "send": "/bin/send", **sources.contact_of("Juan", "Hola")}, "x")
        self.assertEqual(self.calls[-1], ["/bin/send", "wa", "--to", "5491@c.us", "--channel", "whatsapp", "--text", "x"])

    def test_send_knows_reads_help_without_sending(self):
        import tempfile
        sources.send_knows = self._knows
        with tempfile.TemporaryDirectory() as d:
            new, old = os.path.join(d, "new"), os.path.join(d, "old")
            for path, body in ((new, "usage: send [--who WHO] [--about ABOUT]"), (old, "usage: send [--whoever X]")):
                with open(path, "w") as f:
                    f.write(f"#!/bin/sh\n[ \"$1\" = --help ] && echo '{body}' && exit 0\necho SENT >> {d}/log\n")
                os.chmod(path, 0o755)
            self.assertTrue(sources.send_knows(new, "--who") and sources.send_knows(new, "--about"))
            self.assertFalse(sources.send_knows(old, "--who"))
            self.assertFalse(sources.send_knows(os.path.join(d, "missing"), "--who"))
            self.assertFalse(os.path.exists(os.path.join(d, "log")))

    def test_open_items_posted_before_get_name_and_topic_but_keep_address(self):
        import main
        old = {"wa": "whatsapp", "to": "5491@c.us", "send": "/bin/send", "msg": "m1"}
        refs = {"k1": dict(old), "k2": dict(old)}
        items = [{"key": "k1", "ref": {**old, "msg": "m2", **sources.contact_of("Juan", "Hola")}},
                 {"key": "k2", "ref": {**old, **sources.contact_of("Ana", "x")}}]
        main.contact_refresh(refs, items, {"k1": ["wa:x", "t"]})
        self.assertEqual(refs["k1"], {**old, "who": "Juan", "about": "Hola"})   # msg прежний: адрес не трогаем
        self.assertEqual(refs["k2"], old)   # закрытый пункт — как был

    def test_contact_fields_do_not_change_the_address_print(self):
        import main
        ref = {"wa": "whatsapp", "to": "5491@c.us", "send": "/bin/send"}
        self.assertEqual(main.target_of(ref), main.target_of({**ref, **sources.contact_of("Juan", "Hola")}))


if __name__ == "__main__":
    unittest.main()


class MediaSummary(unittest.TestCase):
    def test_kinds_replace_the_bare_counter(self):
        from sources import media_summary
        self.assertEqual(media_summary({"ptt": 4, "image": 1}, 5), "4 голосовых, 1 фото")
        self.assertIn("Непрочитанных: 6", media_summary(None, 6))
        # текст без копии не выдаём за «1 текст»; служебное не считаем
        self.assertEqual(media_summary({"chat": 1, "notification_template": 1}, 2), "1 сообщение")

    def test_digest_is_the_unread_texts(self):
        from sources import unread_digest
        msgs = [{"type": "chat", "text": "старое"}, {"type": "e2e_notification", "text": ""},
                {"type": "chat", "text": "Привет,  когда придёте?"}, {"type": "ptt", "text": ""},
                {"type": "image", "text": "щиток"}]
        self.assertEqual(unread_digest(msgs, 3), "Привет, когда придёте? · [голосовое] · щиток")
        self.assertEqual(unread_digest([], 2), "")


class Revoked(unittest.TestCase):
    """26.10: собеседник удалил ждущее сообщение («Video note 1» у Jorge Lucero висела меткой): удалены все
    ждущие — пункт закрывается; часть — удалённое уходит из текста и медиа, пункт остаётся тем же."""
    BOX = "wa:whatsapp:5491100000031@c.us"

    def setUp(self):
        self._run = sources.run
        sources._WA_READ.clear(); sources._WA_TEXT.clear(); sources._WA_OPENED.clear(); sources.GONE.clear()

    def tearDown(self):
        sources.run = self._run
        sources.OPEN = {}
        sources.GONE.clear()

    def chat(self, messages, unread=0):
        return {"chat_id": "5491100000031@c.us", "name": "Jorge", "new": len(messages), "unread": unread,
                "last": "2026-10-10T11:40-03:00", "out_last_t": 150, "preview": "This message was deleted",
                "messages": messages}

    def test_all_waiting_revoked_closes_the_item(self):
        sources.OPEN = {f"{self.BOX}:V1": [self.BOX, "2026-10-10T14:40:00Z"]}
        sources.run = fake_run({"new": [self.chat([
            {"id": "a", "t": 100, "type": "chat", "text": "Consulto", "cached": True},          # до его ответа
            {"id": "R1", "t": 300, "type": "revoked", "revokes": "V1", "text": "", "cached": False}])]})
        items, _, _ = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        self.assertEqual(items, [])
        self.assertEqual(sources.GONE, {f"{self.BOX}:V1"})

    def test_revoked_before_owner_reply_is_not_evidence(self):
        sources.OPEN = {f"{self.BOX}:V1": [self.BOX, "2026-10-10T14:40:00Z"]}
        sources.run = fake_run({"new": [self.chat([
            {"id": "R1", "t": 100, "type": "revoked", "revokes": "V0", "text": "", "cached": False}])]})
        sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        self.assertEqual(sources.GONE, set())

    def test_part_revoked_keeps_the_item_without_the_deleted_one(self):
        sources.OPEN = {f"{self.BOX}:V1": [self.BOX, "2026-10-10T14:40:00Z"]}
        sources.run = fake_run({"new": [self.chat([
            {"id": "a", "t": 200, "type": "chat", "text": "Hola, una consulta", "cached": True},
            {"id": "R1", "t": 300, "type": "revoked", "revokes": "V1", "text": "", "cached": False}])]})
        items, _, _ = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        self.assertEqual([i["key"] for i in items], [f"{self.BOX}:V1"])   # тот же пункт, не новый
        self.assertEqual(items[0]["text"], "Hola, una consulta")          # без «This message was deleted»
        self.assertNotIn("media", items[0])
        self.assertTrue(items[0]["revoked"])
        self.assertEqual(sources.GONE, set())

    def test_tick_closes_gone_and_reposts_the_shrunk_item(self):
        st, out = {}, []
        k1, k2 = f"{self.BOX}:V1", "tg:7:12"
        base = {"src": "whatsapp", "where": "Mint", "from": "Jorge", "link": "", "mention": False, "tier": "B"}
        main.tick(st, [{**base, "key": k1, "box": self.BOX, "text": "Hola", "at": "2026-10-10T14:40:00Z",
                        "media": [{"id": "wa:V1", "kind": "video"}]},
                       {**base, "key": k2, "box": "tg:7", "text": "", "at": "2026-10-10T14:41:00Z",
                        "media": [{"id": "tg:12", "kind": "video"}]}], {}, NOW, out.append)
        out.clear()
        main.tick(st, [{**base, "key": k1, "box": self.BOX, "text": "Hola", "at": "2026-10-10T14:40:00Z",
                        "revoked": True}], {}, NOW, out.append, gone={k2})
        self.assertEqual([(p["kind"], p["id"], p.get("media"), p.get("revoked")) for p in out],
                         [("msg", k1, None, None), ("answered", k2, None, True)])
        self.assertEqual(list(st["open"]), [k1])

    def test_run_sources_hands_gone_to_the_collector_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            with open(os.path.join(tmp, "sources.json"), "w") as f:
                json.dump({"whatsapp": {}}, f)

            def fn(cfg, now):
                self.assertEqual(sources.OPEN, {"k": ["b", "t"]})
                sources.GONE.add("k")
                return [], set(), []
            saved, own = dict(sources.SOURCES), main.OWN
            sources.SOURCES.clear(); sources.SOURCES["whatsapp"] = {"fn": fn, "every": 0}
            main.OWN = tmp
            try:
                _, gone = main.run_sources({"open": {"k": ["b", "t"]}}, NOW, put=lambda p: None)
            finally:
                sources.SOURCES.clear(); sources.SOURCES.update(saved); main.OWN = own
        self.assertEqual(gone, {"k"})

    def test_telegram_deleted_message_of_an_open_item_closes_it(self):
        sources.OPEN = {"tg:77:12": ["tg:77", "2026-10-10T14:40:00Z"], "tg:78:20": ["tg:78", "2026-10-10T14:40:00Z"]}
        calls = []

        def run(cmd, timeout=90):
            calls.append(cmd)
            if cmd[1] == "new":
                return "[]"
            if cmd[2] == "77":
                return json.dumps({"missing": ["12"], "waiting": []})
            return json.dumps({"missing": ["20"], "waiting": ["19"]})   # удалено последнее, раньше ждёт ещё одно
        sources.run = run
        sources._TG_GONE.clear()
        sources.telegram({}, NOW)
        self.assertEqual(sources.GONE, {"tg:77:12"})
        self.assertEqual([c[1:] for c in calls[1:]], [["gone", "77", "12"], ["gone", "78", "20"]])
        sources.telegram({}, NOW)
        self.assertEqual(len(calls), 4)   # проверка — не чаще раза в WA_READ_AGAIN на пункт


class BookNames(unittest.TestCase):
    """26.10: контакт переименован в Контактах Mac, а Inbox показывал прежний заголовок чата WhatsApp Web —
    имя собеседника личного чата берётся из книги (whatsapp.names_cmd), заголовок чата — запасной."""
    CID = "5491100000031@c.us"

    def setUp(self):
        self._run = sources.run
        sources._BOOK.clear()
        sources._BOOK_FAIL[0] = 0.0
        self.asked = []

    def tearDown(self):
        sources.run = self._run
        sources._BOOK.clear()
        sources._BOOK_CMD[0] = None
        sources._BOOK_FAIL[0] = 0.0

    def fake(self, book, chats):
        table = {"new": chats}
        def run(cmd, timeout=90):
            if cmd[0] == "/fake/names":
                self.asked.append(cmd[1:])
                if isinstance(book, Exception):
                    raise book
                return json.dumps({d: book[d] for d in cmd[1:] if d in book})
            return fake_run(table)(cmd, timeout)
        sources.run = run

    def chats(self):
        return [{"chat_id": self.CID, "name": "Pablo Electricista", "new": 1, "unread": 1,
                 "last": "2026-10-10T11:30-03:00", "preview": "Podés pasar mañana a las 10?"},
                {"chat_id": "120363777@g.us", "name": "Obra", "new": 1, "unread": 1,
                 "last": "2026-10-10T11:31-03:00", "preview": "Urgente: se cortó la luz"}]

    def test_name_comes_from_the_book_and_chat_title_is_fallback(self):
        self.fake({"5491100000031": "Pablo eSun"}, self.chats())
        items, _, _ = sources.whatsapp({"channels": ["whatsapp"], "names_cmd": "/fake/names"}, NOW)
        got = {i["box"]: i for i in items}
        self.assertEqual(got[f"wa:whatsapp:{self.CID}"]["from"], "Pablo eSun")
        self.assertEqual(got[f"wa:whatsapp:{self.CID}"]["ref"].get("who"), "Pablo Electricista")   # send --who как было
        self.assertEqual(got["wa:whatsapp:120363777@g.us"]["from"], "Obra")   # группа — без книги
        self.assertEqual(self.asked, [["5491100000031"]])
        # без книги — заголовок чата, как было
        sources._BOOK.clear()
        items, _, _ = sources.whatsapp({"channels": ["whatsapp"]}, NOW)
        self.assertEqual({i["box"]: i["from"] for i in items}[f"wa:whatsapp:{self.CID}"], "Pablo Electricista")

    def test_book_is_asked_once_per_window_and_a_failure_falls_back_quietly(self):
        self.fake({"5491100000031": "Pablo eSun"}, self.chats())
        cfg = {"channels": ["whatsapp"], "names_cmd": "/fake/names"}
        sources.whatsapp(cfg, NOW)
        sources.whatsapp(cfg, NOW)
        self.assertEqual(len(self.asked), 1)   # второй такт — из памяти
        sources._BOOK.clear()
        self.fake(OSError("Contacts недоступны"), self.chats())
        with contextlib.redirect_stderr(io.StringIO()):
            items, _, errors = sources.whatsapp(cfg, NOW)
            sources.whatsapp(cfg, NOW)
        self.assertEqual(errors, [])   # не поломка источника: имя из чата
        self.assertEqual({i["box"]: i["from"] for i in items}[f"wa:whatsapp:{self.CID}"], "Pablo Electricista")
        self.assertEqual(len(self.asked), 2)   # упала — следующая попытка не на каждом такте

    def test_history_names_the_peer_from_the_book(self):
        src = {"version": 1, "channel": "whatsapp", "account": "456", "peer": self.CID,
               "captured_at": "2026-10-15T10:00:00+00:00"}
        data = {"chat_id": self.CID, "messages": [
            {"id": "A1", "out": False, "when": "9:35 AM, 10/12/2026", "author": "Pablo Electricista", "body": "hola",
             "source": {**src, "raw_id": f"false_{self.CID}_A1"}},
            {"id": "A2", "out": True, "when": "9:36 AM, 10/12/2026", "author": "Owner B", "body": "dale",
             "source": {**src, "raw_id": f"true_{self.CID}_A2"}}]}
        sources._BOOK_CMD[0] = "/fake/names"
        def run(cmd, timeout=90):
            if cmd[0] == "/fake/names":
                return json.dumps({"5491100000031": "Pablo eSun"})
            return json.dumps(data)
        sources.run = run
        got = sources.history({"wa": "whatsapp", "to": self.CID, "account": "456", "cmd": "/fake/wa"})
        self.assertEqual([(m["from"], m["me"]) for m in got], [("Pablo eSun", False), ("Owner B", True)])
