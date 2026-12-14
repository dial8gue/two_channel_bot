"use strict";

const tg = window.Telegram && window.Telegram.WebApp;
const view = document.getElementById("view");
const toastEl = document.getElementById("toast");

const PERSONA_KEY = "persona";
const PERSONA_MAX = 3600;
const PERIODS = [1, 3, 6, 12, 24];
const UI_LANGUAGE_KEY = "ui_language";
// Chat ids of the threads and Guest Mode profiles in the group settings API
const THREADS_SCOPE = 0;
const GUEST_SCOPE = -1;

let state = null;

// ------------------------------------------------------------------ i18n

// Russian source string -> translation, from GET /api/i18n (empty for Russian)
let i18n = {};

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

/** After the interface language changed: reload texts and data (the caller redraws). */
async function applyLanguage() {
  await loadI18n();
  await loadState();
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

function selectionHaptic() {
  try { tg && tg.HapticFeedback.selectionChanged(); } catch (e) { /* not supported */ }
}

function showError(error) {
  haptic("error");
  const text = error && error.message ? error.message : String(error);
  if (tg && tg.showAlert) tg.showAlert(text); else alert(text);
}

function versionAtLeast(version) {
  return Boolean(tg && tg.isVersionAtLeast && tg.isVersionAtLeast(version));
}

/** Native popup with a confirm button (red unless type is "default") and Cancel. */
function confirmAction(message, okText, type = "destructive") {
  return new Promise((resolve) => {
    if (versionAtLeast("6.2") && tg.showPopup) {
      tg.showPopup({
        message,
        buttons: [{ id: "ok", type, text: okText }, { type: "cancel" }],
      }, (id) => resolve(id === "ok"));
    } else if (tg && tg.showConfirm) {
      tg.showConfirm(message, resolve);
    } else {
      resolve(window.confirm(message));
    }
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
    const error = new Error((data && data.error) || t("Ошибка {status}", { status: response.status }));
    error.status = response.status;
    error.data = data;
    throw error;
  }
  return data;
}

/** Disable a button while an async action runs. */
async function busy(button, action) {
  if (button) button.disabled = true;
  try { return await action(); } finally { if (button) button.disabled = false; }
}

// Leading emoji of a title: "🧠 Модели" -> icon "🧠", title "Модели"
const ICON_RE = /^(\p{Extended_Pictographic}(?:\uFE0F|\u200D\p{Extended_Pictographic})*)\s*/u;

function iconTitle(text) {
  const match = ICON_RE.exec(text || "");
  return match ? { icon: match[1], title: text.slice(match[0].length) } : { icon: null, title: text };
}

function plain(text) {
  return iconTitle(text).title;
}

// ------------------------------------------------------------------ theme

/** Telegram-like colors of the header and bottom bar, platform look. */
function setupTheme() {
  document.body.classList.toggle("android", /^android/.test(tg.platform || ""));
  const page = tg.themeParams && tg.themeParams.secondary_bg_color;
  try {
    if (versionAtLeast("6.1")) {
      tg.setHeaderColor("secondary_bg_color");
      if (page) tg.setBackgroundColor(page);
    }
    if (versionAtLeast("7.10") && tg.setBottomBarColor && page) tg.setBottomBarColor(page);
  } catch (e) { /* older clients */ }
}

// ------------------------------------------------------------------ list UI

/** Page title with an optional hint line under it. */
function head(title, sub, badge) {
  return h("div", { class: "head" },
    h("h1", {}, title, badge ? h("span", { class: "badge" }, badge) : null),
    sub ? h("div", { class: "sub" }, sub) : null,
  );
}

/** Grouped list: header above, cells in a rounded block, footer text below. */
function section(opts, ...cells) {
  return h("section", { class: "section" },
    opts.header ? h("div", { class: "section-header" }, opts.header) : null,
    h("div", { class: "section-body" }, ...cells),
    opts.footer ? h("div", { class: "section-footer" }, opts.footer) : null,
  );
}

function cellBody(opts) {
  return h("span", { class: "cell-body" },
    h("span", { class: "cell-title" + (opts.wrap ? " wrap" : "") },
      opts.title, opts.badge ? h("span", { class: "badge" }, opts.badge) : null),
    opts.subtitle ? h("span", { class: "cell-subtitle" + (opts.wrap ? " wrap" : "") }, opts.subtitle) : null,
  );
}

/**
 * One list row. opts: icon, title, subtitle, badge, value (right, grey),
 * chevron, check (true/false for pickers), tone ("accent" | "destructive"),
 * after (extra node at the end), onClick(button).
 */
function cell(opts) {
  const classes = ["cell"];
  if (opts.icon) classes.push("has-icon");
  if (opts.onClick) classes.push("tap");
  if (opts.tone) classes.push(opts.tone);
  const hasValue = opts.value !== undefined && opts.value !== null && opts.value !== "";
  const el = h(opts.onClick ? "button" : "div", { class: classes.join(" "), type: opts.onClick ? "button" : undefined },
    opts.icon ? h("span", { class: "cell-icon" }, opts.icon) : null,
    cellBody(opts),
    hasValue ? h("span", { class: "cell-value" }, String(opts.value)) : null,
    opts.check !== undefined ? h("span", { class: "check" + (opts.check ? "" : " off") }) : null,
    opts.after || null,
    opts.chevron ? h("span", { class: "chevron" }) : null,
  );
  if (opts.onClick) el.addEventListener("click", (event) => opts.onClick(event.currentTarget));
  return el;
}

/** Cell that opens another screen; the title may start with an emoji icon. */
function navCell(text, screen, extra) {
  return cell({ ...iconTitle(text), chevron: true, onClick: () => go(screen), ...extra });
}

function switchControl(checked, onToggle) {
  const input = h("input", { type: "checkbox", checked: Boolean(checked) });
  input.addEventListener("change", () => onToggle(input));
  return h("span", { class: "switch" }, input, h("span"));
}

/** Row with a switch: tapping anywhere toggles it. */
function toggleCell(opts) {
  return h("label", { class: "cell tap" + (opts.icon ? " has-icon" : "") },
    opts.icon ? h("span", { class: "cell-icon" }, opts.icon) : null,
    cellBody(opts),
    switchControl(opts.checked, opts.onToggle),
  );
}

/** Row with a switch on the right and details on the left (like Telegram notification settings). */
function splitCell(opts) {
  const main = h("button", { type: "button", class: "cell-main tap" }, cellBody(opts), h("span", { class: "chevron" }));
  main.addEventListener("click", opts.onOpen);
  return h("div", { class: "cell split" }, main,
    h("label", { class: "switch-zone" }, switchControl(opts.checked, opts.onToggle)));
}

/** Picker section: one checked row, redraws itself on tap. */
function radioSection(header, items, current, onPick) {
  const body = h("div", { class: "section-body" });
  const draw = () => body.replaceChildren(...items.map((item) => cell({
    title: item.title,
    value: item.value,
    check: item.id === current,
    onClick: () => {
      if (item.id === current) return;
      current = item.id;
      selectionHaptic();
      draw();
      onPick(item.id);
    },
  })));
  draw();
  return h("section", { class: "section" }, h("div", { class: "section-header" }, header), body);
}

// ------------------------------------------------------------------ navigation

// Screens are render functions returning nodes or {nodes, onShow}; the stack
// mirrors the Telegram BackButton.
const stack = [];
let drawId = 0;

function go(render) {
  if (stack.length) stack[stack.length - 1].scroll = window.scrollY;
  stack.push({ render, scroll: 0 });
  return draw(0);
}

function back() {
  if (stack.length < 2) return Promise.resolve();
  stack.pop();
  return draw(stack[stack.length - 1].scroll);
}

/** Redraw the current screen after a change, keeping the scroll position. */
function refresh() {
  return draw(window.scrollY);
}

/** Replace the whole stack (deep links) and draw its top. */
function resetStack(...renders) {
  stack.length = 0;
  for (const render of renders) stack.push({ render, scroll: 0 });
  return draw(0);
}

async function draw(scroll) {
  const id = ++drawId;
  mainButton.clear();
  if (tg && tg.BackButton) {
    if (stack.length > 1) tg.BackButton.show(); else tg.BackButton.hide();
  }
  let result;
  try {
    result = await stack[stack.length - 1].render();
  } catch (error) {
    result = [h("div", { class: "empty" }, "❌ " + (error && error.message ? error.message : String(error)))];
  }
  // A newer navigation started while this screen was loading
  if (id !== drawId) return;
  const nodes = Array.isArray(result) ? result : result.nodes;
  view.replaceChildren(...nodes.filter(Boolean));
  window.scrollTo(0, scroll);
  if (!Array.isArray(result) && result.onShow) result.onShow();
}

/** Telegram MainButton bound to the current screen. */
const mainButton = {
  handler: null,
  running: false,

  set(text, action, visible = true) {
    if (!tg || !tg.MainButton) return;
    this.clear();
    this.handler = () => {
      if (this.running) return;
      this.running = true;
      tg.MainButton.showProgress(false);
      Promise.resolve().then(action).catch(showError).finally(() => {
        this.running = false;
        tg.MainButton.hideProgress();
      });
    };
    tg.MainButton.setText(text);
    tg.MainButton.onClick(this.handler);
    this.toggle(visible);
  },

  toggle(visible) {
    if (!tg || !tg.MainButton || !this.handler) return;
    if (visible) tg.MainButton.show(); else tg.MainButton.hide();
  },

  press() {
    if (this.handler) this.handler();
  },

  setText(text) {
    if (tg && tg.MainButton && this.handler) tg.MainButton.setText(text);
  },

  clear() {
    if (!tg || !tg.MainButton) return;
    if (this.handler) tg.MainButton.offClick(this.handler);
    this.handler = null;
    this.running = false;
    tg.MainButton.hideProgress();
    tg.MainButton.hide();
  },
};

// ------------------------------------------------------------------ state

async function loadState() {
  state = await api("state");
}

function replaceSetting(info) {
  for (const sec of state.sections) {
    const index = sec.settings.findIndex((s) => s.key === info.key);
    if (index >= 0) sec.settings[index] = info;
  }
  if (info.key === "analysis_period_hours") state.summary.analysis_period_hours = info.value;
}

function groupSettings(chatId) {
  return api(`groups/${chatId}/settings`);
}

/** Sections of the global settings or of one group (chatId set). */
async function settingSections(chatId) {
  if (chatId === undefined || chatId === null) return { title: null, sections: state.sections };
  const data = await groupSettings(chatId);
  return { title: data.title, sections: data.sections };
}

async function settingInfo(key, chatId) {
  const { sections } = await settingSections(chatId);
  for (const sec of sections) {
    const info = sec.settings.find((s) => s.key === key);
    if (info) return info;
  }
  throw new Error(t("Неизвестная настройка"));
}

/** API path of a setting: global, or of one group when chatId is set. */
function settingPath(key, chatId) {
  const base = chatId === undefined || chatId === null ? "settings/" : `groups/${chatId}/settings/`;
  return base + encodeURIComponent(key);
}

async function saveSetting(key, value, chatId) {
  const info = await api(settingPath(key, chatId), { value });
  if (info.scope === "global") replaceSetting(info);
  if (key === UI_LANGUAGE_KEY) await applyLanguage();
  haptic("success");
  toast(t("Сохранено"));
  return info;
}

async function resetSetting(key, chatId) {
  const info = await api(settingPath(key, chatId) + "/reset", {});
  if (info.scope === "global") replaceSetting(info);
  if (key === UI_LANGUAGE_KEY) await applyLanguage();
  haptic("success");
  toast(info.scope === "group" ? t("Группа снова использует глобальное значение")
    : info.scope === "threads" ? t("Треды снова используют глобальное значение")
      : info.scope === "guest" ? t("Guest Mode снова использует глобальное значение")
        : t("Возвращено значение из .env"));
  return info;
}

// ------------------------------------------------------------------ home

function homeScreen() {
  const plugins = state.sections.filter((sec) => sec.plugin);
  return [
    h("div", { class: "head center" },
      h("h1", {}, t("Панель управления")),
    ),
    section({ header: t("Настройки") },
      ...state.sections.filter((sec) => !sec.plugin).map((sec) => sectionCell(sec, null))),
    section({ header: t("Управление") },
      navCell(t("👥 Группы"), groupsScreen),
      navCell(t("🏷️ Люди"), peopleScreen),
      navCell(t("📢 Рассылка"), broadcastScreen),
      plugins.length ? navCell(t("🧩 Плагины"), pluginsScreen) : null,
      navCell(t("📊 Анализ"), analyzeScreen),
      navCell(t("📈 Статистика"), statsScreen),
    ),
  ];
}

// ------------------------------------------------------------------ plugins

function pluginsScreen() {
  return [
    head(t("Плагины")),
    section({ footer: t("Дополнительные функции бота. Каждый плагин включается и настраивается отдельно.") },
      ...state.sections.filter((sec) => sec.plugin).map((sec) => sectionCell(sec, null))),
  ];
}

// ------------------------------------------------------------------ settings

function overrideBadge(info) {
  if (!info.overridden) return null;
  return info.scope === "global" ? t("изменено") : t("своё");
}

/** Value of the main setting of a section, for its row (the rest is inside). */
function sectionSummary(sec) {
  const main = sec.settings.find((s) => s.key === sec.primary) || sec.settings[0];
  if (!main) return "";
  if (main.kind === "text") return personaStatus(main);
  // Names, models and URLs speak for themselves; numbers and switches need a label
  const bare = ["str", "url", "secret", "list"];
  return bare.includes(main.kind) ? main.display : `${main.label} ${main.display}`;
}

/** Row of a settings section; chatId set = the section of that group. */
function sectionCell(sec, chatId) {
  const own = sec.settings.filter((s) => s.overridden).length;
  const isGroup = chatId !== undefined && chatId !== null;
  // A section with one setting opens its editor right away
  const screen = sec.settings.length === 1
    ? () => settingScreen(sec.settings[0].key, chatId)
    : () => sectionScreen(sec.id, chatId);
  return navCell(sec.title, screen, {
    subtitle: sectionSummary(sec),
    badge: isGroup && own ? t("своих: {count}", { count: own }) : null,
  });
}

async function sectionScreen(sectionId, chatId) {
  const { title, sections } = await settingSections(chatId);
  const sec = sections.find((s) => s.id === sectionId);
  const nodes = [
    head(plain(sec.title), title),
    section({ footer: sec.description }, ...sec.settings.map((info) => settingCell(info, chatId))),
  ];
  if (sectionId === "threads" && (chatId === undefined || chatId === null)) {
    nodes.push(section({},
      navCell(t("🎛️ Профиль тредов"), threadsProfileScreen),
      navCell(t("👤 Пользователи тредов"), threadUsersScreen),
    ));
  }
  if (sectionId === "guest" && (chatId === undefined || chatId === null)) {
    nodes.push(section({}, navCell(t("🎛️ Профиль Guest Mode"), guestProfileScreen)));
  }
  if (sectionId === "initiative") {
    nodes.push(section({}, navCell(t("📜 Последние инициативы"), () => initiativeLogScreen(chatId))));
  }
  return nodes;
}

/** Last initiative preview of each group: {chat_id: [lines]} (kept while the app is open). */
const initiativePreviews = {};

/** Latest initiative attempts of one group (chatId) or of all groups. */
async function initiativeLogScreen(chatId) {
  const isGroup = chatId !== undefined && chatId !== null;
  const data = await api("initiative/log" + (isGroup ? `?chat_id=${encodeURIComponent(chatId)}` : ""));
  const title = head(plain(t("📜 Инициативы")), isGroup ? null : t("Все группы"));
  if (!data.items.length) {
    return [title, h("div", { class: "empty" },
      t("Попыток пока не было. Здесь появятся сообщения бота и случаи, когда он решил промолчать."))];
  }
  return [
    title,
    section({ footer: t("Попытки, дошедшие до модели: отправленные сообщения и решения промолчать. Пропуски по расписанию и условиям сюда не попадают.") },
      ...data.items.map((item) => cell({
        // Text of the message (or the reason of silence) first, details below
        title: [item.target ? `↩️ ${item.target}` : "", item.text ? `«${item.text}»` : "", item.reason]
          .filter(Boolean).join("\n") || item.head,
        subtitle: [item.head, item.feedback ? t("Чат: {feedback}", { feedback: item.feedback }) : ""]
          .filter(Boolean).join(" · "),
        wrap: true,
      }))),
  ];
}

function settingCell(info, chatId) {
  const open = () => go(() => settingScreen(info.key, chatId));
  if (info.kind === "bool") {
    return splitCell({
      title: info.label,
      badge: overrideBadge(info),
      checked: info.value,
      onOpen: open,
      onToggle: (input) => toggleSetting(info, input, chatId),
    });
  }
  return cell({
    title: info.label,
    badge: overrideBadge(info),
    value: info.kind === "text" ? personaStatus(info) : info.display,
    chevron: true,
    onClick: open,
  });
}

async function toggleSetting(info, input, chatId) {
  selectionHaptic();
  input.disabled = true;
  try {
    await saveSetting(info.key, input.checked, chatId);
    await refresh();
  } catch (error) {
    input.checked = !input.checked;
    input.disabled = false;
    showError(error);
  }
}

/** Editor of one setting: options with a check mark, custom value, reset. */
async function settingScreen(key, chatId) {
  const info = await settingInfo(key, chatId);
  if (info.kind === "text") return personaScreen(info, chatId);
  const isGroup = info.scope !== "global";
  const save = (value) => saveSetting(key, value, chatId).then(refresh);

  // The current value is visible as a check mark when it is one of the options
  const checked = info.options.some((option) => option.current);
  let sub = info.kind === "bool" || checked ? null : t("Сейчас: {value}", { value: info.display });
  if (isGroup && !info.overridden) sub = (sub ? sub + " · " : "") + t("как в глобальных");
  const nodes = [head(info.label, sub, overrideBadge(info))];
  let onShow = null;

  if (info.kind === "bool") {
    nodes.push(section({ footer: info.help }, toggleCell({
      title: info.label,
      checked: info.value,
      onToggle: (input) => toggleSetting(info, input, chatId),
    })));
  } else {
    // The recommended value (computed from related settings) is a starred option
    const rec = info.recommended;
    if (info.options.length) {
      const footer = rec
        ? t("⭐ Рекомендуется: {value}. {hint}", { value: rec.display, hint: rec.hint })
        : info.text_input ? null : info.help;
      nodes.push(section({ footer },
        ...info.options.map((option) => cell({
          title: option.text,
          check: option.current,
          onClick: option.current ? null : (button) => {
            selectionHaptic();
            busy(button, () => save(option.value)).catch(showError);
          },
        }))));
    }
    if (info.text_input) {
      const isNumber = info.kind === "int" || info.kind === "float";
      const initial = info.kind === "secret" || info.value === null ? ""
        : Array.isArray(info.value) ? info.value.join(", ") : String(info.value);
      const input = h("input", {
        type: info.kind === "secret" ? "password" : isNumber ? "number" : "text",
        inputMode: info.kind === "float" ? "decimal" : isNumber ? "numeric" : undefined,
        step: info.kind === "float" ? "0.1" : isNumber ? "1" : undefined,
        placeholder: info.kind === "secret" ? t("Новый ключ") : t("Введи значение"),
        autocomplete: "off",
        value: initial,
      });
      const submit = () => {
        if (!input.value.trim() && info.kind !== "url" && info.kind !== "list") {
          throw new Error(t("Введи значение"));
        }
        return save(input.value);
      };
      input.addEventListener("input", () => mainButton.toggle(input.value !== initial));
      input.addEventListener("keydown", (event) => {
        if (event.key !== "Enter") return;
        input.blur();
        mainButton.press();
      });
      nodes.push(section({ header: t("Своё значение"), footer: info.help }, h("div", { class: "cell field" }, input)));
      onShow = () => mainButton.set(t("Сохранить"), submit, false);
    }
  }

  if (info.overridden) {
    const text = isGroup
      ? t("↩️ Как в глобальных ({value})", { value: info.default_display })
      : t("↩️ Сбросить к .env ({value})", { value: info.default_display });
    nodes.push(section({}, cell({
      ...iconTitle(text),
      tone: "accent",
      onClick: (button) => busy(button, () => resetSetting(key, chatId).then(refresh)).catch(showError),
    })));
  }
  return { nodes, onShow };
}

// ------------------------------------------------------------------ persona

function personaStatus(info) {
  if (info.scope === "group") return info.overridden ? t("своя для группы") : t("как в глобальных");
  if (info.scope === "threads") return info.overridden ? t("своя для тредов") : t("как в глобальных");
  if (info.scope === "guest") return info.overridden ? t("своя для Guest Mode") : t("как в глобальных");
  if (!info.value) return info.display;
  if (!info.is_persona) return info.overridden ? t("свой") : t("стандартный");
  return info.overridden ? t("своя") : t("стандартная");
}

/**
 * Text a reset brings back (built-in globally, the global one for a group or
 * profile): a collapsible block with a button that puts it into the editor.
 */
function defaultTextSection(info, textarea, onChange) {
  const isScope = info.scope !== "global";
  const text = h("div", { class: "default-text" }, info.default_text);
  const block = section({}, text, cell({
    title: t("Подставить в редактор"),
    tone: "accent",
    onClick: () => {
      textarea.value = info.default_text;
      onChange();
      textarea.scrollIntoView({ behavior: "smooth", block: "start" });
    },
  }));
  block.style.display = "none";
  const toggle = section({}, cell({
    ...iconTitle(isScope ? t("📄 Глобальный текст") : t("📄 Текст по умолчанию")),
    tone: "accent",
    onClick: () => { block.style.display = block.style.display === "none" ? "" : "none"; },
  }));
  return [toggle, block];
}

/** Persona text editor, saved with the Telegram MainButton. */
function personaScreen(info, chatId) {
  const isGroup = info.scope !== "global";
  const isThreads = info.scope === "threads";
  const isGuest = info.scope === "guest";
  const initial = info.value || "";
  const textarea = h("textarea", { value: initial });
  const counter = h("span", { class: "counter" });
  const update = () => {
    const length = textarea.value.trim().length;
    counter.textContent = `${length} / ${PERSONA_MAX}`;
    counter.classList.toggle("over", length > PERSONA_MAX);
    mainButton.toggle(textarea.value !== initial);
  };
  textarea.addEventListener("input", update);

  const nodes = [
    head(info.key === PERSONA_KEY ? plain(t("🎭 Персона")) : info.label, personaStatus(info)),
    section({ footer: h("div", { class: "footer-row" }, h("span", {}, info.help), counter) }, textarea),
  ];
  if (info.default_text && info.default_text !== initial) {
    nodes.push(...defaultTextSection(info, textarea, update));
  }
  if (info.overridden) {
    nodes.push(section({}, cell({
      ...iconTitle(isGroup ? t("↩️ Как в глобальных")
        : info.is_persona ? t("↩️ Стандартная персона") : t("↩️ Стандартный текст")),
      tone: "accent",
      onClick: async (button) => {
        const question = !info.is_persona
          ? (isGroup ? t("Вернуть глобальный текст?") : t("Вернуть стандартный текст?"))
          : isThreads ? t("Вернуть тредам глобальную персону?")
          : isGuest ? t("Вернуть Guest Mode глобальную персону?")
          : isGroup ? t("Вернуть группе глобальную персону?") : t("Вернуть стандартную персону?");
        if (!(await confirmAction(question, t("Вернуть")))) return;
        busy(button, () => resetSetting(info.key, chatId).then(refresh)).catch(showError);
      },
    })));
  }
  return {
    nodes,
    onShow: () => {
      const label = !info.is_persona
        ? (isThreads ? t("Сохранить для тредов")
          : isGuest ? t("Сохранить для Guest Mode")
          : isGroup ? t("Сохранить для группы") : t("Сохранить"))
        : isThreads ? t("Сохранить персону тредов")
        : isGuest ? t("Сохранить персону Guest Mode")
        : isGroup ? t("Сохранить персону группы") : t("Сохранить персону");
      mainButton.set(label, () => saveSetting(info.key, textarea.value, chatId).then(refresh), false);
      update();
    },
  };
}

// ------------------------------------------------------------------ groups

function groupMeta(group) {
  const parts = [t("{count} сообщ.", { count: group.messages })];
  if (group.pending) parts.push(t("⏳ ждёт разрешения"));
  else if (!group.enabled) parts.push(t("⛔ выключен"));
  return parts.join(" · ");
}

async function groupsScreen() {
  const groups = await api("groups");
  const title = head(plain(t("👥 Группы")));
  if (!groups.length) return [title, h("div", { class: "empty" }, t("Нет зарегистрированных групп."))];
  return [
    title,
    section({ footer: t("Выключенный бот не собирает сообщения и не отвечает в группе.") },
      ...groups.map((group) => cell({
        title: group.title,
        subtitle: groupMeta(group),
        badge: group.overridden ? t("своих: {count}", { count: group.overridden }) : null,
        chevron: true,
        onClick: () => go(() => groupScreen(group.chat_id)),
      }))),
  ];
}

async function groupScreen(chatId) {
  const group = (await api("groups")).find((g) => g.chat_id === chatId);
  if (!group) throw new Error(t("Группа не найдена"));

  const toggle = (input) => {
    selectionHaptic();
    input.disabled = true;
    api(`groups/${chatId}/toggle`, {})
      .then((result) => { input.checked = result.enabled; haptic("success"); })
      .catch((error) => { input.checked = !input.checked; showError(error); })
      .finally(() => { input.disabled = false; });
  };
  const leave = async (button) => {
    const question = t("Выйти из «{title}»? Бот напишет прощание и удалит сообщения группы из базы.",
      { title: group.title });
    if (!(await confirmAction(question, t("Покинуть")))) return;
    busy(button, () => api(`groups/${chatId}/leave`, { confirm: true }))
      .then(() => { haptic("success"); toast(t("Бот покинул группу")); return back(); })
      .catch(showError);
  };

  // Schedule of the bot's own messages; the screen works without it
  const initiative = await api(`groups/${chatId}/initiative`).catch(() => null);
  const writeNow = (button) => {
    busy(button, () => api(`groups/${chatId}/initiative`, {}))
      .then((result) => { haptic(result.sent ? "success" : "warning"); toast(result.message); return refresh(); })
      .catch(showError);
  };
  const preview = (button) => {
    busy(button, () => api(`groups/${chatId}/initiative`, { preview: true }))
      .then((result) => { initiativePreviews[chatId] = result.preview; haptic("success"); return refresh(); })
      .catch(showError);
  };
  const shown = initiativePreviews[chatId];
  const initiativeSection = initiative ? section({
    footer: h("div", {}, ...initiative.lines.map((line) => h("div", {}, line))),
  },
  cell({ ...iconTitle(t("💭 Написать сейчас")), tone: "accent", onClick: writeNow }),
  cell({ ...iconTitle(t("👁 Предпросмотр")), tone: "accent", onClick: preview }),
  navCell(t("📜 Инициативы"), () => initiativeLogScreen(chatId))) : null;
  // The last preview stays on the screen until the next one
  const previewSection = initiative && shown ? section({ header: shown[0] },
    cell({ title: shown.slice(1).join("\n"), wrap: true })) : null;

  return [
    head(group.title, t("{count} сообщ. · {chat_id}", { count: group.messages, chat_id: group.chat_id })),
    section({ footer: group.pending
      ? t("Бота добавил не админ. Включите, чтобы разрешить группу, или покиньте её.")
      : t("Выключенный бот не собирает сообщения и не отвечает в группе.") },
    toggleCell({ title: t("Бот активен в группе"), checked: group.enabled, onToggle: toggle })),
    initiativeSection,
    previewSection,
    section({}, navCell(t("🎛️ Настройки группы"), () => groupSettingsScreen(chatId), { value: group.overridden || null })),
    section({}, cell({ ...iconTitle(t("🚪 Покинуть группу")), tone: "destructive", onClick: leave })),
  ];
}

/** Settings of one group: values on top of the global ones. */
async function groupSettingsScreen(chatId) {
  const data = await groupSettings(chatId);
  const footer = t("Действуют только в этой группе. Что не задано здесь, берётся из глобальных настроек.") + " " +
    (data.overridden ? t("Своих значений: {count}.", { count: data.overridden }) : t("Своих значений пока нет."));
  const nodes = [
    head(plain(t("🎛️ Настройки группы")), data.title),
    section({ footer }, ...data.sections.map((sec) => sectionCell(sec, chatId))),
  ];
  if (data.overridden) {
    nodes.push(section({}, cell({
      ...iconTitle(t("♻️ Сбросить все настройки группы")),
      tone: "destructive",
      onClick: async (button) => {
        const question = t("Сбросить все настройки «{title}»? Группа снова будет работать по глобальным.",
          { title: data.title });
        if (!(await confirmAction(question, t("Сбросить")))) return;
        busy(button, () => api(`groups/${chatId}/settings_reset`, { confirm: true }))
          .then(() => { haptic("success"); toast(t("Настройки группы сброшены")); return refresh(); })
          .catch(showError);
      },
    })));
  }
  return nodes;
}

// ------------------------------------------------------------------ threads

/**
 * Settings of a profile (threads or Guest Mode) on top of the global ones.
 * texts: title, description, reset button, confirmation question and toast.
 */
async function profileScreen(scope, texts) {
  const data = await groupSettings(scope);
  const footer = texts.description + " " +
    (data.overridden ? t("Своих значений: {count}.", { count: data.overridden }) : t("Своих значений пока нет."));
  const nodes = [
    head(plain(texts.title)),
    section({ footer }, ...data.sections.map((sec) => sectionCell(sec, scope))),
  ];
  if (data.overridden) {
    nodes.push(section({}, cell({
      ...iconTitle(texts.reset),
      tone: "destructive",
      onClick: async (button) => {
        if (!(await confirmAction(texts.question, t("Сбросить")))) return;
        busy(button, () => api(`groups/${scope}/settings_reset`, { confirm: true }))
          .then(() => { haptic("success"); toast(texts.done); return refresh(); })
          .catch(showError);
      },
    })));
  }
  return nodes;
}

/** Models, connection and answer settings of threads. */
function threadsProfileScreen() {
  return profileScreen(THREADS_SCOPE, {
    title: t("🎛️ Профиль тредов"),
    description: t("Модели, подключение и параметры ответов в тредах. Что не задано здесь, берётся из глобальных настроек."),
    reset: t("♻️ Сбросить профиль тредов"),
    question: t("Сбросить профиль тредов? Треды снова будут работать по глобальным настройкам."),
    done: t("Профиль тредов сброшен"),
  });
}

/** Models, connection and answer settings of Guest Mode answers. */
function guestProfileScreen() {
  return profileScreen(GUEST_SCOPE, {
    title: t("🎛️ Профиль Guest Mode"),
    description: t("Модели, подключение и параметры гостевых ответов. Что не задано здесь, берётся из глобальных настроек."),
    reset: t("♻️ Сбросить профиль Guest Mode"),
    question: t("Сбросить профиль Guest Mode? Гостевые ответы снова будут работать по глобальным настройкам."),
    done: t("Профиль Guest Mode сброшен"),
  });
}

// Labels are source strings (marked with N_), translated when drawn
const THREAD_FILTERS = [["all", N_("Все")], ["pending", "⏳"], ["allowed", "✅"], ["blocked", "⛔"]];
const THREAD_CHOICES = [
  ["allowed", N_("✅ Разрешён")],
  ["default", N_("⚪ По умолчанию")],
  ["blocked", N_("⛔ Заблокирован")],
];
const THREAD_PAGE = 50;
const THREAD_REF = /^@\w+$|^\d+$/;
// null: pick "pending" on the first open when there are requests
let threadFilter = null;
let threadQuery = "";

function threadUsersPath(offset) {
  const params = new URLSearchParams({
    status: threadFilter || "all", q: threadQuery.trim(), offset: String(offset), limit: String(THREAD_PAGE),
  });
  return "threads?" + params.toString();
}

async function openThreadRef(ref) {
  try {
    const card = await api("threads/resolve?ref=" + encodeURIComponent(ref));
    go(() => threadUserScreen(card.user_id));
  } catch (error) {
    showError(error);
  }
}

async function threadUsersScreen() {
  let data = await api(threadUsersPath(0));
  if (threadFilter === null) {
    threadFilter = data.counts.pending ? "pending" : "all";
    if (threadFilter !== "all") data = await api(threadUsersPath(0));
  }
  const { stats } = data;

  const search = h("input", {
    type: "search", value: threadQuery, autocomplete: "off",
    placeholder: t("Имя, @username или id"),
  });
  const filtersEl = h("div", { class: "chips" });
  const listEl = h("div");
  let loadId = 0;
  let timer = null;

  const load = async () => {
    const id = ++loadId;
    const next = await api(threadUsersPath(0));
    if (id !== loadId) return;
    data = next;
    drawFilters();
    drawList();
  };

  const drawFilters = () => filtersEl.replaceChildren(...THREAD_FILTERS.map(([value, label]) => {
    const button = h("button", { type: "button", class: "chip" + (threadFilter === value ? " on" : "") },
      `${t(label)} ${data.counts[value]}`);
    button.addEventListener("click", () => {
      if (threadFilter === value) return;
      selectionHaptic();
      threadFilter = value;
      drawFilters();
      load().catch(showError);
    });
    return button;
  }));

  const userCell = (user) => cell({
    title: user.name,
    subtitle: user.username ? `${user.access_label} · @${user.username}` : user.access_label,
    value: user.threads,
    chevron: true,
    onClick: () => go(() => threadUserScreen(user.user_id)),
  });

  const drawList = () => {
    const parts = [];
    if (data.users.length) {
      parts.push(section({ footer: t("Число справа — тем у пользователя.") }, ...data.users.map(userCell)));
      if (data.next_offset !== null) {
        parts.push(section({}, cell({
          title: t("Показать ещё ({count})", { count: data.total - data.users.length }),
          tone: "accent",
          onClick: (button) => busy(button, () => api(threadUsersPath(data.next_offset)))
            .then((page) => { data = { ...page, users: data.users.concat(page.users) }; drawList(); })
            .catch(showError),
        })));
      }
    } else {
      const empty = threadQuery.trim() ? t("Никого не нашлось.")
        : threadFilter === "all" ? t("Пока никто не писал боту.") : t("В этом фильтре никого нет.");
      parts.push(h("div", { class: "empty" }, empty));
    }
    const ref = search.value.trim();
    if (THREAD_REF.test(ref)) {
      parts.push(section({}, cell({ title: t("Открыть {ref}", { ref }), tone: "accent", onClick: () => openThreadRef(ref) })));
    }
    listEl.replaceChildren(...parts);
  };

  search.addEventListener("input", () => {
    threadQuery = search.value;
    // Search in the whole list, not only in the chosen filter
    if (threadQuery.trim() && threadFilter !== "all") { threadFilter = "all"; drawFilters(); }
    clearTimeout(timer);
    timer = setTimeout(() => load().catch(showError), 250);
  });
  search.addEventListener("keydown", (event) => {
    const ref = search.value.trim();
    if (event.key === "Enter" && THREAD_REF.test(ref)) openThreadRef(ref);
  });
  drawFilters();
  drawList();

  const line = (label, value) => cell({ title: label, value });
  return [
    head(plain(t("👤 Пользователи тредов")),
      t("Все, кто писал боту в личку. Найди человека по имени, @username или id: " +
        "по id можно открыть и того, кто ещё не писал.")),
    section({ header: t("Сегодня") },
      line(t("Запросов"), stats.requests_today),
      line(t("Токенов"), stats.tokens_today),
    ),
    section({ header: t("Всего") },
      line(t("Тем"), stats.threads),
      line(t("Пользователей"), stats.users),
      line(t("Сообщений"), stats.messages),
    ),
    filtersEl,
    h("div", { class: "search" }, search),
    listEl,
  ];
}

async function threadUserScreen(userId) {
  const card = await api(`threads/users/${userId}`);
  const base = `threads/users/${userId}/`;
  const run = (button, path, body, message) => busy(button, () => api(base + path, body))
    .then(() => { haptic("success"); if (message) toast(message); return refresh(); })
    .catch(showError);
  const current = card.status === "allowed" || card.status === "blocked" ? card.status
    : card.status === null ? "default" : null;
  const toasts = {
    allowed: N_("Доступ разрешён"),
    blocked: N_("Пользователь заблокирован"),
    default: N_("Статус сброшен: доступ как у всех по умолчанию"),
  };
  let footer = card.default_hint;
  if (card.status === "pending") {
    footer += " " + t("Запрос ждёт решения: «По умолчанию» отклонит его, пользователь сможет запросить снова.");
  }
  const meta = [`ID ${card.user_id}`];
  if (card.username) meta.unshift("@" + card.username);

  const usage = [
    cell({ title: t("Тем"), value: card.threads }),
    cell({ title: t("Сообщений"), value: card.messages }),
    cell({ title: t("Запросов сегодня"), value: card.requests_today }),
    cell({ title: t("Токенов сегодня"), value: card.tokens_today }),
  ];
  if (card.last_activity) usage.push(cell({ title: t("Последняя активность"), value: card.last_activity }));

  const nodes = [
    head(card.name, meta.join(" · ")),
    section({ header: t("Доступ") }, cell({ title: card.access_label, wrap: true })),
    section({ header: t("Статус"), footer }, ...THREAD_CHOICES.map(([status, label]) => cell({
      title: t(label),
      check: current === status,
      onClick: current === status ? null : (button) => {
        selectionHaptic();
        run(button, "status", { status }, t(toasts[status]));
      },
    }))),
    section({ header: t("Использование") }, ...usage),
  ];
  if (card.threads) {
    nodes.push(section({}, cell({
      ...iconTitle(t("🗑️ Забыть треды")),
      tone: "destructive",
      onClick: async (button) => {
        const question = t("Удалить из базы историю всех тем {name}? Сами темы в Telegram останутся.", { name: card.name });
        if (!(await confirmAction(question, t("Забыть")))) return;
        run(button, "forget", { confirm: true }, t("История тем удалена"));
      },
    })));
  }
  return nodes;
}

// ------------------------------------------------------------------ analysis

async function analyzeScreen() {
  const groups = await api("groups");
  const chats = groups.filter((g) => g.messages > 0)
    .map((g) => ({ id: g.chat_id, title: g.title, messages: g.messages }));
  if (!chats.length) {
    return [head(plain(t("📊 Анализ")), t("В базе пока нет сообщений."))];
  }
  let chat = chats[0].id;
  let hours = PERIODS.includes(state.summary.analysis_period_hours) ? state.summary.analysis_period_hours : 24;

  return {
    nodes: [
      head(plain(t("📊 Анализ"))),
      radioSection(t("Чат"), chats.map((c) => ({ id: c.id, title: c.title, value: c.messages })), chat,
        (value) => { chat = value; }),
      radioSection(t("Период"), PERIODS.map((p) => ({ id: p, title: t("{hours} ч", { hours: p }) })), hours,
        (value) => { hours = value; }),
    ],
    onShow: () => mainButton.set(t("📊 Запустить анализ"), () => api("analyze", { chat, hours })
      .then(() => { haptic("success"); toast(t("Анализ запущен, результат придёт в чат с ботом")); })),
  };
}

// ------------------------------------------------------------------ people

// Labels are source strings (marked with N_), translated when drawn
const GENDERS = [["f", N_("♀ Женский")], ["m", N_("♂ Мужской")], [null, N_("Не задан")]];
const GENDER_ICON = { f: "♀", m: "♂" };
const PEOPLE_LIMIT = 60;
const PERSON_REF = /^@\w+$|^-?\d+$/;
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

async function peopleScreen() {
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
    const parts = [];
    if (found.length) {
      const more = found.length > PEOPLE_LIMIT
        ? t("И ещё {count} — уточни поиск.", { count: found.length - PEOPLE_LIMIT }) : null;
      parts.push(section({ footer: more }, ...found.slice(0, PEOPLE_LIMIT).map((person) => cell({
        title: person.name,
        subtitle: personMeta(person),
        chevron: true,
        onClick: () => go(() => personScreen(person.user_id)),
      }))));
    } else {
      const ref = search.value.trim();
      parts.push(h("div", { class: "empty" }, t("Никого не нашлось.")));
      if (PERSON_REF.test(ref)) {
        parts.push(section({}, cell({ title: t("Открыть {ref}", { ref }), tone: "accent", onClick: () => openRef(ref) })));
      }
    }
    list.replaceChildren(...parts);
  };
  search.addEventListener("input", drawList);
  search.addEventListener("keydown", (event) => {
    const ref = search.value.trim();
    if (event.key === "Enter" && PERSON_REF.test(ref)) openRef(ref);
  });
  drawList();

  return {
    nodes: [
      head(plain(t("🏷️ Люди ({count})", { count: people.length })),
        t("Алиасы помогают боту понять, о ком речь, пол — правильно склонять. " +
          "Найди человека по имени, @username, алиасу или id и нажми на него.")),
      h("div", { class: "search" }, search),
      list,
    ],
    onShow: () => { if (!("ontouchstart" in window)) search.focus(); },
  };
}

async function openRef(ref) {
  try {
    const person = await api("people/resolve?ref=" + encodeURIComponent(ref));
    go(() => personScreen(person.user_id));
  } catch (error) {
    showError(error);
  }
}

async function personScreen(userId) {
  const person = await api("people/resolve?ref=" + encodeURIComponent(String(userId)));
  const base = `people/${person.user_id}/`;
  const run = (button, path, body, message) => busy(button, () => api(base + path, body))
    .then(() => { haptic("success"); if (message) toast(message); return refresh(); })
    .catch(showError);

  const input = h("input", { type: "text", placeholder: t("Алиса, Элис, Лиса"), autocomplete: "off" });
  const add = h("button", { type: "button", class: "action" }, t("Добавить"));
  add.addEventListener("click", () => {
    if (!input.value.trim()) { showError(new Error(t("Введи алиасы через запятую"))); return; }
    run(add, "aliases", { aliases: input.value }, t("Алиасы сохранены"));
  });
  input.addEventListener("keydown", (event) => { if (event.key === "Enter") add.click(); });

  const meta = [`ID ${person.user_id}`, t("{count} сообщ.", { count: person.message_count })];
  if (person.last_seen) meta.push(t("последнее {date}", { date: person.last_seen }));

  return [
    head(person.name, meta.join(" · ")),
    section({ header: t("Пол") }, ...GENDERS.map(([value, label]) => cell({
      title: t(label),
      check: person.gender === value,
      onClick: person.gender === value ? null : (button) => {
        selectionHaptic();
        run(button, "gender", { gender: value }, t("Пол сохранён"));
      },
    }))),
    section({
      header: t("Алиасы"),
      footer: t("Имена и прозвища, которыми человека называют в чате. Нажми на алиас, чтобы удалить."),
    },
    ...person.aliases.map((alias) => cell({
      title: alias,
      after: h("span", { class: "remove-mark" }, "✕"),
      onClick: (button) => run(button, "aliases/remove", { alias }, t("Удалён «{alias}»", { alias })),
    })),
    h("div", { class: "cell field" }, input, add),
    ),
    person.aliases.length ? section({}, cell({
      ...iconTitle(t("🧹 Удалить все алиасы")),
      tone: "destructive",
      onClick: async (button) => {
        if (!(await confirmAction(t("Удалить все алиасы {name}?", { name: person.name }), t("Удалить")))) return;
        run(button, "aliases/clear", {}, t("Алиасы удалены"));
      },
    })) : null,
  ];
}

// ------------------------------------------------------------------ broadcasts

// Labels are source strings (marked with N_), translated when drawn
const AUDIENCES = [
  ["all_groups", N_("Все группы")],
  ["groups", N_("Выбранные группы")],
  ["all_users", N_("Все пользователи")],
  ["users", N_("Выбранные пользователи")],
];
const AUDIENCE_TEXT = {
  all_groups: N_("все группы"),
  groups: N_("выбранные группы"),
  all_users: N_("все пользователи"),
  users: N_("выбранные пользователи"),
};
const BROADCAST_STATUS = {
  sending: N_("⏳ отправляется"),
  done: N_("✅ отправлена"),
  interrupted: N_("⚠️ прервана"),
  deleting: N_("🧹 удаляется"),
  deleted: N_("🗑️ удалена"),
};
// The draft survives going back and forth between screens
const broadcastDraft = { text: "", audience: "all_groups", groups: new Set(), users: new Set(), pin: false, query: "" };

function isGroupAudience(audience) {
  return audience === "all_groups" || audience === "groups";
}

function broadcastRecipients(data, draft) {
  switch (draft.audience) {
    case "all_groups": return data.groups.filter((g) => g.default);
    case "groups": return data.groups.filter((g) => draft.groups.has(g.chat_id));
    case "all_users": return data.users.filter((u) => u.default);
    default: return data.users.filter((u) => draft.users.has(u.user_id));
  }
}

function groupNote(group) {
  if (group.pending) return t("⏳ ждёт разрешения");
  return group.enabled ? null : t("⛔ выключен");
}

function userNote(user) {
  const parts = [];
  if (!user.active) parts.push(t("🚫 заблокировал бота"));
  if (user.access === "blocked") parts.push(t("⛔ заблокирован в тредах"));
  if (user.access === "pending") parts.push(t("⏳ ждёт доступа к тредам"));
  if (user.last_seen) parts.push(t("писал {date}", { date: user.last_seen }));
  return parts.join(" · ");
}

async function broadcastScreen() {
  const data = await api("broadcasts/targets");
  const draft = broadcastDraft;
  const max = data.max_length;

  const textarea = h("textarea", { value: draft.text, placeholder: t("Текст объявления") });
  const counter = h("span", { class: "counter" });
  const picker = h("div");
  const pinZone = h("div");
  const sendText = () => t("Отправить ({count})", { count: broadcastRecipients(data, draft).length });
  const update = () => {
    draft.text = textarea.value;
    const length = textarea.value.trim().length;
    counter.textContent = `${length} / ${max}`;
    counter.classList.toggle("over", length > max);
    mainButton.setText(sendText());
  };
  textarea.addEventListener("input", update);

  const pickCell = (title, subtitle, checked, onToggle) => cell({
    title, subtitle, check: checked,
    onClick: () => { selectionHaptic(); onToggle(); drawPicker(); update(); },
  });
  const toggleId = (set, id) => { if (set.has(id)) set.delete(id); else set.add(id); };

  const drawPicker = () => {
    const parts = [];
    if (draft.audience === "groups") {
      parts.push(data.groups.length
        ? section({ header: t("Группы · отмечено {count}", { count: draft.groups.size }) },
          ...data.groups.map((g) => pickCell(g.title, groupNote(g), draft.groups.has(g.chat_id),
            () => toggleId(draft.groups, g.chat_id))))
        : h("div", { class: "empty" }, t("Нет зарегистрированных групп.")));
    } else if (draft.audience === "users") {
      const needle = draft.query.trim().replace(/^@/, "").toLowerCase();
      const found = data.users.filter((u) => !needle || u.name.toLowerCase().includes(needle)
        || String(u.user_id).includes(needle) || (u.username || "").toLowerCase().includes(needle));
      const more = found.length > PEOPLE_LIMIT
        ? t("И ещё {count} — уточни поиск.", { count: found.length - PEOPLE_LIMIT }) : null;
      parts.push(found.length
        ? section({ header: t("Пользователи · отмечено {count}", { count: draft.users.size }), footer: more },
          ...found.slice(0, PEOPLE_LIMIT).map((u) => pickCell(u.name, userNote(u), draft.users.has(u.user_id),
            () => toggleId(draft.users, u.user_id))))
        : h("div", { class: "empty" }, data.users.length ? t("Никого не нашлось.") : t("Пока никто не писал боту.")));
    }
    picker.replaceChildren(...parts);
  };

  const search = h("input", {
    type: "search", value: draft.query, autocomplete: "off", placeholder: t("Имя, @username или id"),
  });
  search.addEventListener("input", () => { draft.query = search.value; drawPicker(); });
  const searchZone = h("div", { class: "search" }, search);

  const drawPin = () => {
    searchZone.hidden = draft.audience !== "users";
    pinZone.replaceChildren(isGroupAudience(draft.audience) ? section({
      footer: t("Бот закрепит объявление без отдельного уведомления. Нужно право закреплять сообщения."),
    }, toggleCell({
      title: t("📌 Закрепить в группах"),
      checked: draft.pin,
      onToggle: (input) => { draft.pin = input.checked; selectionHaptic(); },
    })) : "");
  };

  const counts = {
    all_groups: data.groups.filter((g) => g.default).length,
    all_users: data.users.filter((u) => u.default).length,
  };
  const audiences = AUDIENCES.map(([id, label]) => ({ id, title: t(label), value: counts[id] }));

  const send = async () => {
    const text = textarea.value.trim();
    if (!text) throw new Error(t("Напиши текст объявления."));
    if (text.length > max) throw new Error(t("Слишком длинный текст: максимум {max} символов.", { max }));
    const recipients = broadcastRecipients(data, draft);
    if (!recipients.length) throw new Error(t("Некому отправлять: список получателей пуст."));
    const question = t("Отправить объявление: {whom}, получателей: {count}?",
      { whom: t(AUDIENCE_TEXT[draft.audience]), count: recipients.length });
    if (!(await confirmAction(question, t("Отправить"), "default"))) return;
    const ids = draft.audience === "groups" ? [...draft.groups] : draft.audience === "users" ? [...draft.users] : [];
    const card = await api("broadcasts", {
      audience: draft.audience, ids, text, pin: isGroupAudience(draft.audience) && draft.pin, confirm: true,
    });
    draft.text = "";
    draft.groups.clear();
    draft.users.clear();
    haptic("success");
    toast(t("Рассылка запущена, отчёт придёт в чат с ботом"));
    await go(() => broadcastCardScreen(card.id));
  };

  drawPicker();
  drawPin();
  return {
    nodes: [
      head(plain(t("📢 Рассылка"))),
      data.running ? h("div", { class: "empty" }, t("⏳ Сейчас идёт рассылка, новую можно начать после неё.")) : null,
      section({
        header: t("Объявление"),
        footer: h("div", { class: "footer-row" },
          h("span", {}, t("Из Mini App уходит только текст. Фото, видео, файлы и форматирование — " +
            "через /admin → 📢 Рассылка в чате с ботом.")), counter),
      }, textarea),
      radioSection(t("Кому"), audiences, draft.audience, (value) => {
        draft.audience = value;
        drawPicker();
        drawPin();
        update();
      }),
      pinZone,
      searchZone,
      picker,
      section({}, navCell(t("📜 История"), broadcastHistoryScreen)),
    ],
    onShow: () => {
      mainButton.set(sendText(), send);
      update();
    },
  };
}

function broadcastStatus(status) {
  return status in BROADCAST_STATUS ? t(BROADCAST_STATUS[status]) : status;
}

async function broadcastHistoryScreen() {
  const { items } = await api("broadcasts");
  const title = head(plain(t("📜 История")));
  if (!items.length) return [title, h("div", { class: "empty" }, t("Рассылок ещё не было."))];
  return [
    title,
    section({ footer: t("Последние {count}.", { count: items.length }) }, ...items.map((item) => cell({
      title: `#${item.id} · ${item.preview || t(AUDIENCE_TEXT[item.audience])}`,
      subtitle: `${item.created_at} · ${broadcastStatus(item.status)} · ${item.sent + item.deleted}/${item.total}`,
      chevron: true,
      onClick: () => go(() => broadcastCardScreen(item.id)),
    }))),
  ];
}

async function broadcastCardScreen(id) {
  const card = await api(`broadcasts/${id}`);
  const line = (label, value) => cell({ title: label, value });
  const result = [
    line(t("Статус"), broadcastStatus(card.status)),
    line(t("Кому"), t(AUDIENCE_TEXT[card.audience])),
    line(t("Доставлено"), t("{sent} из {total}", { sent: card.sent + card.deleted, total: card.total })),
    line(t("Ошибок"), card.failed),
    line(t("Недоступны"), card.blocked),
  ];
  if (card.queued) result.push(line(card.status === "sending" ? t("В очереди") : t("Не отправлено"), card.queued));
  if (card.pin) result.push(line(t("Закреплено"), card.pinned));
  if (card.deleted) result.push(line(t("Удалено"), card.deleted));

  const actions = [cell({
    ...iconTitle(t("🔄 Обновить")),
    tone: "accent",
    onClick: () => refresh(),
  })];
  if (card.can_delete) {
    actions.push(cell({
      ...iconTitle(t("🗑️ Удалить у всех")),
      tone: "destructive",
      onClick: async (button) => {
        const question = t("Удалить доставленные сообщения рассылки #{id} у всех ({count})? " +
          "Telegram позволяет это только в течение 48 часов после отправки.", { id: card.id, count: card.sent });
        if (!(await confirmAction(question, t("Удалить")))) return;
        busy(button, () => api(`broadcasts/${card.id}/delete`, { confirm: true }))
          .then(() => { haptic("success"); toast(t("Удаление запущено")); return refresh(); })
          .catch(showError);
      },
    }));
  }

  const message = card.kind === "text" ? card.text : card.preview;
  return [
    head(t("Рассылка #{id}", { id: card.id }), card.created_at),
    message ? section({ header: t("Сообщение") }, cell({ title: message, wrap: true })) : null,
    section({ header: t("Итог") }, ...result),
    card.problems.length ? section({
      header: t("Проблемы · {count}", { count: card.problems_total }),
    }, ...card.problems.map((p) => cell({ title: p.title, subtitle: p.error, wrap: true }))) : null,
    section({ footer: card.can_delete ? t("Telegram даёт удалить сообщения только в течение 48 часов после отправки.") : null },
      ...actions),
  ];
}

// ------------------------------------------------------------------ stats

async function statsScreen() {
  const stats = await api("stats");
  const line = (label, value) => cell({ title: label, value });

  const stickers = cell({
    ...iconTitle(t("🧹 Очистить кеш стикеров и GIF")),
    tone: "accent",
    onClick: (button) => busy(button, () => api("maintenance/clear_sticker_cache", {}))
      .then((data) => { haptic("success"); toast(t("Кеш очищен, записей: {count}", { count: data.cleared })); })
      .catch(showError),
  });
  const clearDb = cell({
    ...iconTitle(t("🗑️ Очистить базу")),
    tone: "destructive",
    onClick: async (button) => {
      const question = t("Удалить все сохранённые сообщения и кеш анализа? " +
        "Настройки, группы, алиасы и полы останутся. Действие необратимо.");
      if (!(await confirmAction(question, t("Очистить")))) return;
      busy(button, () => api("maintenance/clear_db", { confirm: true }))
        .then(() => { haptic("success"); toast(t("База очищена")); return loadState(); })
        .then(refresh)
        .catch(showError);
    },
  });

  return [
    head(plain(t("📈 Статистика"))),
    section({ header: plain(t("📈 База")) },
      line(t("Сообщений"), stats.total_messages),
      stats.oldest_message ? line(t("Самое старое"), stats.oldest_message) : null,
      stats.newest_message ? line(t("Самое новое"), stats.newest_message) : null,
      line(t("Записей в кеше анализа"), stats.cache_entries),
    ),
    stats.chats.length ? section({ header: t("По чатам") }, ...stats.chats.map((c) => line(c.title, c.messages))) : null,
    section({
      header: plain(t("🛠️ Обслуживание")),
      footer: t("Кеш стикеров хранит описания стикеров и GIF, чтобы не распознавать их повторно."),
    }, stickers, clearDb),
  ];
}

// ------------------------------------------------------------------ start

async function init() {
  if (!tg || !tg.initData) {
    view.replaceChildren(h("div", { class: "empty" }, t("Открой админку из Telegram: кнопка «Mini App» в панели /admin.")));
    return;
  }
  tg.ready();
  tg.expand();
  setupTheme();
  tg.onEvent("themeChanged", setupTheme);
  if (tg.BackButton) tg.BackButton.onClick(() => { back(); });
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
      const chatId = Number(groupLink[1]);
      await resetStack(homeScreen, groupsScreen, () => groupScreen(chatId), () => groupSettingsScreen(chatId));
    } else {
      await resetStack(homeScreen);
    }
  } catch (error) {
    view.replaceChildren(h("div", { class: "empty" }, "❌ " + error.message, openChatButton(error)));
  }
}

/** For non-admins (403): a button that opens the chat with the bot and closes the app. */
function openChatButton(error) {
  const data = error && error.status === 403 ? error.data : null;
  const username = data && data.bot_username;
  if (!username || !/^\w+$/.test(username)) return null;
  return h("button", {
    class: "open-chat",
    type: "button",
    onclick: () => {
      tg.openTelegramLink("https://t.me/" + username);
      // Since Bot API 7.0 openTelegramLink keeps the app open; give the link a moment first
      setTimeout(() => tg.close(), 100);
    },
  }, data.chat_button || username);
}

init();
