import "./dakit/split.js";
import "./dakit/tabs.js";
import "./dakit/collection.js";
import { createCardsSurface } from "./surfaces/tasks/cards.js";
import { createTemplatesSurface } from "./surfaces/tasks/templates.js";
import { createCardDialog } from "./surfaces/work-detail/dialog.js";
import {
  cardsHeaderViewModel,
  countLabel,
  groupCardItemsByMonth,
  groupCardItemsByStage,
  isActiveWorkCard,
  isArchivedWorkCard,
  isParkedWorkCard,
  labelizeWorkValue,
  operationItemFromCard,
  todayIsoDate,
} from "./core/workspace.js";

const mount = document.getElementById("workflow-surface");
const data = JSON.parse(document.getElementById("workflow-surface-data").textContent);
const today = () => data.today || todayIsoDate();
const stageLabels = {
  preparation: "To do", announced: "In progress", "after-event": "Wrap up",
  ...data.stageLabels,
};
const stageLabel = (value) => stageLabels[value] || labelizeWorkValue(value);
const workApiUrl = (path) => path;
const state = { workSnapshot: { cards: [], templates: [], cardTasks: {}, cardTasksComplete: true, cardsComplete: true, cardsLoaded: true } };
const snapshot = state.workSnapshot;
const normalizeTemplate = (template) => ({...template, id: String(template.id), name: template.name || template.title});
const normalizeTask = (task) => ({
  ...task,
  id: String(task.id),
  description: task.description || task.title,
  date: task.date || task.due_on,
  version: Number(task.version || 1),
  taskHistory: task.taskHistory || [],
  dependsOn: (task.dependsOn || []).map(String),
  prerequisites: task.prerequisites?.map((entry) => ({...entry, id: String(entry.id)})),
  fileCount: task.fileCount ?? task.attachments?.length ?? 0,
  linkedCard: task.linkedCardId && linkedCard(task.linkedCardId),

});
function linkedCard(id) {
  const found = (snapshot.cards.length ? snapshot.cards : data.cards || []).find((card) => String(card.id) === String(id));
  return found ? {...found, stageLabel: stageLabel(found.stage), url: "/cards/" + encodeURIComponent(found.id) + "/"} : null;
}
function normalizeCard(card) {
  const {
    completedAt, completedBy, activeStageBeforeCompletion, templateId,
    taskCount, openTaskCount, ...fields
  } = card;
  const normalized = {
    ...fields,
    id: String(card.id),
    version: Number(card.version || 1),
    taskCount: Number(taskCount ?? 0),
    openTaskCount: Number(openTaskCount ?? 0),
    templateId: templateId == null ? "" : String(templateId),
    cardLinks: card.cardLinks || [],
  };
  if (completedAt) normalized.completedAt = completedAt;
  if (completedBy != null && completedBy !== "") normalized.completedBy = String(completedBy);
  if (activeStageBeforeCompletion) normalized.activeStageBeforeCompletion = activeStageBeforeCompletion;
  return normalized;
}

function setCards(cards) {
  snapshot.cards = cards.map(normalizeCard);
  snapshot.activeCards = snapshot.cards.filter(isActiveWorkCard);
  snapshot.cardsById = new Map(snapshot.cards.map((card) => [card.id, card]));
}

function cacheCard(card, tasks) {
  const normalized = normalizeCard(card);
  snapshot.cardTasks[normalized.id] = (tasks || []).map(normalizeTask);
  const known = snapshot.cards.filter((entry) => entry.id !== normalized.id);
  setCards([...known, normalized]);
  return {card: normalized, tasks: snapshot.cardTasks[normalized.id]};
}

snapshot.templates = (data.templates || []).map(normalizeTemplate);
snapshot.cardTasks = Object.fromEntries(Object.entries(data.cardTasks || {}).map(([id, tasks]) => [id, tasks.map(normalizeTask)]));
setCards(data.cards || []);
if (data.card) cacheCard(data.card, data.tasks || data.cardTasks?.[data.card.id]);

const resolveDocReference = (id) => (data.sops || []).find((sop) => String(sop.id) === String(id));
const csrfToken = document.querySelector("[name=csrfmiddlewaretoken]")?.value;
const company = data.companyId ?? "personal";
async function endpoint(path, {method = "GET", headers = {}, body} = {}) {
  const url = new URL(path, location.origin);
  url.pathname = url.pathname.replace(/^\/api\//, "/ui/").replace(/\/?$/, "/");
  const response = await fetch(url.pathname + url.search, {
    method,
    headers: {
      "Accept": "application/json",
      "X-CSRFToken": csrfToken,
      "X-OpsWorkbox-Company": String(company),
      ...(body === undefined || body instanceof FormData ? {} : {"Content-Type": "application/json"}),
      ...headers,
    },
    body: body === undefined || body instanceof FormData || typeof body === "string" ? body : JSON.stringify(body),
    credentials: "same-origin",
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    const details = result.fields || result.errors;
    const fieldErrors = details && typeof details === "object" ? Object.values(details).flat().join(" ") : "";
    const error = new Error(result.message || fieldErrors || result.error || "Request failed (" + response.status + ").");
    error.status = response.status;
    throw error;
  }
  return result;
}

async function request(path, options = {}) {
  const result = await endpoint(path, options);
  if (path.startsWith("/api/cards/template-updates/")) {
    return {results: (result.results || []).map((entry) => ({...entry, cardId: String(entry.cardId)}))};
  }
  if (/^\/api\/templates\/?$/.test(path) && Array.isArray(result.results)) {
    snapshot.templates = result.results.map(normalizeTemplate);
    return {templates: snapshot.templates};
  }
  if (/^\/api\/templates\/\d+\/?$/.test(path)) {
    return {template: normalizeTemplate(result.template || result)};
  }
  return result;
}

function renderHonestState(title, message) {
  const box = document.createElement("div");
  box.className = "dk-empty ops-honest-state";
  const heading = document.createElement("p");
  heading.className = "dk-empty__title";
  heading.textContent = title;
  const detail = document.createElement("p");
  detail.className = "dk-empty__desc";
  detail.textContent = message;
  box.append(heading, detail);
  return box;
}

const cardPath = (id) => "/cards/" + encodeURIComponent(id) + "/";
const templatePath = (id) => id ? "/templates/" + encodeURIComponent(id) + "/" : "/templates/";
const cardMatch = () => /^\/cards\/(\d+)\/$/.exec(location.pathname);
const selection = () => /^\/templates\/(\d+)\/$/.exec(location.pathname)?.[1] || null;
const updateHistory = (path, method = "pushState") => {
  if (location.pathname + location.search !== path) history[method]({}, "", path);
};
const openQuickWorkflowForm = ({template} = {}) => {
  location.assign("/cards/new/" + (template?.id ? "?template=" + encodeURIComponent(template.id) : ""));
};

if (mount.dataset.surface === "templates") {
  let loadState = null;
  let routeVersion = 0;
  let templates;
  const render = () => {
    mount.replaceChildren(templates.renderTemplatesSurface());
    globalThis.dakitSplit.initSplit(mount);
  };
  const navigateCanonicalWorkspace = (path, params = {}, historyOptions = {}) => {
    if (path === "/templates" || path === "/templates/") {
      const id = params.templateId ? String(params.templateId) : null;
      if (historyOptions.history !== "none") updateHistory(templatePath(id));
      loadTemplateRoute(id);
      return;
    }
    location.assign(params.cardId ? cardPath(params.cardId) : (path.endsWith("/") ? path : path + "/"));
  };
  function loadTemplateRoute(id) {
    const params = new URLSearchParams();
    if (id) params.set("templateId", id);
    const route = {tasksSection: "templates", params};
    const token = ++routeVersion;
    templates.setRuntimeTemplateRoute(route);
    loadState = null;
    render();
    templates.resolveTemplateRouteEntity(route, token);
  }
  templates = createTemplatesSurface({
    countLabel, stageLabel, getAllDocuments: () => [], getWorkspaceEntityState: () => loadState,
    resolveDocReference, isWorkspaceRouteFresh: (token) => token === routeVersion,
    navigateCanonicalWorkspace, openQuickWorkflowForm, openNewTemplate: () => location.assign("/templates/new/"),
    renderHonestState,
    renderEntityLoadState: (container, info) => container.append(renderHonestState("Template unavailable", info.error)),
    renderTasksSurface: render, request,
    refreshOperationsWorkSnapshot: async () => {
      const {results} = await endpoint("/ui/cards/");
      setCards(results || []);
    },
    setWorkspaceEntityState: (next) => { loadState = next; }, state, workApiUrl,
  });
  const selected = selection() || (data.selectedTemplateId ? String(data.selectedTemplateId) : null);
  templates.setRuntimeTemplateRoute({tasksSection: "templates", params: new URLSearchParams(selected ? {templateId: selected} : {})});
  render();
  window.addEventListener("popstate", () => loadTemplateRoute(selection()));
} else {
  let boardPath = location.pathname === "/cards/archive/" || data.archived ? "/cards/archive/" : "/cards/";
  let opened = null;
  let render;
  const dialog = createCardDialog({
    today, endpoint, resolveDocReference, stageLabel,
    members: data.members || [], currentUserId: data.currentUserId, canManage: Boolean(data.canManage),
    templateName: (id) => snapshot.templates.find((entry) => entry.id === String(id))?.name,
    templatePath,
    refresh: async (id) => {
      const payload = await endpoint(cardPath(id).replace(/^\/cards/, "/ui/cards"));
      const updated = cacheCard(payload.card, payload.tasks);
      render();
      return updated;
    },
    onTaskRoute: (id, taskId) => updateHistory(cardPath(id) + (taskId ? "?taskId=" + encodeURIComponent(taskId) : "")),
    onClose: () => {
      opened = null;
      updateHistory(boardPath);
      render();
    },
    onDelete: (id) => {
      delete snapshot.cardTasks[id];
      setCards(snapshot.cards.filter((card) => card.id !== String(id)));
      render();
    },
  });
  function openCard(id, {history = true} = {}) {
    opened = String(id);
    const card = snapshot.cardsById.get(opened);
    if (!card) return;
    if (history) updateHistory(cardPath(id));
    dialog.open(card, snapshot.cardTasks[opened] || [], new URLSearchParams(location.search).get("taskId"));
  }
  const cards = createCardsSurface({
    cardsHeaderViewModel, countLabel, getActiveWorkspaceRoute: () => ({path: boardPath.replace(/\/$/, "")}),
    groupCardItemsByMonth, groupCardItemsByStage: (items) => groupCardItemsByStage(items, stageLabels),
    isArchivedWorkCard, isParkedWorkCard,
    navigateCanonicalWorkspace: (path, params = {}) => {
      if (path === "/templates") {
        location.assign(templatePath(params.templateId));
        return;
      }
      boardPath = path === "/cards/archive" ? "/cards/archive/" : "/cards/";
      updateHistory(boardPath);
      render();
    },
    openCardPanel: openCard, openQuickWorkflowForm,
    operationItemFromCard: (card, tasks, options) => operationItemFromCard(card, tasks, {...options, stageLabel}),
    refreshDocuments: () => render(), renderHonestState, request, state, todayIsoDate: today, workApiUrl,
  });
  render = () => {
    mount.replaceChildren(cards.renderWorkflowsSurface());
    globalThis.dakitTabs.sync(mount);
  };
  render();
  window.addEventListener("popstate", () => {
    const match = cardMatch();
    if (match) {
      openCard(match[1], {history: false});
    } else {
      opened = null;
      dialog.dismiss();
      boardPath = location.pathname === "/cards/archive/" ? "/cards/archive/" : "/cards/";
      render();
    }
  });
  const initialCard = cardMatch()?.[1] || data.card?.id;
  if (initialCard) openCard(initialCard, {history: false});
}
