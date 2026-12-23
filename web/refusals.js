// Why a reply or an instruction did not go, in the page's language. The collector and the editor name the reason in English
// (one text for every client); here it becomes what the owner reads: what happened and what to press. Unknown text is shown as is.
import { T } from "./ui-text.js";

const REASONS = {
  newer_messages: "появились новые сообщения, они показаны в переписке. Прочитай и отправь ещё раз",
  source_unreadable: "не удалось прочитать чат. Попробуй ещё раз чуть позже",
  source_changed: "сообщение или чат изменились. Проверь и отправь ещё раз",
  unknown: "не удалось проверить чат. Посмотри переписку и отправь ещё раз",
  previous_failed: "не ушёл предыдущий ответ. Сначала отправь его, потом этот",
};
const TEXTS = [
  [/^A newer message arrived/, REASONS.newer_messages],
  [/^New messages arrived/, REASONS.newer_messages],
  [/^Could not read the chat/, REASONS.source_unreadable],
  [/^The chat, its message or the account changed/, REASONS.source_changed],
  [/^Source check failed|^Source guard retained/, REASONS.unknown],
  [/^The previous reply was not sent/, REASONS.previous_failed],
  [/^Inbox changed/, "переписка изменилась, пока ответ уходил. Отправь ещё раз"],
  [/^This message was already sent|^This reply is already on its way/, "этот ответ уже отправляется или отправлен"],
  [/^The (draft or )?conversation changed|^The editor changed|^The editor confirmation|^Reopen this editor|^The current conversation is unavailable/, "переписка обновилась. Текст сохранён — проверь и отправь ещё раз"],
  [/^The failed reply or conversation changed/, "сообщение, на которое ты отвечал, изменилось. Нажми «Править ответ» — текст сохранён"],
  [/^The original (reply|attachments)/, "прежний текст или файлы не сохранились. Напиши ответ заново"],
  [/^This conversation is no longer available/, "в эту переписку больше нельзя ответить"],
  [/^Attachments are currently unavailable/, "файлы сейчас не отправить. Нажми «Править ответ» — текст сохранён"],
  [/^Wait for the current request|^Confirm this editor|^Your reply is still being sent/, "предыдущее действие ещё не закончилось. Повтори через несколько секунд"],
  [/^The Inbox service did not answer|^Could not reach the Inbox service/, "Inbox не ответил, текст сохранён. Повтори через минуту"],
  [/^The Inbox service needs an update/, "Inbox нужно обновить, пока поручение не принять. Текст сохранён"],
  [/^This browser could not save the draft/, "браузер не сохранил черновик. Не закрывай страницу"],
  [/^Could not save (this reply|the send action)/, "браузер не сохранил ответ. Не закрывай страницу и отправь ещё раз"],
  [/^Shorten the instruction or reply/, "текст слишком длинный. Сократи и отправь ещё раз"],
  [/^The reply was not sent|^Reply retained/, "ответ не ушёл, текст сохранён. Отправь ещё раз"],
  [/^The instruction was refused|^A nonempty instruction/, "поручение не принято, текст сохранён. Отправь ещё раз"],
];
const capital = s => s.charAt(0).toUpperCase() + s.slice(1);

// The reason after «не отправлено: …»; sentence() — the same as a line of its own.
export function refusal(error, reason) {
  const text = String(error || "");
  const ru = (Object.hasOwn(REASONS, reason || "") && REASONS[reason]) || TEXTS.find(([re]) => re.test(text))?.[1];
  return ru ? T(ru, text) : text;
}
export const sentence = (error, reason) => capital(refusal(error, reason));
