import { afterText, blockedReason, blockingPrerequisites, orderAfterPrerequisites, prerequisiteStatusLabel } from "../../core/task-dependencies.js";
import { taskTitleParts } from "../../core/task-display.js";
import { cardLinkUrlForTask, describeMissingProof, hasTaskFileEvidence, taskProofState } from "../../core/task-proof.js";
import { formatCardAnchorLabel, isCanonicalWorkTask, isResolvedWorkTask, isWaitingOrFollowUpTask, workTaskTitle } from "../../core/workspace.js";
import { appendChecklistOptionality } from "./task-completion.js";
import { appendBreakableText } from "./card-summary.js";
import { renderChecklistLinkedCard } from "./task-linked-card.js";

export function createCardChecklist(context) {
  const {
    detail, updateTaskStatus, openTaskPanel, memberName, cardPanelBody, renderCardPanel,
  } = context;
  const completedVisibility = new Map();
  const openTaskLinkPrompts = new Set();
  const sortCardChecklistTasks = orderAfterPrerequisites;

  function renderCardChecklistItem(task, cardId, today) {
    if (!isCanonicalWorkTask(task)) {
      throw new Error("Task payload is not in the canonical versioned shape");
    }
    const row = document.createElement("div");
    row.className = "card-checklist-item";
    const status = task.status;
    const isDone = status === "done" || status === "skipped";
    const isSkipped = status === "skipped";
    const isWaiting = status === "waiting";
    const pendingStatus = detail.activeTaskMutationBusy &&
      detail.activeTaskPanelDraft?.taskId === task.id &&
      detail.activeTaskPanelDraft?.kind === "status"
      ? detail.activeTaskPanelDraft.payload?.status
      : null;

    const activeCard = detail.activeCardPanelData?.card || null;
    const resolvedTaskLink = cardLinkUrlForTask(activeCard, task);
    const missingLink = !isDone && Boolean(task.requiredLinkName) && !resolvedTaskLink;
    const missingFile =
      !isDone && task.requiresFile && !hasTaskFileEvidence(task);
    const unchecked = task.checklistItems?.some((item) => !item.checked);
    const missingProof = !isDone
      ? taskProofState(task, activeCard).missing.filter(
        (entry) => entry !== task.requiredLinkName && entry !== "required file",
      )
      : [];
    if (!isDone && unchecked) missingProof.push("checklist items");

    const siblingTasks = detail.activeCardPanelData?.tasks || [];
    const blockedBy = blockedReason(task, siblingTasks);
    const blocking = blockingPrerequisites(task, siblingTasks);
    const isBlocked = blocking.length > 0;
    const cleanTitle = taskTitleParts(workTaskTitle(task), task?.tags).title;
    const mutationBusy =
      detail.activeTaskMutationBusy ||
      detail.activeCardMutationBusy ||
      detail.activeCardTemplateBusy;
    const canInlineCompleteWithLink =
      !isDone &&
      !isWaiting &&
      !isBlocked &&
      missingLink &&
      !missingFile &&
      missingProof.length === 0;

    // A skipped Task is resolved without being done: a dash mark instead of
    // a checked box, a muted title that is not struck through, and its reason
    // on a muted line underneath.
    let control;
    if (isSkipped) {
      control = document.createElement("span");
      control.className = "card-checklist-skip";
      control.setAttribute("role", "img");
      control.setAttribute("aria-label", "Skipped");
      control.title = "Skipped: unskip it from the task";
    } else {
      const checkbox = document.createElement("input");
      checkbox.type = "checkbox";
      checkbox.setAttribute(
        "aria-label",
        `${isDone ? "Reopen" : "Complete"} ${cleanTitle}`,
      );
      // Preserve the native checkbox state while the change handler is awaiting
      // the server. The pending rerender must not make Playwright/keyboard users
      // observe an unchecked replacement after they just checked it.
      checkbox.checked = pendingStatus ? pendingStatus === "done" : isDone;
      checkbox.disabled =
        mutationBusy ||
        isWaiting || Boolean(blockedBy) ||
        missingLink || missingFile || missingProof.length > 0;
      if (checkbox.disabled && !isDone) {
        const reasons = [];
        if (blockedBy) reasons.push(blockedBy);
        if (missingLink) reasons.push(`Fill in ${task.requiredLinkName}`);
        if (missingFile) reasons.push("Upload required file");
        for (const entry of missingProof) reasons.push(describeMissingProof(entry));
        if (isWaiting) reasons.push("Waiting task");
        checkbox.title = reasons.join("; ");
      }
      checkbox.addEventListener("change", () => {
        updateTaskStatus(task.id, isDone ? "todo" : "done", task.version);
      });
      control = checkbox;
    }

    const body = document.createElement("div");
    body.className = "card-checklist-body";
    const label = document.createElement("button");
    label.type = "button";
    label.className = `card-checklist-label${isSkipped ? " is-skipped" : isDone ? " is-done" : ""}`;
    label.dataset.taskId = task.id;
    appendBreakableText(label, cleanTitle);
    label.addEventListener("click", () => openTaskPanel(task.id));
    body.append(label);

    // One muted line under the title: why it is skipped or what it waits
    // for. It never widens the row; the full text is in its title.
    const noteText = isSkipped
      ? task.skipReason || "Not applicable"
      : isWaiting && task.waitingFor ? task.waitingFor : "";
    if (isSkipped || isWaiting) {
      const note = document.createElement("small");
      note.className = `card-checklist-note${isSkipped ? " card-checklist-skipped" : ""}`;
      const kind = document.createElement("span");
      kind.className = "card-checklist-note-kind";
      kind.textContent = isSkipped ? "Skipped" : "Waiting";
      note.append(kind);
      if (noteText) note.append(document.createTextNode(` · ${noteText}`));
      note.title = `${kind.textContent}${noteText ? `: ${noteText}` : ""}`;
      body.append(note);
    }



    body.append(...renderChecklistLinkedCard(task));

    // Unlock condition: name the blocking steps and how to free this checkbox.
    // "after A" alone was opaque when the top step looked done but dependents stayed grey.
    if (isBlocked) {
      const after = document.createElement("small");
      after.className = "card-checklist-after";
      after.id = `card-checklist-after-${task.id}`;
      const unlock = blockedBy || afterText(blocking);
      after.title = unlock;
      const kind = document.createElement("span");
      kind.className = "card-checklist-after-kind";
      kind.textContent = "Blocked until you complete or skip";
      after.append(kind);
      after.append(" ");
      blocking.forEach((entry, index) => {
        if (index > 0) after.append(index === blocking.length - 1 ? " and " : ", ");
        const entryTitle = taskTitleParts(entry.description || "", []).title;
        if (entry.status === "missing") {
          after.append(entryTitle);
          return;
        }
        const link = document.createElement("a");
        link.className = "card-checklist-after-link";
        link.href = `/cards?cardId=${encodeURIComponent(cardId)}&taskId=${encodeURIComponent(entry.id)}`;
        link.textContent = entryTitle;
        link.title = `Open to complete or skip · currently ${prerequisiteStatusLabel?.(entry.status) || entry.status || "open"}`;
        link.addEventListener("click", (event) => {
          if (event.metaKey || event.ctrlKey || event.shiftKey) return;
          event.preventDefault();
          openTaskPanel(entry.id);
        });
        after.append(link);
      });
      body.append(after);
      if (control.tagName === "INPUT") control.setAttribute("aria-describedby", after.id);
    }

    // Required-vs-optional from the Template config, in the row's voice.
    if (!isDone && !isWaiting) appendChecklistOptionality(body, task);

    if (canInlineCompleteWithLink) {
      const promptKey = `${cardId}\u0000${task.id}`;
      const isEditingLink = openTaskLinkPrompts.has(promptKey);
      if (isEditingLink) {
        const editor = document.createElement("div");
        editor.className = "card-checklist-link-editor";
        const input = document.createElement("input");
        input.type = "url";
        input.className = "dk-input card-checklist-link-input";
        input.placeholder = `${task.requiredLinkName} URL (https://…)`;
        input.setAttribute("aria-label", `${task.requiredLinkName} link`);
        input.dataset.cardDraftKey = `task-link:${task.id}`;
        input.disabled = mutationBusy;
        const submit = document.createElement("button");
        submit.type = "button";
        submit.className = "dk-button dk-button--primary dk-button--sm card-checklist-link-save";
        submit.textContent = "Complete";
        submit.disabled = mutationBusy;
        const cancel = document.createElement("button");
        cancel.type = "button";
        cancel.className = "dk-button dk-button--sm card-checklist-link-cancel";
        cancel.textContent = "Cancel";
        const commit = async () => {
          const nextUrl = input.value.trim();
          if (!nextUrl) {
            input.focus();
            return;
          }
          openTaskLinkPrompts.delete(promptKey);
          await updateTaskStatus(task.id, "done", task.version, { link: nextUrl });
        };
        submit.addEventListener("click", commit);
        cancel.addEventListener("click", () => {
          openTaskLinkPrompts.delete(promptKey);
          renderCardPanel({ preserveDrafts: true });
        });
        input.addEventListener("keydown", (event) => {
          if (event.key === "Enter") {
            event.preventDefault();
            commit();
          } else if (event.key === "Escape") {
            event.preventDefault();
            event.stopPropagation();
            openTaskLinkPrompts.delete(promptKey);
            renderCardPanel({ preserveDrafts: true });
          }
        });
        editor.append(input, submit, cancel);
        body.append(editor);
      } else if (task.requiredLinkName !== "Completion proof") {
        const trigger = document.createElement("button");
        trigger.type = "button";
        trigger.className = "card-checklist-link-trigger";
        trigger.disabled = mutationBusy;
        trigger.textContent = `+ Provide ${task.requiredLinkName}`;
        trigger.addEventListener("click", () => {
          openTaskLinkPrompts.add(promptKey);
          renderCardPanel({ preserveDrafts: true });
          const input = cardPanelBody.querySelector(
            `[data-card-draft-key="task-link:${task.id}"]`,
          );
          input?.focus?.();
        });
        body.append(trigger);
      }
    } else if (!isDone && !isBlocked && !isWaiting && (missingFile || missingProof.length > 0)) {
      const flags = document.createElement("div");
      flags.className = "card-checklist-flags";
      const missing = [];
      if (missingLink && task.requiredLinkName !== "Completion proof") {
        missing.push(`Needs ${task.requiredLinkName}`);
      }
      if (missingFile) missing.push("Needs file");
      for (const entry of missingProof) {
        if (entry === "external status" || entry.endsWith("(external status)")) missing.push("Needs external status");
        else if (entry === "comment" || entry.endsWith("(comment)")) missing.push("Needs comment");
        else if (entry === "proof link" || entry.endsWith("(link)")) missing.push("Needs proof link");
        else missing.push(`Needs ${entry}`);
      }
      if (missing.length > 0) {
        const badge = document.createElement("span");
        badge.className = "card-checklist-evidence workflow-card-flag";
        badge.textContent = missing.join(" · ");
        flags.append(badge);
        body.append(flags);
      }
    }

    const dateMeta = document.createElement("small");
    dateMeta.className = "card-checklist-date";
    const taskDateValue = String(task.date || "").slice(0, 10);
    // A task still waiting on a prerequisite is not late yet: its
    // prerequisite is, and that row carries the colour.
    const isOverdue = !isDone && !isWaiting && !isBlocked && taskDateValue && taskDateValue < today;
    if (taskDateValue) {
      const dateChip = document.createElement("span");
      dateChip.className = `card-checklist-day${isOverdue ? " is-overdue" : ""}`;
      dateChip.textContent = formatCardAnchorLabel(taskDateValue, today);
      if (isOverdue) dateChip.title = `Overdue since ${taskDateValue}`;
      dateMeta.append(dateChip);
    }

    // Every row keeps an owner slot so avatars line up in one column.
    const owner = document.createElement("span");
    owner.className = "card-checklist-owner";
    const person = memberName(task.assigneeId);
    if (person) {
      const avatar = document.createElement("span");
      avatar.className = "dk-avatar dk-avatar--sm";
      avatar.textContent = person.slice(0, 1).toUpperCase();
      avatar.title = person;
      owner.append(avatar);
    }

    row.classList.toggle("is-skipped", isSkipped);
    row.classList.toggle("is-done", isDone && !isSkipped);
    row.classList.toggle("is-blocked", isBlocked);
    row.dataset.taskId = task.id;
    // Hovering a waiting row tints the rows it waits on.
    if (isBlocked) {
      const ids = new Set(blocking.map((entry) => entry.id));
      const linked = () => [...(row.parentElement?.children || [])]
        .filter((other) => ids.has(other.dataset?.taskId));
      const tint = (on) => { for (const other of linked()) other.classList.toggle("is-linked", on); };
      row.addEventListener("mouseenter", () => tint(true));
      row.addEventListener("mouseleave", () => tint(false));
    }
    row.append(control, body, dateMeta, owner);
    return row;
  }

  return function renderCardChecklist(card, tasks, progress, today) {
    if (!tasks.length) return null;
    const checklistSection = document.createElement("div");
    checklistSection.className =
      "task-history workflow-detail-section workflow-checklist-section";
    const checklistHeader = document.createElement("div");
    checklistHeader.className = "card-checklist-header";
    const checklistLabel = document.createElement("div");
    checklistLabel.className = "task-history-label";
    checklistLabel.textContent = "Tasks";
    checklistHeader.append(checklistLabel);
    if (progress.total > 0 && progress.percent > 0) {
      const percent = document.createElement("span");
      percent.className = "card-checklist-percent";
      percent.textContent = `${progress.percent}%`;
      percent.title = "Done and skipped Tasks count as resolved";
      checklistHeader.append(percent);
    }
    checklistSection.append(checklistHeader);

    if (progress.total > 0 && progress.percent > 0) {
      const bar = document.createElement("div");
      bar.className = `ops-progress${progress.percent >= 100 ? " is-complete" : ""}`;
      bar.setAttribute("role", "progressbar");
      bar.setAttribute("aria-label", progress.label);
      bar.setAttribute("aria-valuemin", "0");
      bar.setAttribute("aria-valuemax", "100");
      bar.setAttribute("aria-valuenow", String(progress.percent));
      const fill = document.createElement("i");
      fill.style.width = `${progress.percent}%`;
      bar.append(fill);
      checklistSection.append(bar);
    }

    const list = document.createElement("div");
    list.className = "task-history-list";
    // Template order is the reading order: open and completed rows stay
    // where the Template put them, and the completed ones fold behind an
    // expander instead of sinking to the end. Only Waiting keeps its own
    // titled group, at the bottom.
    const ordered = sortCardChecklistTasks(tasks, today);
    const mainTasks = ordered.filter((task) => !isWaitingOrFollowUpTask(task));
    const waitingTasks = ordered.filter((task) => isWaitingOrFollowUpTask(task));
    const doneMain = mainTasks.filter((task) => isResolvedWorkTask(task));
    // Completed shows when there is nothing open to do; otherwise it hides
    // behind the toggle until the operator asks for it. Reopening a Task
    // from the open section repaints the list, so the counts stay honest.
    const completedOpen = completedVisibility.has(card.id)
      ? completedVisibility.get(card.id)
      : doneMain.length === mainTasks.length;
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "quiet-button card-checklist-completed-toggle";
    toggle.setAttribute("aria-expanded", String(completedOpen));
    toggle.setAttribute(
      "aria-label",
      completedOpen
        ? `Hide ${doneMain.length} completed tasks`
        : `Show ${doneMain.length} completed tasks`,
    );
    toggle.textContent = completedOpen
      ? "Hide completed"
      : `Show ${doneMain.length} completed`;
    toggle.addEventListener("click", () => {
      const restoreFocus = toggle === document.activeElement;
      completedVisibility.set(card.id, !completedOpen);
      renderCardPanel({ preserveDrafts: true });
      if (restoreFocus) {
        cardPanelBody.querySelector(".card-checklist-completed-toggle")?.focus();
      }
    });
    // One pass in template order: open rows paint in place, completed rows
    // paint only while the toggle is open, the toggle itself sitting where
    // the first completed row would be.
    let completedTogglePlaced = false;
    for (const task of mainTasks) {
      if (!isResolvedWorkTask(task)) {
        list.append(renderCardChecklistItem(task, card.id, today));
        continue;
      }
      if (!completedTogglePlaced) {
        list.append(toggle);
        completedTogglePlaced = true;
      }
      if (completedOpen)
        list.append(renderCardChecklistItem(task, card.id, today));
    }
    if (waitingTasks.length > 0) {
      const groupTitle = document.createElement("div");
      groupTitle.className = "card-task-group-title";
      groupTitle.textContent = `Waiting / follow-up (${waitingTasks.length})`;
      list.append(groupTitle);
      for (const task of waitingTasks)
        list.append(renderCardChecklistItem(task, card.id, today));
    }
    checklistSection.append(list);
    return checklistSection;
  };
}
