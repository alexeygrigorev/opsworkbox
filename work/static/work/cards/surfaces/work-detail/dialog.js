import { formatUtcMinute } from "../../core/dates.js";
import { documentHref, isHttpLink, opensInNewTab } from "../../core/links.js";
import {
  cardAnchorTone, formatCardAnchorLabel, isArchivedWorkCard, isParkedWorkCard, labelizeWorkValue,
  summarizeCardProgress, workCardIssueNumber, workCardTitle, workTaskTitle,
} from "../../core/workspace.js";
import { createCardChecklist } from "./card-checklist.js";
import { createCardSummary } from "./card-summary.js";
import { renderCardReferencesSection } from "./card-references.js";
import { renderCardTemplateUpdate } from "./card-template-review.js";
import { renderCardLinksSection, renderLinkRow } from "./link-rows.js";
import { renderTaskChecklist } from "./task-checklist.js";
import { renderTaskCompletion } from "./task-completion.js";
import { renderAddPrerequisite, renderTaskDependencies } from "./task-prerequisites.js";
import { renderTaskLinkedCard } from "./task-linked-card.js";

function element(tag, classes, text) {
  const node = document.createElement(tag);
  if (classes) node.className = classes;
  if (text !== undefined) node.textContent = text;
  return node;
}

function action(label, handler, modifier = "secondary") {
  const control = element("button", "dk-button dk-button--" + modifier + " dk-button--sm", label);
  control.type = "button";
  control.addEventListener("click", handler);
  return control;
}

function link(label, path) {
  const item = element("a", "dk-button dk-button--secondary dk-button--sm", label);
  item.href = path;
  return item;
}

function field(label, input) {
  const wrapper = element("label", "workflow-field", label);
  wrapper.append(input);
  return wrapper;
}

function input(type, value = "", required = false) {
  const control = element("input", "dk-input");
  control.type = type;
  control.value = value;
  control.required = required;
  return control;
}

function textArea(value = "") {
  const control = element("textarea", "dk-textarea");
  control.value = value;
  control.rows = 3;
  return control;
}

export function createCardDialog({
  endpoint, refresh, today, resolveDocReference, stageLabel = labelizeWorkValue, templatePath, templateName, members = [],
  currentUserId = null, canManage = false, onTaskRoute, onClose, onDelete,
}) {
  const dialog = element("dialog", "dk-dialog workflow-card-dialog");
  dialog.setAttribute("aria-labelledby", "workflow-card-title");
  const heading = element("h2");
  heading.id = "workflow-card-title";
  const head = element("header", "dk-dialog__head");
  const close = action("Close card", () => closeDialog(), "secondary");
  close.className = "dk-icon-button workflow-modal-close";
  close.setAttribute("aria-label", "Close card");
  close.textContent = "×";
  head.append(heading, close);
  const cardPanelBody = element("div", "dk-dialog__body workflow-modal-main");
  dialog.append(head, cardPanelBody);
  document.body.append(dialog);

  let card = null;
  let tasks = [];
  let selectedTask = null;
  let message = "";
  let messageTone = "error";
  let busy = false;
  let openGeneration = 0;
  let preview = null;
  let previewError = "";
  let redates = null;
  let referencesExpanded = null;
  let missingLinksExpanded;
  const editingLinks = new Set();
  const expandedAttachments = new Set();
  const people = new Map(members.map((member) => [String(member.id), member.name || member.username]));
  const memberName = (id) => people.get(String(id));
  const detail = {};
  const cardEndpoint = () => "/ui/cards/" + card.id + "/";
  const taskEndpoint = (task) => "/ui/tasks/" + task.id + "/";
  const findTask = (id) => tasks.find((task) => task.id === String(id));
  const cardPath = (suffix = "") => "/cards/" + card.id + "/" + suffix;
  const canEditCard = () => canManage || String(card.ownerId) === String(currentUserId);

  function setMessage(text, tone = "error") {
    message = text;
    messageTone = tone;
  }

  function closeDialog() {
    dismiss();
    onClose();
  }

  function dismiss() {
    openGeneration += 1;
    if (dialog.open) dialog.close();
    card = null;
  }

  dialog.addEventListener("cancel", (event) => {
    event.preventDefault();
    if (selectedTask) openTaskPanel(null);
    else closeDialog();
  });

  async function loadPreview(optionalGroups, counts) {
    if (!card?.templateId) return;
    const generation = openGeneration;
    try {
      const options = optionalGroups === undefined && counts === undefined
        ? {}
        : {method: "POST", body: {previewOnly: true, expectedVersion: card.version, optionalGroups, counts}};
      const {preview: nextPreview} = await endpoint(cardEndpoint() + "template-update/", options);
      if (generation !== openGeneration) return;
      preview = nextPreview;
      previewError = "";
    } catch (error) {
      if (generation !== openGeneration) return;
      previewError = error.message;
    }
    if (!selectedTask) renderCardPanel({preserveDrafts: true});
  }

  async function perform(path, options, {after, reload = true} = {}) {
    if (busy) return false;
    busy = true;
    dialog.setAttribute("aria-busy", "true");
    for (const control of cardPanelBody.querySelectorAll("button, input, select, textarea")) {
      control.disabled = true;
    }
    setMessage("");
    const id = card.id;
    const generation = openGeneration;
    try {
      const response = await endpoint(path, options);
      if (generation !== openGeneration) return false;
      if (reload) {
        const updated = await refresh(id);
        if (generation !== openGeneration) return false;
        card = updated.card;
        tasks = updated.tasks;
      }
      after?.(response);
      if (reload) {
        preview = null;
        loadPreview();
      }
      return true;
    } catch (error) {
      if (generation !== openGeneration) return false;
      setMessage(error.message);
      if (error.status === 409) {
        try {
          const updated = await refresh(id);
          if (generation !== openGeneration) return false;
          card = updated.card;
          tasks = updated.tasks;
          preview = null;
          loadPreview();
        } catch { /* Leave the conflict message available. */ }
      }
      return false;
    } finally {
      if (generation === openGeneration) {
        busy = false;
        dialog.removeAttribute("aria-busy");
        renderCardPanel({preserveDrafts: true});
      }
    }
  }

  function updateCard(fields) {
    return perform(cardEndpoint(), {method: "PATCH", body: {expectedVersion: card.version, ...fields}});
  }

  function transitionCard(next) {
    return perform(cardEndpoint() + next + "/", {method: "POST", body: {expectedVersion: card.version}});
  }

  function updateTask(task, fields) {
    return perform(taskEndpoint(task), {method: "PATCH", body: {expectedVersion: task.version, ...fields}});
  }

  function transitionTask(task, next, fields = {}) {
    return perform(taskEndpoint(task) + next + "/", {method: "POST", body: {expectedVersion: task.version, ...fields}});
  }

  function updateTaskStatus(id, status, version, fields = {}) {
    const task = findTask(id);
    if (!task || task.version !== version) return false;
    if (status === "done") return transitionTask(task, task.status === "waiting" ? "resolve-done" : "complete", fields);
    return transitionTask(task, "reopen", fields);
  }

  function openTaskPanel(taskId, {push = true} = {}) {
    const id = taskId == null ? null : String(taskId);
    selectedTask = id && findTask(id) ? id : null;
    setMessage("");
    if (push) onTaskRoute(card.id, selectedTask);
    renderCardPanel();
  }

  const renderCardChecklist = createCardChecklist({
    detail, updateTaskStatus, openTaskPanel, memberName, cardPanelBody, renderCardPanel,
  });

  function renderFeedback() {
    if (!message) return null;
    const note = element("p", "dk-callout dk-callout--" + (messageTone === "error" ? "danger" : "info"), message);
    note.setAttribute("role", messageTone === "error" ? "alert" : "status");
    return note;
  }

  function renderRedates() {
    const section = element("details", "workflow-detail-section");
    section.append(element("summary", "", "Re-date open tasks"));
    const review = action("Review dates", () =>
      perform(cardEndpoint() + "redate-tasks/", {}, {reload: false, after: (result) => {redates = result;}}));
    review.disabled = busy || !card.anchorDate;
    section.append(review);
    if (redates) {
      section.open = true;
      if (!redates.changes?.length) {
        section.append(element("p", "", "Open tasks are aligned with the card date."));
      } else {
        const list = element("ul", "card-template-change-list");
        for (const change of redates.changes) {
          list.append(element("li", "", change.description + ": " + (change.from || "no date") + " → " + change.to));
        }
        const apply = action("Apply reviewed dates", () => perform(cardEndpoint() + "redate-tasks/", {
          method: "POST", body: {expectedVersion: card.version},
        }, {after: (result) => {
          redates = null;
          setMessage(result.updatedCount + " tasks re-dated.", "info");
        }}), "primary");
        apply.disabled = busy;
        section.append(list, apply);
      }
    }
    return section;
  }

  function renderCardContent() {
    const nodes = [];
    if (card.templateId) {
      const name = templateName(card.templateId) || "Template";
      const templateLink = link("Template: " + name + " · View template", templatePath(card.templateId));
      templateLink.classList.add("card-template-link");
      const row = element("div", "card-template-link-row");
      row.append(templateLink);
      nodes.push(row);
    }
    const progress = summarizeCardProgress(card, tasks, today());
    nodes.push(createCardSummary({
      card, cardAnchorTone, cardEditDisabled: !canEditCard(), detail, formatCardAnchorLabel, isArchivedWorkCard, isParkedWorkCard, labelizeWorkValue: stageLabel,
      parkCardPanel: () => transitionCard("park"), progress, resumeCardPanel: () => transitionCard("resume"),
      state: {workSnapshot: {usersById: new Map([...people].map(([id, name]) => [id, {name}]))}}, today: today(),
      updateCardStage: (_id, stage) => updateCard({stage}), workCardIssueNumber, workTaskTitle,
    }));
    const actions = element("div", "actions workflow-card-actions");
    if (canEditCard()) actions.append(link("Edit card", cardPath("edit/")));
    if (card.status !== "archived") actions.append(link("Add task", cardPath("tasks/new/")));
    if (canManage) {
      const remove = action("Delete card…", async () => {
        if (!window.confirm("Delete this card and its tasks permanently?")) return;
        const id = card.id;
        await perform(cardEndpoint(), {method: "DELETE", body: {expectedVersion: card.version}}, {
          reload: false, after: () => {onDelete(id); closeDialog();},
        });
      }, "danger");
      remove.disabled = busy;
      actions.append(remove);
    }
    nodes.push(actions);
    if (canEditCard() && card.templateId && (preview || previewError) && card.status !== "archived") {
      const update = renderCardTemplateUpdate(card, {templateUpdate: preview, templateUpdateError: previewError}, {
        detail, renderCardPanel, reloadCardTemplateUpdate: (_id, groups, counts) => loadPreview(groups, counts),
        applyCardTemplateUpdate: (_id, previewToken, optionalGroups, counts) => perform(cardEndpoint() + "template-update/", {
          method: "POST", body: {expectedVersion: card.version, previewToken, optionalGroups, counts},
        }, {after: () => {
          detail.activeCardTemplateReviewOpen = false;
          setMessage("Reviewed template update applied.", "info");
        }}),
      });
      if (update) nodes.push(update);
    }
    if (card.cardLinks.length) {
      nodes.push(renderCardLinksSection({
        card, busy: busy || !canEditCard(), isEditorOpen: (key) => editingLinks.has(key),
        onEditingChange: (key, open) => open ? editingLinks.add(key) : editingLinks.delete(key),
        missingExpanded: missingLinksExpanded,
        onToggleMissing: (open) => {
          missingLinksExpanded = open;
          renderCardPanel({preserveDrafts: true});
        },
        onSaveLink: (name, value) => updateCard({
          cardLinks: card.cardLinks.map((entry) => (entry.name || entry.label) === name ? {...entry, url: value} : entry),
        }),
      }));
    }
    const checklist = renderCardChecklist(card, tasks, progress, today());
    if (checklist) nodes.push(checklist);
    const references = renderCardReferencesSection({
      resolveDocReference,
      localDocPathFromHref: (href) => typeof href === "string" && href.startsWith("/sops/") ? href : "",
      expanded: referencesExpanded,
      onToggle: (open) => {
        referencesExpanded = open;
        renderCardPanel({preserveDrafts: true});
      },
    }, card, tasks);
    if (references) nodes.push(references);
    if (canEditCard() && card.anchorDate && card.status !== "archived") nodes.push(renderRedates());
    return nodes;
  }

  function renderActionForm(label, controls, submit) {
    const details = element("details", "workflow-action-form");
    details.append(element("summary", "", label));
    const form = element("form", "workflow-fields dk-stack");
    for (const [title, control] of Object.values(controls)) form.append(field(title, control));
    const save = element("button", "dk-button dk-button--secondary dk-button--sm", label);
    save.disabled = busy;
    form.append(save);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      submit(Object.fromEntries(Object.entries(controls).map(([name, [, control]]) => [name, control.value])));
    });
    details.append(form);
    return details;
  }

  function renderWaitingActions(task) {
    const section = element("div", "workflow-task-options");
    if (task.status !== "waiting") {
      section.append(renderActionForm("Mark waiting", {
        waitingFor: ["Waiting for", input("text", task.waitingFor || "", true)],
        followUpAt: ["Follow up on", input("date", today(), true)],
        channel: ["Channel", input("text", "", true)],
        note: ["Note", input("text", "", true)],
      }, (fields) => transitionTask(task, "mark-waiting", fields)));
      return section;
    }
    section.append(element("p", "dk-callout dk-callout--info", "Waiting for " + task.waitingFor + " · " + (task.followUpAt || "")));
    for (const [title, next] of [["Record response", "response-received"], ["Unblock task", "unblock"]]) {
      section.append(renderActionForm(title, {note: ["Note", input("text", "", true)]}, (fields) => transitionTask(task, next, fields)));
    }
    section.append(renderActionForm("Record follow-up", {
      nextFollowUpAt: ["Next follow-up", input("date", today(), true)],
      channel: ["Channel", input("text", task.followUpChannel || "", true)],
      note: ["Note", input("text", "", true)],
    }, (fields) => transitionTask(task, "follow-up-sent", fields)));
    return section;
  }

  function attachments(task) {
    const details = element("details", "workflow-detail-section");
    details.append(element("summary", "", "Attachments"));
    const path = taskEndpoint(task) + "attachments/";
    const body = element("div", "workflow-fields");
    details.append(body);
    details.open = expandedAttachments.has(task.id);
    for (const file of task.attachments || []) {
      const row = element("div", "actions workflow-attachment");
      const name = element("a", "", file.filename);
      name.href = path + file.id + "/";
      row.append(name, action("Remove " + file.filename, () => {
        perform(path + file.id + "/", {method: "DELETE", body: {expectedVersion: task.version}});
      }, "danger"));
      body.append(row);
    }
    details.addEventListener("toggle", () => {
      if (details.open) expandedAttachments.add(task.id);
      else expandedAttachments.delete(task.id);
    });
    const uploader = element("form", "workflow-fields dk-stack");
    const attach = input("file", "", true);
    uploader.append(field("Upload file", attach));
    const submit = element("button", "dk-button dk-button--secondary dk-button--sm", "Upload");
    submit.disabled = busy;
    uploader.append(submit);
    uploader.addEventListener("submit", async (event) => {
      event.preventDefault();
      if (!attach.files?.[0]) return;
      const body = new FormData();
      body.append("file", attach.files[0]);
      body.append("expectedVersion", String(task.version));
      await perform(path, {method: "POST", body});
    });
    body.append(uploader);
    return details;
  }

  function taskEditor(task) {
    const details = element("details", "workflow-detail-section");
    details.append(element("summary", "", "Edit task"));
    const form = element("form", "workflow-fields dk-stack");
    const name = input("text", task.description, true);
    const date = input("date", task.date || "");
    const instructions = textArea(task.instructions || "");
    const owner = element("select", "dk-select");
    const none = element("option", "", "Unassigned");
    none.value = "";
    owner.append(none);
    for (const [id, member] of people) {
      const option = element("option", "", member);
      option.value = id;
      owner.append(option);
    }
    owner.value = String(task.assigneeId || "");
    form.append(field("Task title", name), field("Due date", date), field("Instructions", instructions));
    if (canManage && people.size) form.append(field("Assignee", owner));
    const save = element("button", "dk-button dk-button--primary dk-button--sm", "Save task");
    save.disabled = busy;
    form.append(save);
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      updateTask(task, {
        description: name.value, date: date.value || null, instructions: instructions.value,
        ...(canManage && people.size ? {assigneeId: owner.value ? Number(owner.value) : null} : {}),
      });
    });
    details.append(form);
    return details;
  }

  function renderTask(task) {
    const nodes = [];
    const meta = element("div", "actions");
    const back = action("Back to card", () => openTaskPanel(null));
    meta.append(back, element("span", "dk-badge", labelizeWorkValue(task.status)));
    if (task.date) meta.append(element("time", "", formatCardAnchorLabel(task.date, today())));
    if (task.snoozedUntil) meta.append(element("span", "dk-badge", "Snoozed to " + task.snoozedUntil));
    nodes.push(meta);
    if (task.instructions) nodes.push(element("p", "workflow-task-note", task.instructions));
    const sop = task.instructionDocId ? resolveDocReference(task.instructionDocId) : null;
    const instructions = sop?.path ? documentHref(sop.path) : isHttpLink(task.instructionsUrl) ? task.instructionsUrl : null;
    if (instructions) {
      const reference = element("a", "dk-link", sop?.title || "Instructions");
      reference.href = instructions;
      opensInNewTab(reference);
      nodes.push(reference);
    }
    if (task.skipReason) nodes.push(element("p", "dk-callout dk-callout--info", "Skipped · " + task.skipReason));
    const dependencies = {
      openTask: openTaskPanel, siblings: tasks, loadCardTasks: async () => tasks, busy,
      onSave: (ids) => updateTask(task, {dependsOn: ids.map(Number)}),
    };
    nodes.push(renderTaskDependencies(task, dependencies).element);
    const addPrereq = renderAddPrerequisite(task, dependencies);
    if (addPrereq) nodes.push(addPrereq);
    const checklist = renderTaskChecklist(task, {
      resolveDocReference, busy,
      toggleTaskChecklistItem: (_id, itemId, checked) => transitionTask(task, checked ? "checklist-check" : "checklist-uncheck", {itemId: String(itemId)}),
    });
    if (checklist) nodes.push(checklist);

    if (task.requiredLinkName || task.link) {
      const list = element("ul", "link-rows");
      list.append(renderLinkRow({
        label: task.requiredLinkName || "Task link",
        value: task.link || "",
        disabled: busy,
        onSave: (value) => updateTask(task, {link: value}),
      }));
      nodes.push(list);
    }

    if (task.linkCard || task.linkedCardId) {
      nodes.push(renderTaskLinkedCard(task, {
        busy, createTaskActionButton: action,
        onSave: (id) => transitionTask(task, "link-card", {cardId: id === null ? null : Number(id)}),
      }));
    }

    const actions = element("div", "actions");
    const stateSection = element("div", "workflow-fields");
    const open = task.status === "todo" || task.status === "waiting";
    if (open) {
      const skip = renderActionForm("Skip task", {reason: ["Reason", input("text", "", true)]}, (fields) => transitionTask(task, "skip", fields));
      const waiting = renderWaitingActions(task);
      const controls = renderTaskCompletion({
        actions, stateSection, busy, task, parentCard: card, siblingTasks: tasks, openTaskPanel,
        evidence: {hasFiles: () => Boolean(task.fileCount || task.attachments?.length)},
        closeTaskPanel: () => openTaskPanel(null),
        createTaskActionButton: (label, handler) => {
          const complete = label === "Mark done";
          const button = action(complete && task.status === "waiting" ? "Resolve as done" : label, handler, complete ? "primary" : "secondary");
          if (label === "Mark waiting" && task.status === "waiting") button.hidden = true;
          return button;
        },
        updateTaskStatus, markTaskWaiting: () => waiting.querySelector("details")?.setAttribute("open", ""),
        renderSkipButton: () => action("Skip…", () => skip.setAttribute("open", "")),
      });
      if (task.checklistItems?.some((item) => !item.checked)) {
        const gate = () => { controls.complete.disabled = true; controls.complete.title = "Complete all checklist items first"; };
        gate();
        stateSection.addEventListener("input", gate);
      }
      stateSection.append(waiting, skip);
      stateSection.append(renderActionForm("Reschedule with dependents", {
        date: ["New due date", input("date", task.date || today(), true)],
      }, (fields) => transitionTask(task, "reschedule", fields)));
      if (task.snoozedUntil) {
        stateSection.append(action("Unsnooze", () => transitionTask(task, "unsnooze")));
      } else {
        stateSection.append(renderActionForm("Snooze", {
          snoozedUntil: ["Snooze until", input("date", today(), true)],
          reason: ["Reason", input("text", "", true)],
        }, (fields) => transitionTask(task, "snooze", fields)));
      }
    } else {
      const skipped = task.status === "skipped";
      const reopen = action(skipped ? "Unskip" : "Reopen", () => transitionTask(task, skipped ? "unskip" : "reopen"), "primary");
      reopen.disabled = busy;
      actions.append(reopen);
    }
    nodes.push(actions, stateSection, taskEditor(task));
    nodes.push(attachments(task));
    const notes = element("details", "workflow-detail-section");
    notes.append(element("summary", "", "Notes and history"));
    const addNote = renderActionForm("Add note", {note: ["Note", input("text", "", true)]}, (fields) => transitionTask(task, "add-note", fields));
    notes.append(addNote);
    const historyList = element("ul", "task-history-list workflow-history");
    for (const entry of [...(task.taskHistory || [])].reverse()) {
      const timestamp = entry.at || entry.createdAt;
      const label = labelizeWorkValue(entry.action || entry.type || entry.kind || "Updated");
      historyList.append(element("li", "task-history-event", [label, entry.note, timestamp ? formatUtcMinute(timestamp) : ""].filter(Boolean).join(" · ")));
    }
    notes.append(historyList);
    nodes.push(notes);
    return nodes;
  }

  function renderCardPanel({preserveDrafts = false} = {}) {
    if (!card) return;
    const scrollTop = cardPanelBody.scrollTop;
    const drafts = new Map(preserveDrafts ? [...cardPanelBody.querySelectorAll("[data-card-draft-key]")].map((input) => [input.dataset.cardDraftKey, input.value]) : []);
    detail.activeCardPanelData = {card, tasks};
    detail.activeTaskMutationBusy = busy;
    detail.activeCardMutationBusy = busy;
    detail.activeCardTemplateBusy = busy;
    const task = selectedTask ? findTask(selectedTask) : null;
    heading.textContent = task ? workTaskTitle(task) : workCardTitle(card);
    close.setAttribute("aria-label", task ? "Close task and card" : "Close card");
    const feedback = renderFeedback();
    cardPanelBody.replaceChildren(...(feedback ? [feedback] : []), ...(task ? renderTask(task) : renderCardContent()));
    if (preserveDrafts) {
      cardPanelBody.scrollTop = scrollTop;
      for (const input of cardPanelBody.querySelectorAll("[data-card-draft-key]")) {
        if (drafts.has(input.dataset.cardDraftKey)) input.value = drafts.get(input.dataset.cardDraftKey);
      }
    }
  }

  function open(nextCard, nextTasks, taskId) {
    openGeneration += 1;
    card = nextCard;
    tasks = nextTasks;
    selectedTask = taskId && findTask(taskId) ? String(taskId) : null;
    busy = false;
    dialog.removeAttribute("aria-busy");
    preview = null;
    previewError = "";
    redates = null;
    referencesExpanded = null;
    missingLinksExpanded = undefined;
    editingLinks.clear();
    expandedAttachments.clear();
    detail.activeCardTemplateReviewOpen = false;
    setMessage("");
    renderCardPanel();
    if (!dialog.open) dialog.showModal();
    loadPreview();
  }

  return {open, dismiss};
}
