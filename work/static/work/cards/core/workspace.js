import { formatDayLabel } from './dates.js';
import { taskIsBlocked } from './task-dependencies.js';
import { cardLinkUrlForTask, hasTaskFileEvidence, taskProofState } from './task-proof.js';

export function tasksSectionTitle(section, archiveVisible = false) {
  // Bare human page titles: the sidebar already says "Tasks", so the H1 and
  // the toolbar that mirrors it name only the page.
  const titles = {
    queue: "Work Queue",
    workflows: archiveVisible ? "Card archive" : "Cards",
    templates: "Templates",
    recurring: "Recurring",
  };
  return titles[section] || "Work Queue";
}

export const CARD_BOARD_COLUMNS = Object.freeze([
  Object.freeze({ stage: "preparation", label: "Preparation" }),
  Object.freeze({ stage: "announced", label: "Announced" }),
  Object.freeze({ stage: "after-event", label: "After event" }),
]);

export function parseIsoDateValue(value) {
  if (!value) return null;
  const match = String(value).match(/^(\d{4})-(\d{2})-(\d{2})/);
  if (!match) return null;
  const [year, month, day] = match.slice(1).map(Number);
  const date = new Date(
    Date.UTC(year, month - 1, day),
  );
  const validCalendarDate =
    !Number.isNaN(date.getTime()) &&
    date.getUTCFullYear() === year &&
    date.getUTCMonth() === month - 1 &&
    date.getUTCDate() === day;
  return validCalendarDate ? date : null;
}

export function toIsoDate(date) {
  const year = date.getUTCFullYear();
  const month = String(date.getUTCMonth() + 1).padStart(2, "0");
  const day = String(date.getUTCDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

const BERLIN_TIME_ZONE = "Europe/Berlin";

const BERLIN_DATE_PARTS_FORMATTER = new Intl.DateTimeFormat("en-CA", {
  timeZone: BERLIN_TIME_ZONE,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
});

const ISO_INSTANT_PATTERN =
  /^\d{4}-\d{2}-\d{2}T[^\s]+(?:Z|[+-]\d{2}:?\d{2})$/u;

export function berlinIsoDate(instant) {
  let date;
  if (instant instanceof Date) {
    date = instant;
  } else if (
    typeof instant === "number"
    || (typeof instant === "string" && ISO_INSTANT_PATTERN.test(instant))
  ) {
    date = new Date(instant);
  } else {
    return "";
  }

  if (Number.isNaN(date.getTime())) return "";
  const parts = Object.fromEntries(
    BERLIN_DATE_PARTS_FORMATTER.formatToParts(date).map(
      ({ type, value }) => [type, value],
    ),
  );
  const isoDate = `${parts.year}-${parts.month}-${parts.day}`;
  return /^\d{4}-\d{2}-\d{2}$/u.test(isoDate) ? isoDate : "";
}

export function todayIsoDate(instant = new Date()) {
  return berlinIsoDate(instant);
}

export function addDaysIso(isoDate, days) {
  const date = parseIsoDateValue(isoDate);
  if (!date) return "";
  date.setUTCDate(date.getUTCDate() + days);
  return toIsoDate(date);
}

export function compareIsoDate(a, b) {
  const left = String(a || "");
  const right = String(b || "");
  if (!left && !right) return 0;
  if (!left) return 1;
  if (!right) return -1;
  return left.localeCompare(right);
}

export function isBeforeIsoDate(a, b) {
  if (!a || !b) return false;
  return String(a).slice(0, 10) < String(b).slice(0, 10);
}

export function isoDayDistance(value, today) {
  const target = parseIsoDateValue(value);
  const origin = parseIsoDateValue(today);
  if (!target || !origin) return 0;
  return Math.round((target.getTime() - origin.getTime()) / 86400000);
}
export function formatShortDate(value) {
  const date = parseIsoDateValue(value);
  if (!date) return value || "";
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "UTC",
    day: "numeric",
    month: "short",
  }).format(date);
}

export function formatTaskDateMeta(value, today) {
  const date = String(value || "").slice(0, 10);
  if (!date) return "";
  if (date === today) return "Today";
  if (date === addDaysIso(today, -1)) return "Yesterday";
  if (date === addDaysIso(today, 1)) return "Tomorrow";
  // Every surface shows human dates; the ISO input never leaks through.
  return formatDayLabel(date, today);
}

export function formatCardAnchorLabel(value, today = todayIsoDate()) {
  return formatTaskDateMeta(value, today);
}

export function cardAnchorTone(value, today = todayIsoDate()) {
  const date = String(value || "").slice(0, 10);
  if (!date) return "";
  if (date === today) return "today";
  return isBeforeIsoDate(date, today) ? "past" : "upcoming";
}

export function tasksFromWorkPayload(payload) {
  if (Array.isArray(payload)) return payload.filter(isCanonicalWorkTask);
  if (!payload || typeof payload !== "object") return [];
  if (Array.isArray(payload.tasks)) return payload.tasks.filter(isCanonicalWorkTask);
  if (Array.isArray(payload.items)) return payload.items.filter(isCanonicalWorkTask);
  return [];
}

const CANONICAL_TASK_STATUSES = new Set(["todo", "waiting", "done", "skipped"]);

export function isCanonicalWorkTask(task) {
  return Boolean(
    task &&
      typeof task === "object" &&
      Number.isInteger(task.version) &&
      task.version >= 1 &&
      Array.isArray(task.taskHistory) &&
      CANONICAL_TASK_STATUSES.has(task.status),
  );
}

export function dedupeWorkTasks(tasks) {
  const seen = new Set();
  const output = [];
  for (const task of tasksFromWorkPayload(tasks)) {
    if (!task || typeof task !== "object") continue;
    const key =
      task.id ||
      `${task.description || task.title || ""}:${task.date || ""}:${task.cardId || ""}`;
    if (seen.has(key)) continue;
    seen.add(key);
    output.push(task);
  }
  return output;
}

export function workTaskTitle(task) {
  const title =
    task.description || task.title || task.name || task.id || "Untitled task";
  return typeof title === "string" ? title : String(title);
}

export function cleanCardTitle(raw) {
  if (typeof raw !== "string") return "";
  const tagMatch = raw.match(/^(?:[\p{Extended_Pictographic}\u2699\u26a1\ufe0f\u200d]+\s*)?\[([^\]]+)\]\s*/u);
  if (!tagMatch) return raw;
  let rest = raw.slice(tagMatch[0].length);
  rest = rest.replace(/\(\s*(\d{1,2})\s*([A-Za-z]{3,9}|\d{1,2})\s*(20\d{2})\s*\)/g, "");
  rest = rest.replace(/\b(20\d{2})-([A-Za-z]{3,9}|\d{1,2})-(\d{1,2})\b/g, "");
  const lastDash = rest.lastIndexOf(" - ");
  if (lastDash > 0) rest = rest.slice(0, lastDash);
  const gluedDash = rest.match(/^(.*)-([A-ZÀ-Þ][^-]* [^-]*)$/u);
  if (gluedDash) rest = gluedDash[1];
  const issueMatch = rest.match(/#\s*\d+\b/);
  if (issueMatch) {
    const withoutIssue = rest.slice(0, issueMatch.index) + rest.slice(issueMatch.index + issueMatch[0].length);
    if (withoutIssue.replace(/^[-–:;\s]+|[-–:;\s]+$/g, "").trim()) {
      rest = withoutIssue;
    }
  }
  rest = rest.replace(/\(\s*\)/g, "").replace(/\s{2,}/g, " ").replace(/^[-–:;\s]+|[-–:;\s]+$/g, "").trim();
  return rest || raw;
}

export function workCardTitle(card) {
  if (!card || typeof card !== "object") return "Untitled card";
  const raw = card.title || card.name || card.id || "Untitled card";
  return cleanCardTitle(raw);
}

export function workCardSubtitle(card) {
  if (!card || typeof card !== "object") return "";
  const people = Array.isArray(card.people)
    ? card.people.filter((name) => typeof name === "string" && name.trim().length > 0)
    : [];
  if (people.length > 0) return people.join(", ");
  const raw = String(card.title || card.name || "");
  const tagMatch = raw.match(/^(?:[\p{Extended_Pictographic}\u2699\u26a1\ufe0f\u200d]+\s*)?\[([^\]]+)\]\s*/u);
  if (tagMatch) {
    const lastDash = raw.lastIndexOf(" - ");
    if (lastDash > 0) {
      const tail = raw.slice(lastDash + 3).trim();
      if (tail && !/^\d{4}/.test(tail)) return tail;
    }
    const gluedDash = raw.match(/-([A-ZÀ-Þ][^-]* [^-]*)$/u);
    if (gluedDash) return gluedDash[1].trim();
  }
  return "";
}

export function workCardIssueNumber(card) {
  if (!card || typeof card !== "object") return "";
  if (card.issueNumber !== undefined && card.issueNumber !== null) {
    const raw = String(card.issueNumber).trim();
    if (raw) return raw.replace(/^/, "");
  }
  const raw = String(card.title || card.name || "");
  const match = raw.match(/#\s*(\d+)\b/);
  return match ? match[1] : "";
}

export function taskDate(task) {
  if (!task || !task.date) return "";
  return String(task.date).slice(0, 10);
}

export function isOpenWorkTask(task) {
  return isCanonicalWorkTask(task) && (task.status === "todo" || task.status === "waiting");
}

/** Done or skipped: the Task needs no more work, and its Card counts it resolved. */
export function isResolvedWorkTask(task) {
  return task?.status === "done" || task?.status === "skipped";
}

export function isTaskDueToday(task, today) {
  return isOpenWorkTask(task) && !hasTaskFollowUp(task) && !isTaskDeferred(task, today) && taskDate(task) === today;
}

export function isTaskOverdue(task, today) {
  const date = taskDate(task);
  return isOpenWorkTask(task) && !hasTaskFollowUp(task) && !isTaskDeferred(task, today) && Boolean(date) && isBeforeIsoDate(date, today);
}

export function isWaitingOrFollowUpTask(task) {
  if (!isOpenWorkTask(task)) return false;
  return (
    task.status === "waiting" || Boolean(task.waitingFor) || Boolean(task.followUpAt)
  );
}

export function isFollowUpDueTask(task, today = todayIsoDate()) {
  if (!isWaitingOrFollowUpTask(task) || isTaskDeferred(task, today)) return false;
  const followUpAt = String(task.followUpAt || "").slice(0, 10);
  return Boolean(followUpAt) && !isBeforeIsoDate(today, followUpAt);
}

export function isActiveWorkCard(card) {
  if (!card || typeof card !== "object") return false;
  return (
    Number.isInteger(card.version) && card.version >= 1 &&
    Number.isInteger(card.taskCount) && card.taskCount >= 0 &&
    Number.isInteger(card.openTaskCount) && card.openTaskCount >= 0 &&
    card.openTaskCount <= card.taskCount &&
    (card.taskCount === 0 || card.openTaskCount > 0) &&
    card.status === "active" &&
    ["preparation", "announced", "after-event"].includes(card.stage) &&
    card.completedAt === undefined &&
    card.completedBy === undefined &&
    card.activeStageBeforeCompletion === undefined
  );
}

export function isArchivedWorkCard(card) {
  if (!card || typeof card !== "object") return false;
  return (
    Number.isInteger(card.version) && card.version >= 1 &&
    Number.isInteger(card.taskCount) && card.taskCount > 0 &&
    card.openTaskCount === 0 &&
    card.status === "archived" &&
    card.stage === "done" &&
    typeof card.completedAt === "string" && card.completedAt.length > 0 &&
    typeof card.completedBy === "string" && card.completedBy.length > 0 &&
    ["preparation", "announced", "after-event"].includes(card.activeStageBeforeCompletion)
  );
}

export function isParkedWorkCard(card) {
  if (!card || typeof card !== "object") return false;
  return (
    Number.isInteger(card.version) && card.version >= 1 &&
    Number.isInteger(card.taskCount) && card.taskCount >= 0 &&
    Number.isInteger(card.openTaskCount) && card.openTaskCount >= 0 &&
    card.openTaskCount <= card.taskCount &&
    card.status === "parked" &&
    ["preparation", "announced", "after-event"].includes(card.stage) &&
    card.completedAt === undefined &&
    card.completedBy === undefined &&
    card.activeStageBeforeCompletion === undefined
  );
}

export function partitionCardsByArchive(cards) {
  const active = [];
  const archived = [];
  const parked = [];
  for (const card of cards || []) {
    if (isArchivedWorkCard(card)) archived.push(card);
    else if (isParkedWorkCard(card)) parked.push(card);
    else if (isActiveWorkCard(card)) active.push(card);
  }
  return { active, archived, parked };
}

export function compareCardItemsByAnchor(left, right) {
  return (
    compareIsoDate(left?.anchorDate, right?.anchorDate) ||
    String(left?.title || "").localeCompare(String(right?.title || ""))
  );
}

export function formatCardMonthLabel(value) {
  const date = parseIsoDateValue(value);
  if (!date) return "No date";
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: "UTC",
    month: "long",
    year: "numeric",
  }).format(date);
}

export function groupCardItemsByMonth(items, dateKey = "completedAt") {
  const ordered = [...(items || [])].sort((left, right) => {
    const leftDate = String(left?.[dateKey] || "");
    const rightDate = String(right?.[dateKey] || "");
    if (leftDate !== rightDate) {
      // Newest first, undated last.
      if (!leftDate) return 1;
      if (!rightDate) return -1;
      return rightDate.localeCompare(leftDate);
    }
    return String(left?.title || "").localeCompare(String(right?.title || ""));
  });
  const groups = [];
  for (const item of ordered) {
    const key = String(item?.[dateKey] || "").slice(0, 7) || "undated";
    const last = groups.at(-1);
    if (last && last.key === key) last.items.push(item);
    else
      groups.push({
        key,
        label: formatCardMonthLabel(item?.[dateKey]),
        items: [item],
      });
  }
  return groups;
}

export function groupCardItemsByStage(items, stageLabels = {}) {
  return CARD_BOARD_COLUMNS.map(({ stage, label }) => ({
    stage,
    label: stageLabels[stage] || label,
    items: (items || [])
      .filter(
        (item) => String(item.stage || "preparation").toLowerCase() === stage,
      )
      .sort(compareCardItemsByAnchor),
  }));
}

export function cardsHeaderViewModel({
  archiveVisible,
  activeCount,
  archivedCount,
  parkedCount = 0,
}) {
  const parked = Number(parkedCount) || 0;
  const archiveSummary = parked > 0
    ? `${countLabel(archivedCount, "done card")} · ${countLabel(parked, "parked card")} · completed work remains available`
    : `${countLabel(archivedCount, "done card")} · completed work remains available`;
  return {
    title: tasksSectionTitle("workflows", archiveVisible),
    eyebrow: "Task board",
    summary: archiveVisible
      ? archiveSummary
      : countLabel(activeCount, "active card"),
    archiveAction: archiveVisible
      ? "Back to board"
      : `Archive (${archivedCount + parked})`,
    archiveRoute: archiveVisible ? "/cards" : "/cards/archive",
    createVisible: !archiveVisible,
  };
}

export function missingCardLinks(card) {
  if (!Array.isArray(card?.cardLinks)) return [];
  return card.cardLinks.filter((link) => link && typeof link === "object" && !String(link.url || "").trim());
}

export function summarizeCardProgress(card, tasks, today) {
  const taskList = dedupeWorkTasks(tasks);
  const total = taskList.length;
  const done = taskList.filter(isResolvedWorkTask).length;
  const open = taskList.filter(isOpenWorkTask).length;
  const overdue = taskList.filter((task) => isTaskOverdue(task, today)).length;
  const waiting = taskList.filter(isWaitingOrFollowUpTask).length;
  const missingLinks =
    taskList.filter((task) => isOpenWorkTask(task) && task.requiredLinkName && !cardLinkUrlForTask(card, task)).length +
    missingCardLinks(card).length;
  const missingFiles = taskList.filter((task) => isOpenWorkTask(task) && task.requiresFile && !hasTaskFileEvidence(task)).length;
  const missingProof =
    taskList.filter((task) => isOpenWorkTask(task) && !taskProofState(task, card).ok).length + missingCardLinks(card).length;
  const nextDueTask = nextDueOpenTask(taskList, today);
  let risk = "low";
  if (overdue > 0) risk = "high";
  else if (waiting > 0 || missingProof > 0 || (open > 0 && card.anchorDate && isBeforeIsoDate(card.anchorDate, today))) {
    risk = "medium";
  }
  const percent = total > 0 ? Math.round((done / total) * 100) : 0;
  const parts = total > 0 ? [`${done}/${total} tasks`] : ["No tasks loaded"];
  if (overdue > 0) parts.push(`${overdue} overdue`);
  if (waiting > 0) parts.push(`${waiting} waiting`);
  if (missingLinks > 0) parts.push(`${missingLinks} missing link${missingLinks === 1 ? "" : "s"}`);
  if (missingFiles > 0) parts.push(`${missingFiles} missing file${missingFiles === 1 ? "" : "s"}`);
  if (missingProof > 0) parts.push(`${missingProof} missing proof`);
  return {
    total, done, open, overdue, waiting, missingLinks, missingFiles, missingProof, nextDueTask, percent, risk,
    label: parts.join(" - "),
  };
}

export function nextDueOpenTask(tasks, today) {
  // "Next" is never a task still blocked by a prerequisite.
  const openTasks = dedupeWorkTasks(tasks).filter((task, _, all) => isOpenWorkTask(task) && !taskIsBlocked(task, all));
  openTasks.sort((left, right) => {
    const byDate = compareIsoDate(taskDate(left) || left.followUpAt || today, taskDate(right) || right.followUpAt || today);
    return byDate !== 0 ? byDate : workTaskTitle(left).localeCompare(workTaskTitle(right));
  });
  return openTasks[0] || null;
}


// OpsWorkbox displays cards in the same lanes and runs them in the current workspace.
export function countLabel(count, singular, plural = `${singular}s`) {
  return `${count} ${count === 1 ? singular : plural}`;
}

function hasTaskFollowUp(task) {
  return Boolean(task?.followUpAt);
}

function isTaskDeferred(task, today) {
  return Boolean(task?.deferredUntil && isBeforeIsoDate(today, task.deferredUntil));
}

export function labelizeWorkValue(value) {
  return String(value || "")
    .replace(/[-_]+/g, " ")
    .replace(/\b\w/g, (character) => character.toUpperCase());
}

export function operationItemFromCard(card, tasks, options = {}) {
  const today = options.today || todayIsoDate();
  const relationshipsComplete = options.cardTasksComplete !== false;
  const progress = relationshipsComplete
    ? summarizeCardProgress(card, tasks, today)
    : null;
  const relationshipLabel = "Task relationships unavailable";
  const summaryParts = [];
  if (card.stage) summaryParts.push((options.stageLabel || labelizeWorkValue)(card.stage));
  if (card.anchorDate) {
    summaryParts.push(
      `Anchor ${formatTaskDateMeta(card.anchorDate, today)}`,
    );
  }
  if (progress?.nextDueTask) {
    const nextDate = taskDate(progress.nextDueTask);
    const timing = nextDate
      ? ` (${formatTaskDateMeta(nextDate, today)})`
      : "";
    summaryParts.push(
      `Next: ${workTaskTitle(progress.nextDueTask)}${timing}`,
    );
  }
  if (card.description) summaryParts.push(card.description);
  const anchorDate = String(card.anchorDate || "").slice(0, 10);
  return {
    title: workCardTitle(card),
    subtitle: workCardSubtitle(card),
    issueNumber: workCardIssueNumber(card),
    stage: card.stage || "",
    summary: summaryParts.join(" - "),
    meta: progress ? progress.label : relationshipLabel,
    cardId: card.id,
    templateId: String(card.templateId || ""),
    anchorDate,
    completedAt: card.completedAt || "",
    anchorLabel: formatCardAnchorLabel(anchorDate, today),
    anchorTone: cardAnchorTone(anchorDate, today),
    taskRelationshipsComplete: relationshipsComplete,
    progress,
    risk: progress?.risk ?? "",
  };
}
