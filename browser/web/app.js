"use strict";

const byId = id => document.getElementById(id);
const bridge = window.chrome.webview;
const send = (Action, Value = "", Index = 0) => bridge.postMessage({ Action, Value, Index });
const node = (tag, css, text) => {
  const element = document.createElement(tag);
  if (css) element.className = css;
  if (text) element.textContent = text;
  return element;
};
let workspace = { groups: [], group: 0, tabs: [], tab: 0 };
let sending = false;
const dialog = byId("edit-group");
let editingMove = false;

function setWorkspace(state) {
  workspace = state;
  byId("groups").replaceChildren(...state.groups.map((group, index) => new Option(group, index)));
  byId("groups").value = state.group;
  byId("move-tab").disabled = state.groups.length < 2;
  byId("back").disabled = !state.back;
  byId("forward").disabled = !state.forward;
  byId("stats").textContent = "Просмотрено " + state.viewed + " · Сохранено " + state.saved;
  byId("api").textContent = state.connected ? "API настроен" : "API источника";
  byId("tabs").replaceChildren(...state.tabs.map((tab, index) => {
    const button = node("button", "", tab.title);
    button.setAttribute("aria-current", index === state.tab);
    button.addEventListener("click", () => send("tab", "", index));
    return button;
  }));
}

function setStatus(message) {
  byId("status").textContent = message || "";
}

function showMessage(message, connect = false) {
  byId("tag-bar").hidden = true;
  const panel = node("div", "empty");
  if (connect) {
    const logo = node("img", "empty-logo");
    logo.src = "rule34-logo.png";
    logo.alt = "Rule34";
    panel.append(logo);
  }
  panel.append(node("p", "", message));
  if (connect) panel.append(makeButton("Подключить API", "primary", () => send("api")));
  byId("content").replaceChildren(panel);
}

function makeButton(text, css, call) {
  const button = node("button", css, text);
  button.type = "button";
  button.addEventListener("click", call);
  return button;
}

function showTags(tags) {
  byId("tag-bar").hidden = !tags.length;
  byId("tags").replaceChildren(...tags.map(tag =>
    makeButton(tag, "", () => send("search", tag.replace(/\s+/g, "_")))));
}

function showFeed(page) {
  byId("search").value = page.Search || "";
  const grid = node("div", "feed");
  for (const post of page.Cards) {
    const tile = makeButton("", "card", () => send("address", post.Address));
    tile.title = "Открыть пост " + post.Id;
    tile.dataset.id = post.Id;
    const image = node("img");
    image.src = post.Thumbnail;
    image.alt = "Пост " + post.Id;
    image.loading = "lazy";
    tile.append(image);
    if (post.Saved || post.Viewed) {
      tile.append(node("span", post.Saved ? "marker saved" : "marker", post.Saved ? "Сохранено" : "Просмотрено"));
    }
    grid.append(tile);
  }
  const pages = node("div", "pagination");
  if (page.Previous) pages.append(makeButton("‹ Предыдущая", "", () => send("address", page.Previous)));
  if (page.Next) pages.append(makeButton("Следующая ›", "", () => send("address", page.Next)));
  if (!page.Cards.length) grid.append(node("p", "muted", "Посты не найдены"));
  byId("content").replaceChildren(grid, pages);
}

function showPost(page) {
  const panel = node("div", "post");
  const actions = node("div", "post-actions");
  const save = makeButton("Добавить в коллекцию", "primary", () => send("collect"));
  save.id = "collect";
  save.disabled = sending;
  actions.append(save);
  const viewport = node("div", "viewport");
  const stage = node("div", "stage");
  const video = /\.(mp4|webm)(?:[?#]|$)/i.test(page.Media);
  const media = node(video ? "video" : "img");
  if (video) {
    media.controls = true;
    media.preload = "metadata";
    media.playsInline = true;
  } else {
    media.alt = page.Id ? "Пост " + page.Id : "Изображение";
    const fit = makeButton("Кадр 4:3", "", () => {
      const framed = stage.classList.toggle("portrait");
      stage.scrollTop = 0;
      fit.textContent = framed ? "Целиком" : "Кадр 4:3";
    });
    actions.append(fit);
    media.addEventListener("load", () => {
      if (media.naturalHeight >= 2.2 * media.naturalWidth && !stage.classList.contains("portrait")) fit.click();
    });
  }
  if (page.Date) actions.append(node("span", "muted", page.Date.split("-").reverse().join(".")));
  media.src = page.Media;
  stage.append(media);
  viewport.append(stage);
  panel.append(actions, viewport);
  byId("content").replaceChildren(panel);
}

function showPage(page) {
  showTags(page.Tags);
  if (page.Kind === "feed") showFeed(page);
  else showPost(page);
  byId("content").scrollTop = 0;
}

for (const button of document.querySelectorAll("[data-action]")) {
  button.addEventListener("click", () => send(button.dataset.action));
}
byId("search-form").addEventListener("submit", event => {
  event.preventDefault();
  send("search", byId("search").value.trim());
});
byId("address-form").addEventListener("submit", event => {
  event.preventDefault();
  const input = byId("address");
  if (input.value.trim()) send("address", input.value.trim());
});
byId("groups").addEventListener("change", event => send("group", "", Number(event.target.value)));
byId("new-group").addEventListener("click", () => openGroupEditor(false));
byId("move-tab").addEventListener("click", () => openGroupEditor(true));

function openGroupEditor(move) {
  editingMove = move;
  byId("dialog-title").textContent = move ? "Перенести вкладку" : "Создать группу";
  byId("dialog-label").textContent = move ? "Группа" : "Название";
  byId("dialog-label").htmlFor = move ? "move-groups" : "group-name";
  byId("group-name").hidden = move;
  byId("group-name").value = "";
  byId("move-groups").hidden = !move;
  byId("move-groups").replaceChildren(...workspace.groups.flatMap((group, index) =>
    index === workspace.group ? [] : [new Option(group, index)]));
  dialog.returnValue = "";
  dialog.showModal();
}

dialog.addEventListener("close", () => {
  if (dialog.returnValue !== "accept") return;
  if (editingMove) send("moveTab", "", Number(byId("move-groups").value));
  else send("newGroup", byId("group-name").value);
});

bridge.addEventListener("message", event => {
  const message = event.data;
  switch (message.type) {
    case "workspace":
      setWorkspace(message);
      break;
    case "loading":
      setStatus("");
      showMessage("Загрузка…");
      break;
    case "page":
      showPage(message.data);
      if (message.smoke === true) {
        send("smoke-confirm", document.querySelector(".card[data-id='987654321']") ? "1" : "0");
      }
      break;
    case "error":
      showMessage(message.message, message.connect);
      break;
    case "status":
      setStatus(message.message);
      break;
    case "collecting":
      sending = message.value;
      if (byId("collect")) byId("collect").disabled = sending;
      break;
  }
});

send("ready");
