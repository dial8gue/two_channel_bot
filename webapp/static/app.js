"use strict";

const tg = window.Telegram && window.Telegram.WebApp;
const view = document.getElementById("view");
const summaryEl = document.getElementById("summary");
const toastEl = document.getElementById("toast");

const PERSONA_KEY = "persona";
const PERSONA_MAX = 2000;
const PERIODS = [1, 3, 6, 12, 24];

let state = null;
let currentTab = "settings";

// ------------------------------------------------------------------ i18n

// Russian source string -> translation, from GET /api/i18n (empty for Russian)
let i18n = {};
const UI_LANGUAGE_KEY = "ui_language";

/** Translate a Russian source string and fill {name} placeholders. */
function t(text, params) {
  let result = Object.prototype.hasOwnProperty.call(i18n, text) ? i18n[text] : text;
  if (params) {
    result = result.replace(/\{(\w+)\}/g, (match, name) => (name in params ? String(params[name]) : match));
  }
  return result;
}

/** Mark a source string for translation without translating it yet. */
function N_(text) {
  return text;
}

/** Translate static markup: elements with data-i18n="<source string>". */
function translateStatic() {
  for (const el of document.querySelectorAll("[data-i18n]")) {
    el.textContent = t(el.dataset.i18n);
  }
}

async function loadI18n() {
  const data = await api("i18n");
  i18n = data.messages || {};
  document.documentElement.lang = data.lang || "ru";
  translateStatic();
}

/** After the interface language changed: reload texts and redraw everything. */
async function applyLanguage() {
  await loadI18n();
  await loadState();
  await showTab(currentTab);
}

// ------------------------------------------------------------------ helpers

/** Build a DOM element. Text is always set via textContent (no HTML injection). */
function h(tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (key === "class") el.className = value;
    else if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key in el && key !== "list") el[key] = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined || child === false) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
}

let toastTimer = null;
function toast(text) {
  toastEl.textContent = text;
  toastEl.hidden = false;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => { toastEl.hidden = true; }, 2500);
}

function haptic(kind) {
  try { tg && tg.HapticFeedback.notificationOccurred(kind); } catch (e) { /* not supported */ }
}

function showError(error) {
  if (error instanceof LanguageChanged) return;
  haptic("error");
  const text = error && error.message ? error.message : String(error);
  if (tg && tg.showAlert) tg.showAlert(text); else alert(text);
}

function confirmAction(text) {
  return new Promise((resolve) => {
    if (tg && tg.showConfirm) tg.showConfirm(text, resolve);
    else resolve(window.confirm(text));
  });
}

async function api(path, body) {
  const options = { headers: { Authorization: "tma " + (tg ? tg.initData : "") } };
  if (body !== undefined) {
    options.method = "POST";
    options.headers["Content-Type"] = "application/json";
    options.body = JSON.stringify(body);
  }
  const response = await fetch("api/" + path, options);
  let data = null;
  try { data = await response.json(); } catch (e) { /* empty body */ }
  if (!response.ok) {
    throw new Error((data && data.error) || t("Ошибка {status}", { status: response.status }));
  }
  return data;
}

/** Disable a button while an async action runs. */
async function busy(button, action) {
  if (button) button.disabled = true;
  try { return await action(); } finally { if (button) button.disabled = false; }
}

function sameValue(a, b) {
  return JSON.stringify(a) === JSON.stringify(b);
}

// ------------------------------------------------------------------ summary

function renderSummary() {
  if (!state) return;
  const s = state.summary;
  const flag = (v) => (v ? "✅" : "❌");
  summaryEl.textContent = t(
    "{model} · сбор {collection} · vision {vision} · web {web} · guest {guest} · {total} сообщ.",
    {
      model: s.model, collection: flag(s.collection_enabled), vision: flag(s.vision_enabled),
      web: flag(s.web_search_enabled), guest: flag(s.guest_mode_enabled), total: s.total_messages,
    },
  );
}

async function loadState() {
  state = await api("state");
  renderSummary();
}

function replaceSetting(info) {
  for (const section of state.sections) {
    const index = section.settings.findIndex((s) => s.key === info.key);
    if (index >= 0) section.settings[index] = info;
  }
  const summaryKeys = {
    openai_model: "model", collection_enabled: "collection_enabled", vision_enabled: "vision_enabled",
    web_search_enabled: "web_search_enabled", guest_mode_enabled: "guest_mode_enabled",
  };
  if (summaryKeys[info.key]) {
    state.summary[summaryKeys[info.key]] = info.key === "openai_model" ? info.display : info.value;
    renderSummary();
  }
  if (info.key === "analysis_period_hours") state.summary.analysis_period_hours = info.value;
}

// ------------------------------------------------------------------ settings

/** API path of a setting: global, or of one group when chatId is set. */
function settingPath(key, chatId) {
  const base = chatId === undefined || chatId === null ? "settings/" : `groups/${chatId}/settings/`;
  return base + encodeURIComponent(key);
}

async function saveSetting(key, value, chatId) {
  const info = await api(settingPath(key, chatId), { value });
  if (info.scope === "global") replaceSetting(info);
  haptic("success");
  if (key === UI_LANGUAGE_KEY) {
    await applyLanguage();
    toast(t("Сохранено"));
    // The whole page is redrawn: the caller must not re-render the old row
    throw new LanguageChanged();
  }
  toast(t("Сохранено"));
  return info;
}

/** Thrown after a language change so callers skip their own re-render. */
class LanguageChanged extends Error {}

async function resetSetting(key, chatId) {
  const info = await api(settingPath(key, chatId) + "/reset", {});
  if (info.scope === "global") replaceSetting(info);
  haptic("success");
  const message = info.scope === "group"
    ? t("Группа снова использует глобальное значение")
    : t("Возвращено значение из .env");
  if (key === UI_LANGUAGE_KEY) {
    await applyLanguage();
    toast(message);
    throw new LanguageChanged();
  }
  toast(message);
  return info;
}

/** One setting row. chatId set = the setting of that group (falls back to the global value). */
function settingRow(info, chatId) {
  const isGroup = info.scope === "group";
  const row = h("div", { class: "row" });
  const rerender = (newInfo) => row.replaceWith(settingRow(newInfo, chatId));
  const run = (button, action) => busy(button, action).then(rerender).catch(showError);

  const title = h("div", {},
    h("span", { class: "label" }, info.label),
    info.overridden ? h("span", { class: "badge" }, isGroup ? t("своё") : t("изменено")) : null,
  );

  if (info.kind === "text") {
    row.append(h("div", { class: "row-head" }, title), personaEditor(info, chatId, rerender));
    return row;
  }

  if (info.kind === "bool") {
    const input = h("input", { type: "checkbox", checked: Boolean(info.value) });
    input.addEventListener("change", () => {
      run(null, () => saveSetting(info.key, input.checked, chatId)).then(() => { if (!isGroup) loadState(); });
    });
    row.append(h("div", { class: "row-head" }, title, h("label", { class: "switch" }, input, h("span"))));
  } else {
    row.append(h("div", { class: "row-head" }, title), h("div", { class: "value" }, info.display));
  }
  if (info.help) row.append(h("div", { class: "help" }, info.help));

  if (info.kind !== "bool" && info.options.length) {
    row.append(h("div", { class: "chips" }, info.options.map((option) => h("button", {
      class: "chip" + (option.current ? " current" : ""),
      disabled: option.current,
      onclick: (event) => run(event.currentTarget, () => saveSetting(info.key, option.value, chatId)),
    }, option.text))));
  }

  if (info.text_input && info.kind !== "text") {
    const isNumber = info.kind === "int" || info.kind === "float";
    const input = h("input", {
      type: info.kind === "secret" ? "password" : isNumber ? "number" : "text",
      inputMode: info.kind === "float" ? "decimal" : isNumber ? "numeric" : undefined,
      step: info.kind === "float" ? "0.1" : isNumber ? "1" : undefined,
      placeholder: info.kind === "secret" ? t("Новый ключ") : t("Своё значение"),
      autocomplete: "off",
      value: info.kind === "secret" || info.value === null ? ""
        : Array.isArray(info.value) ? info.value.join(", ") : String(info.value),
    });
    const save = h("button", { class: "btn" }, "OK");
    save.addEventListener("click", () => {
      if (!input.value.trim() && info.kind !== "url" && info.kind !== "list") {
        showError(new Error(t("Введи значение")));
        return;
      }
      run(save, () => saveSetting(info.key, input.value, chatId));
    });
    input.addEventListener("keydown", (event) => { if (event.key === "Enter") save.click(); });
    row.append(h("div", { class: "input-row" }, input, save));
  }

  if (info.overridden) {
    row.append(h("button", {
      class: "link",
      onclick: (event) => run(event.currentTarget, () => resetSetting(info.key, chatId)),
    }, isGroup
      ? t("↩️ Как в глобальных ({value})", { value: info.default_display })
      : t("↩️ Сбросить к .env ({value})", { value: info.default_display })));
  } else if (isGroup) {
    row.append(h("div", { class: "help" }, t("Как в глобальных настройках.")));
  }
  return row;
}

function renderSettings() {
  view.replaceChildren(...state.sections
    .filter((section) => section.id !== PERSONA_KEY)
    .map((section) => h("section", { class: "card" },
      h("h2", {}, section.title),
      section.description ? h("div", { class: "desc" }, section.description) : null,
      section.settings.map(settingRow),
    )));
}

// ------------------------------------------------------------------ persona

function personaInfo() {
  for (const section of state.sections) {
    const info = section.settings.find((s) => s.key === PERSONA_KEY);
    if (info) return info;
  }
  return null;
}

/** Textarea with counter, save and reset buttons. onUpdate gets the new setting info. */
function personaEditor(info, chatId, onUpdate) {
  const isGroup = info.scope === "group";
  const textarea = h("textarea", { value: info.value || "" });
  const counter = h("div", { class: "counter" });
  const updateCounter = () => {
    const length = textarea.value.trim().length;
    counter.textContent = `${length} / ${PERSONA_MAX}`;
    counter.classList.toggle("over", length > PERSONA_MAX);
  };
  textarea.addEventListener("input", updateCounter);
  updateCounter();

  const save = h("button", { class: "btn wide" }, isGroup ? t("Сохранить персону группы") : t("Сохранить персону"));
  save.addEventListener("click", () => busy(save, () => saveSetting(info.key, textarea.value, chatId))
    .then(onUpdate).catch(showError));
  const reset = info.overridden ? h("button", {
    class: "btn secondary wide",
    onclick: async (event) => {
      const question = isGroup ? t("Вернуть группе глобальную персону?") : t("Вернуть стандартную персону?");
      if (!(await confirmAction(question))) return;
      busy(event.currentTarget, () => resetSetting(info.key, chatId)).then(onUpdate).catch(showError);
    },
  }, isGroup ? t("↩️ Как в глобальных") : t("↩️ Стандартная персона")) : null;

  return h("div", {},
    isGroup && !info.overridden ? h("div", { class: "help" }, t("Сейчас как в глобальных настройках.")) : null,
    textarea, counter, save, reset,
  );
}

function renderPersona() {
  const info = personaInfo();
  view.replaceChildren(h("section", { class: "card" },
    h("h2", {}, t("🎭 Персона") + " ",
      info.overridden ? h("span", { class: "badge" }, t("своя")) : h("span", { class: "muted" }, t("(стандартная)"))),
    h("div", { class: "desc" }, info.help),
    personaEditor(info, null, () => renderPersona()),
  ));
}

// ------------------------------------------------------------------ groups

async function renderGroups() {
  const groups = await api("groups");
  if (!groups.length) {
    view.replaceChildren(h("section", { class: "card" }, h("p", { class: "muted" }, t("Нет зарегистрированных групп."))));
    return;
  }
  view.replaceChildren(h("section", { class: "card" },
    h("h2", {}, t("👥 Группы")),
    h("div", { class: "desc" }, t("Выключенный бот не собирает сообщения и не отвечает в группе.")),
    groups.map((group) => {
      const input = h("input", { type: "checkbox", checked: group.enabled });
      input.addEventListener("change", () => {
        input.disabled = true;
        api(`groups/${group.chat_id}/toggle`, {})
          .then((result) => { input.checked = result.enabled; haptic("success"); })
          .catch((error) => { input.checked = !input.checked; showError(error); })
          .finally(() => { input.disabled = false; });
      });
      const settings = h("button", {
        class: "link",
        onclick: () => openGroupSettings(group.chat_id).catch(showError),
      }, t("🎛 Настройки группы") + (group.overridden ? t(" · своих: {count}", { count: group.overridden }) : ""));
      const leave = h("button", { class: "link danger-link" }, t("🚪 Покинуть группу"));
      leave.addEventListener("click", async () => {
        const question = t("Выйти из «{title}»? Бот напишет прощание и удалит сообщения группы из базы.",
          { title: group.title });
        if (!(await confirmAction(question))) return;
        busy(leave, () => api(`groups/${group.chat_id}/leave`, { confirm: true }))
          .then(() => { haptic("success"); toast(t("Бот покинул группу")); return renderGroups(); })
          .catch(showError);
      });
      return h("div", { class: "row" },
        h("div", { class: "row-head" },
          h("div", {}, h("div", { class: "label" }, group.title), h("div", { class: "value" }, t("{count} сообщ. · {chat_id}", { count: group.messages, chat_id: group.chat_id }))),
          h("label", { class: "switch" }, input, h("span")),
        ),
        settings,
        leave,
      );
    }),
  ));
}

function backToGroups() {
  setBackButton(null);
  renderGroups().catch(showError);
}

/** Settings of one group: values on top of the global ones. */
async function openGroupSettings(chatId) {
  const data = await api(`groups/${chatId}/settings`);
  setBackButton(backToGroups);

  const resetAll = data.overridden ? h("button", {
    class: "btn danger wide",
    onclick: async (event) => {
      const question = t("Сбросить все настройки «{title}»? Группа снова будет работать по глобальным.",
        { title: data.title });
      if (!(await confirmAction(question))) return;
      busy(event.currentTarget, () => api(`groups/${chatId}/settings_reset`, { confirm: true }))
        .then(() => { haptic("success"); toast(t("Настройки группы сброшены")); return openGroupSettings(chatId); })
        .catch(showError);
    },
  }, t("♻️ Сбросить все настройки группы")) : null;

  view.replaceChildren(
    h("button", { class: "link back-link", onclick: backToGroups }, t("← Все группы")),
    h("section", { class: "card" },
      h("h2", {}, "🎛 " + data.title),
      h("div", { class: "desc" },
        t("Действуют только в этой группе. Что не задано здесь, берётся из глобальных настроек.") + " " +
        (data.overridden ? t("Своих значений: {count}.", { count: data.overridden }) : t("Своих значений пока нет."))),
      resetAll,
    ),
    ...data.sections.map((section) => h("section", { class: "card" },
      h("h2", {}, section.title),
      section.description ? h("div", { class: "desc" }, section.description) : null,
      section.settings.map((info) => settingRow(info, chatId)),
    )),
  );
}

// ------------------------------------------------------------------ analysis

async function renderAnalyze() {
  const groups = await api("groups");
  const chats = [{ id: "all", title: t("Все чаты"), messages: groups.reduce((sum, g) => sum + g.messages, 0) }]
    .concat(groups.filter((g) => g.messages > 0).map((g) => ({ id: g.chat_id, title: g.title, messages: g.messages })));
  let chat = chats.length > 1 ? chats[1].id : "all";
  let hours = PERIODS.includes(state.summary.analysis_period_hours) ? state.summary.analysis_period_hours : 24;

  const chatChips = h("div", { class: "chips" });
  const hourChips = h("div", { class: "chips" });
  const drawChips = () => {
    chatChips.replaceChildren(...chats.map((c) => h("button", {
      class: "chip" + (c.id === chat ? " current" : ""),
      onclick: () => { chat = c.id; drawChips(); },
    }, `${c.title} · ${c.messages}`)));
    hourChips.replaceChildren(...PERIODS.map((p) => h("button", {
      class: "chip" + (p === hours ? " current" : ""),
      onclick: () => { hours = p; drawChips(); },
    }, t("{hours} ч", { hours: p }))));
  };
  drawChips();

  const start = h("button", { class: "btn wide" }, t("📊 Запустить анализ"));
  start.addEventListener("click", () => busy(start, () => api("analyze", { chat, hours }))
    .then(() => { haptic("success"); toast(t("Анализ запущен, результат придёт в чат с ботом")); })
    .catch(showError));

  view.replaceChildren(h("section", { class: "card" },
    h("h2", {}, t("📊 Анализ")),
    h("div", { class: "desc" }, t("Чат")), chatChips,
    h("div", { class: "desc", style: "margin-top:10px" }, t("Период")), hourChips,
    start,
  ));
}

// ------------------------------------------------------------------ people

// Labels are source strings (marked with N_), translated when drawn
const GENDERS = [["f", N_("♀ Женский")], ["m", N_("♂ Мужской")], [null, N_("Не задан")]];
const GENDER_ICON = { f: "♀", m: "♂" };
const PEOPLE_LIMIT = 60;
let peopleQuery = "";

function personMatches(person, needle) {
  if (!needle) return true;
  const items = [person.name.replace(/^@/, ""), String(person.user_id), ...person.aliases];
  return items.some((item) => item.toLowerCase().includes(needle));
}

function personMeta(person) {
  const parts = [];
  if (person.gender) parts.push(GENDER_ICON[person.gender]);
  parts.push(t("{count} сообщ.", { count: person.message_count }));
  if (person.aliases.length) parts.push(person.aliases.join(", "));
  return parts.join(" · ");
}

let backHandler = null;

/** Show the Telegram back button with one handler (null hides it). */
function setBackButton(handler) {
  if (!tg || !tg.BackButton) return;
  if (backHandler) tg.BackButton.offClick(backHandler);
  backHandler = handler;
  if (handler) {
    tg.BackButton.onClick(handler);
    tg.BackButton.show();
  } else {
    tg.BackButton.hide();
  }
}

function hideBackButton() {
  setBackButton(null);
}

function backToPeople() {
  hideBackButton();
  renderPeople();
}

async function renderPeople() {
  hideBackButton();
  const { people } = await api("people");
  const search = h("input", {
    type: "search", value: peopleQuery, autocomplete: "off",
    placeholder: t("@username, имя, алиас или id"),
  });
  const list = h("div");
  const drawList = () => {
    peopleQuery = search.value;
    const needle = search.value.trim().replace(/^@/, "").toLowerCase();
    const found = people.filter((p) => personMatches(p, needle));
    const rows = found.slice(0, PEOPLE_LIMIT).map((person) => h("div", {
      class: "row person-row",
      onclick: () => openPerson(person),
    },
      h("div", { class: "label" }, person.name),
      h("div", { class: "value" }, personMeta(person)),
    ));
    if (found.length > PEOPLE_LIMIT) {
      rows.push(h("div", { class: "row muted" }, t("И ещё {count} — уточни поиск.", { count: found.length - PEOPLE_LIMIT })));
    }
    if (!found.length) {
      const ref = search.value.trim();
      const canResolve = /^@\w+$/.test(ref) || /^-?\d+$/.test(ref);
      rows.push(h("div", { class: "row muted" }, t("Никого не нашлось.")));
      if (canResolve) {
        rows.push(h("button", { class: "btn wide", onclick: () => resolveAndOpen(ref) }, t("Открыть {ref}", { ref })));
      }
    }
    list.replaceChildren(...rows);
  };
  search.addEventListener("input", drawList);
  search.addEventListener("keydown", (event) => {
    if (event.key !== "Enter") return;
    const ref = search.value.trim();
    if (/^@\w+$/.test(ref) || /^-?\d+$/.test(ref)) resolveAndOpen(ref);
  });
  drawList();

  view.replaceChildren(
    h("section", { class: "card" },
      h("h2", {}, t("🏷 Люди ({count})", { count: people.length })),
      h("div", { class: "desc" }, t("Алиасы помогают боту понять, о ком речь, пол — правильно склонять. " +
        "Найди человека по имени, @username, алиасу или id и нажми на него.")),
      h("div", { class: "input-row" }, search),
      list,
    ),
  );
  if (!("ontouchstart" in window)) search.focus();
}

async function resolveAndOpen(ref) {
  try {
    openPerson(await api("people/resolve?ref=" + encodeURIComponent(ref)));
  } catch (error) {
    showError(error);
  }
}

function openPerson(person) {
  // openPerson re-renders after every change: setBackButton never stacks handlers
  setBackButton(backToPeople);
  const base = `people/${person.user_id}/`;
  const update = (promise, message) => promise
    .then((updated) => { haptic("success"); if (message) toast(message); openPerson(updated); })
    .catch(showError);

  const genders = h("div", { class: "chips" }, GENDERS.map(([value, label]) => h("button", {
    class: "chip" + (person.gender === value ? " current" : ""),
    disabled: person.gender === value,
    onclick: (event) => busy(event.currentTarget, () => update(api(base + "gender", { gender: value }), t("Пол сохранён"))),
  }, t(label))));

  const aliases = person.aliases.length
    ? h("div", { class: "chips" }, person.aliases.map((alias) => h("button", {
      class: "chip removable",
      title: t("Удалить"),
      onclick: (event) => busy(event.currentTarget,
        () => update(api(base + "aliases/remove", { alias }), t("Удалён «{alias}»", { alias }))),
    }, alias, h("span", { class: "x" }, "✕"))))
    : h("div", { class: "muted" }, t("Алиасов нет."));

  const input = h("input", { type: "text", placeholder: t("Алиса, Элис, Лиса"), autocomplete: "off" });
  const add = h("button", { class: "btn" }, t("Добавить"));
  add.addEventListener("click", () => {
    if (!input.value.trim()) { showError(new Error(t("Введи алиасы через запятую"))); return; }
    busy(add, () => update(api(base + "aliases", { aliases: input.value }), t("Алиасы сохранены")));
  });
  input.addEventListener("keydown", (event) => { if (event.key === "Enter") add.click(); });

  const clear = person.aliases.length ? h("button", {
    class: "link danger-link",
    onclick: async () => {
      if (!(await confirmAction(t("Удалить все алиасы {name}?", { name: person.name })))) return;
      update(api(base + "aliases/clear", {}), t("Алиасы удалены"));
    },
  }, t("🧹 Удалить все алиасы")) : null;

  const meta = [`ID ${person.user_id}`, t("{count} сообщ.", { count: person.message_count })];
  if (person.last_seen) meta.push(t("последнее {date}", { date: person.last_seen }));

  view.replaceChildren(
    h("button", { class: "link back-link", onclick: backToPeople }, t("← Все люди")),
    h("section", { class: "card" },
      h("h2", {}, "👤 " + person.name),
      h("div", { class: "desc" }, meta.join(" · ")),
      h("div", { class: "row" }, h("div", { class: "label" }, t("Пол")), genders),
      h("div", { class: "row" },
        h("div", { class: "label" }, t("Алиасы")),
        h("div", { class: "help" }, t("Имена и прозвища, которыми человека называют в чате. Нажми на алиас, чтобы удалить.")),
        aliases,
        h("div", { class: "input-row" }, input, add),
        clear,
      ),
    ),
  );
}

// ------------------------------------------------------------------ stats

async function renderStats() {
  const stats = await api("stats");
  const line = (label, value) => h("div", { class: "row row-head" }, h("span", {}, label), h("span", { class: "value" }, value));
  view.replaceChildren(
    h("section", { class: "card" },
      h("h2", {}, t("📈 База")),
      line(t("Сообщений"), stats.total_messages),
      stats.oldest_message ? line(t("Самое старое"), stats.oldest_message) : null,
      stats.newest_message ? line(t("Самое новое"), stats.newest_message) : null,
      line(t("Записей в кеше анализа"), stats.cache_entries),
    ),
    stats.chats.length ? h("section", { class: "card" },
      h("h2", {}, t("По чатам")),
      stats.chats.map((c) => line(c.title, c.messages)),
    ) : null,
    maintenanceCard(),
  );
}

function maintenanceCard() {
  const stickers = h("button", { class: "btn secondary wide" }, t("🧹 Очистить кеш стикеров и GIF"));
  stickers.addEventListener("click", () => busy(stickers, () => api("maintenance/clear_sticker_cache", {}))
    .then((data) => { haptic("success"); toast(t("Кеш очищен, записей: {count}", { count: data.cleared })); })
    .catch(showError));

  const clearDb = h("button", { class: "btn danger wide" }, t("🗑 Очистить базу"));
  clearDb.addEventListener("click", async () => {
    const question = t("Удалить все сохранённые сообщения и кеш анализа? " +
      "Настройки, группы, алиасы и полы останутся. Действие необратимо.");
    if (!(await confirmAction(question))) return;
    busy(clearDb, () => api("maintenance/clear_db", { confirm: true }))
      .then(() => { haptic("success"); toast(t("База очищена")); return Promise.all([renderStats(), loadState()]); })
      .catch(showError);
  });

  return h("section", { class: "card" },
    h("h2", {}, t("🛠 Обслуживание")),
    h("div", { class: "desc" }, t("Кеш стикеров хранит описания стикеров и GIF, чтобы не распознавать их повторно.")),
    stickers, clearDb,
  );
}

// ------------------------------------------------------------------ tabs

const RENDERERS = {
  settings: renderSettings,
  persona: renderPersona,
  groups: renderGroups,
  analyze: renderAnalyze,
  people: renderPeople,
  stats: renderStats,
};

async function showTab(tab) {
  currentTab = tab;
  hideBackButton();
  for (const button of document.querySelectorAll("#tabs button")) {
    button.classList.toggle("active", button.dataset.tab === tab);
  }
  try {
    await RENDERERS[tab]();
  } catch (error) {
    view.replaceChildren(h("section", { class: "card" }, h("p", {}, "❌ " + error.message)));
  }
}

document.getElementById("tabs").addEventListener("click", (event) => {
  const button = event.target.closest("button[data-tab]");
  if (button) showTab(button.dataset.tab);
});

async function init() {
  if (!tg || !tg.initData) {
    summaryEl.textContent = "";
    view.replaceChildren(h("section", { class: "card" }, h("p", {}, t("Открой админку из Telegram: кнопка «Mini App» в панели /admin."))));
    return;
  }
  tg.ready();
  tg.expand();
  try {
    try {
      await loadI18n();
    } catch (error) {
      // Texts stay Russian; the next request shows the real error
      console.warn("i18n", error);
    }
    await loadState();
    // t.me/<bot>?startapp=g<chat_id> from the group panel opens that group's settings
    const start = (tg.initDataUnsafe && tg.initDataUnsafe.start_param) || "";
    const groupLink = /^g(-?\d+)$/.exec(start);
    if (groupLink) {
      await showTab("groups");
      await openGroupSettings(Number(groupLink[1])).catch(showError);
    } else {
      await showTab("settings");
    }
  } catch (error) {
    summaryEl.textContent = "";
    view.replaceChildren(h("section", { class: "card" }, h("p", {}, "❌ " + error.message)));
  }
}

init();
