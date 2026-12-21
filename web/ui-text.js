// Подписи плагина на языке страницы: T(ru, en[, es]). Свой модуль, а не /static/js/ui-text.js ядра — в ядре flagman его нет
// (там i18n.js и hub.lang), и импорт давал 404: плагин не грузился. Порядок: язык страницы (hub.lang — Plugin API 1.25),
// затем <html lang>, и только потом owner.lang из снимка — это язык сообщений владельца, ядро считает его по переписке,
// и на русской странице он бывает "en". "en" — английский, иначе русский.
let hub = null;

// register(h) плагина отдаёт сюда объект hub; до этого — язык страницы
export function bindHub(h) { hub = h; }

const lang = () => {
  const page = hub?.lang || globalThis.document?.documentElement?.lang;
  if (page) return page;
  try { return hub?.snapshot?.()?.owner?.lang; } catch { return null; /* снимка ещё нет */ }
};

// es — только там, где подпись уже переведена (как у натива); без неё испанский по-прежнему видит русскую
export const T = (ru, en, es) => { const l = lang(); return l === "en" ? en : l === "es" && es ? es : ru; };
