"use strict";

const tg = window.Telegram && window.Telegram.WebApp;
const view = document.getElementById("view");
const summaryEl = document.getElementById("summary");
const toastEl = document.getElementById("toast");

const PERSONA_KEY = "persona";
const PERSONA_MAX = 2000;
const PERIODS = [1, 3, 6, 12, 24];
const PEOPLE_ACTIONS = [
  ["add", "Добавить алиасы", "@username Катя, Кети"],
  ["remove", "Удалить алиасы", "@username Кети"],
  ["clear", "Удалить все алиасы", "@username"],
  ["gender", "Задать пол", "@username f | m | clear"],
];

let state = null;
let currentTab = "settings";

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
    throw new Error((data && data.error) || ("Ошибка " + response.status));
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
  summaryEl.textContent =
    `${s.model} · сбор ${flag(s.collection_enabled)} · vision ${flag(s.vision_enabled)} · ` +
    `web ${flag(s.web_search_enabled)} · guest ${flag(s.guest_mode_enabled)} · ${s.total_messages} сообщ.`;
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

async function saveSetting(key, value) {
  const info = await api("settings/" + encodeURIComponent(key), { value });
  replaceSetting(info);
  haptic("success");
  toast("Сохранено");
  return info;
}

async function resetSetting(key) {
  const info = await api("settings/" + encodeURIComponent(key) + "/reset", {});
  replaceSetting(info);
  haptic("success");
  toast("Возвращено значение из .env");
  return info;
}

function settingRow(info) {
  const row = h("div", { class: "row" });
  const rerender = (newInfo) => row.replaceWith(settingRow(newInfo));
  const run = (button, action) => busy(button, action).then(rerender).catch(showError);

  const title = h("div", {},
    h("span", { class: "label" }, info.label),
    info.overridden ? h("span", { class: "badge" }, "изменено") : null,
  );

  if (info.kind === "bool") {
    const input = h("input", { type: "checkbox", checked: Boolean(info.value) });
    input.addEventListener("change", () => {
      run(null, () => saveSetting(info.key, input.checked)).then(() => loadState());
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
      onclick: (event) => run(event.currentTarget, () => saveSetting(info.key, option.value)),
    }, option.text))));
  }

  if (info.text_input && info.kind !== "text") {
    const isNumber = info.kind === "int" || info.kind === "float";
    const input = h("input", {
      type: info.kind === "secret" ? "password" : isNumber ? "number" : "text",
      inputMode: info.kind === "float" ? "decimal" : isNumber ? "numeric" : undefined,
      step: info.kind === "float" ? "0.1" : isNumber ? "1" : undefined,
      placeholder: info.kind === "secret" ? "Новый ключ" : "Своё значение",
      autocomplete: "off",
      value: info.kind === "secret" || info.value === null ? ""
        : Array.isArray(info.value) ? info.value.join(", ") : String(info.value),
    });
    const save = h("button", { class: "btn" }, "OK");
    save.addEventListener("click", () => {
      if (!input.value.trim() && info.kind !== "url" && info.kind !== "list") {
        showError(new Error("Введи значение"));
        return;
      }
      run(save, () => saveSetting(info.key, input.value));
    });
    input.addEventListener("keydown", (event) => { if (event.key === "Enter") save.click(); });
    row.append(h("div", { class: "input-row" }, input, save));
  }

  if (info.overridden) {
    row.append(h("button", {
      class: "link",
      onclick: (event) => run(event.currentTarget, () => resetSetting(info.key)),
    }, `↩️ Сбросить к .env (${info.default_display})`));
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

function renderPersona() {
  const info = personaInfo();
  const textarea = h("textarea", { value: info.value || "" });
  const counter = h("div", { class: "counter" });
  const updateCounter = () => {
    const length = textarea.value.trim().length;
    counter.textContent = `${length} / ${PERSONA_MAX}`;
    counter.classList.toggle("over", length > PERSONA_MAX);
  };
  textarea.addEventListener("input", updateCounter);
  updateCounter();

  const save = h("button", { class: "btn wide" }, "Сохранить персону");
  save.addEventListener("click", () => busy(save, () => saveSetting(PERSONA_KEY, textarea.value))
    .then(renderPersona).catch(showError));
  const reset = info.overridden ? h("button", {
    class: "btn secondary wide",
    onclick: async (event) => {
      if (!(await confirmAction("Вернуть стандартную персону?"))) return;
      busy(event.currentTarget, () => resetSetting(PERSONA_KEY)).then(renderPersona).catch(showError);
    },
  }, "↩️ Стандартная персона") : null;

  view.replaceChildren(h("section", { class: "card" },
    h("h2", {}, "🎭 Персона ", info.overridden ? h("span", { class: "badge" }, "своя") : h("span", { class: "muted" }, "(стандартная)")),
    h("div", { class: "desc" }, info.help),
    textarea, counter, save, reset,
  ));
}

// ------------------------------------------------------------------ groups

async function renderGroups() {
  const groups = await api("groups");
  if (!groups.length) {
    view.replaceChildren(h("section", { class: "card" }, h("p", { class: "muted" }, "Нет зарегистрированных групп.")));
    return;
  }
  view.replaceChildren(h("section", { class: "card" },
    h("h2", {}, "👥 Группы"),
    h("div", { class: "desc" }, "Выключенный бот не собирает сообщения и не отвечает в группе."),
    groups.map((group) => {
      const input = h("input", { type: "checkbox", checked: group.enabled });
      input.addEventListener("change", () => {
        input.disabled = true;
        api(`groups/${group.chat_id}/toggle`, {})
          .then((result) => { input.checked = result.enabled; haptic("success"); })
          .catch((error) => { input.checked = !input.checked; showError(error); })
          .finally(() => { input.disabled = false; });
      });
      const leave = h("button", { class: "link danger-link" }, "🚪 Покинуть группу");
      leave.addEventListener("click", async () => {
        const question = `Выйти из «${group.title}»? Бот напишет прощание и удалит сообщения группы из базы.`;
        if (!(await confirmAction(question))) return;
        busy(leave, () => api(`groups/${group.chat_id}/leave`, { confirm: true }))
          .then(() => { haptic("success"); toast("Бот покинул группу"); return renderGroups(); })
          .catch(showError);
      });
      return h("div", { class: "row" },
        h("div", { class: "row-head" },
          h("div", {}, h("div", { class: "label" }, group.title), h("div", { class: "value" }, `${group.messages} сообщ. · ${group.chat_id}`)),
          h("label", { class: "switch" }, input, h("span")),
        ),
        leave,
      );
    }),
  ));
}

// ------------------------------------------------------------------ analysis

async function renderAnalyze() {
  const groups = await api("groups");
  const chats = [{ id: "all", title: "Все чаты", messages: groups.reduce((sum, g) => sum + g.messages, 0) }]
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
    }, `${p} ч`)));
  };
  drawChips();

  const start = h("button", { class: "btn wide" }, "📊 Запустить анализ");
  start.addEventListener("click", () => busy(start, () => api("analyze", { chat, hours }))
    .then(() => { haptic("success"); toast("Анализ запущен, результат придёт в чат с ботом"); })
    .catch(showError));

  view.replaceChildren(h("section", { class: "card" },
    h("h2", {}, "📊 Анализ"),
    h("div", { class: "desc" }, "Чат"), chatChips,
    h("div", { class: "desc", style: "margin-top:10px" }, "Период"), hourChips,
    start,
  ));
}

// ------------------------------------------------------------------ people

async function renderPeople() {
  const people = await api("people");
  const select = h("select", {}, PEOPLE_ACTIONS.map(([value, label]) => h("option", { value }, label)));
  const input = h("input", { type: "text", autocomplete: "off" });
  const result = h("div", { class: "result" });
  const updatePlaceholder = () => {
    input.placeholder = PEOPLE_ACTIONS.find(([value]) => value === select.value)[2];
  };
  select.addEventListener("change", updatePlaceholder);
  updatePlaceholder();
  const submit = h("button", { class: "btn" }, "OK");
  submit.addEventListener("click", () => busy(submit, () => api("people", { action: select.value, args: input.value }))
    .then((data) => {
      haptic("success");
      input.value = "";
      return renderPeople().then(() => { view.querySelector(".result").textContent = data.result; });
    })
    .catch(showError));

  view.replaceChildren(
    h("section", { class: "card" },
      h("h2", {}, "🏷 Изменить"),
      h("div", { class: "input-row" }, select),
      h("div", { class: "input-row" }, input, submit),
      result,
    ),
    h("section", { class: "card" }, h("h2", {}, "Алиасы"), h("pre", { class: "list" }, people.aliases)),
    h("section", { class: "card" }, h("h2", {}, "Пол"), h("pre", { class: "list" }, people.genders)),
  );
}

// ------------------------------------------------------------------ stats

async function renderStats() {
  const stats = await api("stats");
  const line = (label, value) => h("div", { class: "row row-head" }, h("span", {}, label), h("span", { class: "value" }, value));
  view.replaceChildren(
    h("section", { class: "card" },
      h("h2", {}, "📈 База"),
      line("Сообщений", stats.total_messages),
      stats.oldest_message ? line("Самое старое", stats.oldest_message) : null,
      stats.newest_message ? line("Самое новое", stats.newest_message) : null,
      line("Записей в кеше анализа", stats.cache_entries),
    ),
    stats.chats.length ? h("section", { class: "card" },
      h("h2", {}, "По чатам"),
      stats.chats.map((c) => line(c.title, c.messages)),
    ) : null,
    maintenanceCard(),
  );
}

function maintenanceCard() {
  const stickers = h("button", { class: "btn secondary wide" }, "🧹 Очистить кеш стикеров и GIF");
  stickers.addEventListener("click", () => busy(stickers, () => api("maintenance/clear_sticker_cache", {}))
    .then((data) => { haptic("success"); toast(`Кеш очищен, записей: ${data.cleared}`); })
    .catch(showError));

  const clearDb = h("button", { class: "btn danger wide" }, "🗑 Очистить базу");
  clearDb.addEventListener("click", async () => {
    const question = "Удалить все сохранённые сообщения и кеш анализа? " +
      "Настройки, группы, алиасы и полы останутся. Действие необратимо.";
    if (!(await confirmAction(question))) return;
    busy(clearDb, () => api("maintenance/clear_db", { confirm: true }))
      .then(() => { haptic("success"); toast("База очищена"); return Promise.all([renderStats(), loadState()]); })
      .catch(showError);
  });

  return h("section", { class: "card" },
    h("h2", {}, "🛠 Обслуживание"),
    h("div", { class: "desc" }, "Кеш стикеров хранит описания стикеров и GIF, чтобы не распознавать их повторно."),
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
  if (button && button.dataset.tab !== currentTab) showTab(button.dataset.tab);
});

async function init() {
  if (!tg || !tg.initData) {
    summaryEl.textContent = "";
    view.replaceChildren(h("section", { class: "card" }, h("p", {}, "Открой админку из Telegram: кнопка «Mini App» в панели /admin.")));
    return;
  }
  tg.ready();
  tg.expand();
  try {
    await loadState();
    await showTab("settings");
  } catch (error) {
    summaryEl.textContent = "";
    view.replaceChildren(h("section", { class: "card" }, h("p", {}, "❌ " + error.message)));
  }
}

init();
