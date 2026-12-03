// From DataOps frontend/src/surfaces/knowledge/process-docs.js (a747fdb9).
const documentList = document.getElementById("sop-tree");
const scope = document.getElementById("sop-move-form");
const notice = document.getElementById("sop-tree-feedback");
const documents = JSON.parse(document.getElementById("sop-documents").textContent);
const expandedDocIds = new Set();

function basename(path) {
  return path.replace(/\/$/, "").split("/").at(-1);
}

function catalogMeta(doc) {
  return doc.parent_id ? "" : "SOP";
}

function createSubpageForDoc(doc) {
  location.assign(`${scope.dataset.newUrl}?parent=${encodeURIComponent(doc.id)}`);
}

function openMoveDialogForDoc(doc) {
  location.assign(`${doc.path}edit/#id_parent`);
}

function renderCatalog() {
  const roots = buildTree(documents);
  documentList.replaceChildren(...roots.map((root) => renderTreeNode(root)));
}

async function moveDocToParent(docPath, newParent) {
  try {
    const response = await fetch(scope.dataset.moveUrl, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        "X-CSRFToken": scope.elements.csrfmiddlewaretoken.value,
        "X-OpsWorkbox-Company": scope.dataset.workspace,
      },
      body: JSON.stringify({ path: docPath, new_parent: newParent }),
    });
    const data = await response.json();
    if (!response.ok) throw new Error(data.error);
    const changed = documents.find((doc) => doc.path === docPath);
    const oldPath = changed.path;
    changed.parent_id = data.page.parent;
    for (const doc of documents) {
      if (doc.path.startsWith(oldPath)) doc.path = data.page.path + doc.path.slice(oldPath.length);
    }
    expandedDocIds.add(newParent);
    renderCatalog();
  } catch (error) {
    notice.hidden = false;
    notice.textContent = error.message || "Could not move the page.";
  }
}

function buildTree(docs) {
  const byId = new Map();
  const byPath = new Map();
  for (const d of docs) {
    byId.set(d.id, { doc: d, children: [] });
    byPath.set(d.path, d);
  }
  const roots = [];
  for (const d of docs) {
    const node = byId.get(d.id);
    const parentRef = d.parent_id || d.parent || "";
    let parentNode = parentRef ? byId.get(parentRef) : null;
    if (!parentNode && parentRef && byPath.has(parentRef)) {
      const parentDoc = byPath.get(parentRef);
      parentNode = byId.get(parentDoc.id);
    }
    if (parentNode && parentNode.doc.id !== d.id) {
      parentNode.children.push(node);
    } else {
      roots.push(node);
    }
  }
  return roots;
}

function isDescendant(sourceDocId, targetDocId, docs) {
  if (sourceDocId === targetDocId) return true;
  let currId = targetDocId;
  const visited = new Set();
  while (currId && !visited.has(currId)) {
    visited.add(currId);
    const doc = docs.find((d) => d.id === currId);
    if (!doc) break;
    const parentRef = doc.parent_id || doc.parent;
    if (parentRef === sourceDocId) return true;
    const parentDoc = docs.find((d) => d.id === parentRef || d.path === parentRef);
    currId = parentDoc?.id;
  }
  return false;
}

function renderTreeNode(node, depth = 0) {
  const doc = node.doc;
  const hasChildren = node.children.length > 0;
  const isExpanded = expandedDocIds.has(doc.id);

  const nodeContainer = document.createElement("div");
  nodeContainer.className = `ops-docs-tree-node${isExpanded ? " is-expanded" : ""}`;
  nodeContainer.dataset.docId = doc.id;
  nodeContainer.dataset.docPath = doc.path;

  const row = document.createElement("div");
  row.className = "ops-docs-tree-row ops-docs-catalog-row";
  row.style.setProperty("--ops-docs-depth", String(depth));
  row.setAttribute("draggable", "true");

  let childrenContainer = null;

  if (hasChildren) {
    const toggle = document.createElement("button");
    toggle.type = "button";
    toggle.className = "ops-docs-tree-toggle";
    toggle.setAttribute(
      "aria-label",
      `${isExpanded ? "Collapse" : "Expand"} ${doc.title || basename(doc.path)}`,
    );
    toggle.setAttribute("aria-expanded", String(isExpanded));
    toggle.innerHTML =
      '<svg viewBox="0 0 16 16" aria-hidden="true"><path d="m6 4 4 4-4 4"/></svg>';
    toggle.addEventListener("click", (e) => {
      e.stopPropagation();
      const expanded = expandedDocIds.has(doc.id);
      if (expanded) {
        expandedDocIds.delete(doc.id);
        nodeContainer.classList.remove("is-expanded");
        toggle.setAttribute("aria-expanded", "false");
        toggle.setAttribute("aria-label", `Expand ${doc.title}`);
        if (childrenContainer) childrenContainer.hidden = true;
      } else {
        expandedDocIds.add(doc.id);
        nodeContainer.classList.add("is-expanded");
        toggle.setAttribute("aria-expanded", "true");
        toggle.setAttribute("aria-label", `Collapse ${doc.title}`);
        if (childrenContainer) childrenContainer.hidden = false;
      }
    });
    row.append(toggle);
  } else {
    const bullet = document.createElement("span");
    bullet.className = "ops-docs-tree-bullet";
    bullet.innerHTML =
      '<svg viewBox="0 0 16 16" aria-hidden="true"><circle cx="8" cy="8" r="2.5"/></svg>';
    row.append(bullet);
  }

  const main = document.createElement("a");
  main.href = doc.path;
  main.className = "ops-docs-tree-link";
  const title = document.createElement("strong");
  title.textContent = doc.title || basename(doc.path);
  const meta = document.createElement("span");
  meta.textContent = catalogMeta(doc);
  main.append(title, meta);

  const summaryText = String(doc.summary || doc.description || "").trim();
  if (summaryText) {
    const summary = document.createElement("p");
    summary.className = "ops-docs-catalog-summary";
    summary.textContent = summaryText;
    main.append(summary);
  }
  row.append(main);

  const actions = document.createElement("div");
  actions.className = "ops-docs-tree-actions";

  // Fine pointers get two icon buttons revealed on row hover/focus; coarse
  // pointers get one overflow button opening a menu with the same actions.
  const iconButton = (className, label, icon) => {
    const button = document.createElement("button");
    button.type = "button";
    button.className = `dk-icon-button dk-icon-button--sm ${className}`;
    button.title = label;
    button.setAttribute("aria-label", label);
    button.innerHTML = `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" aria-hidden="true">${icon}</svg>`;
    return button;
  };
  const runAddSubpage = () => createSubpageForDoc(doc);
  const runMove = () => openMoveDialogForDoc(doc);

  const addSubBtn = iconButton("ops-docs-tree-btn-subpage", "Add sub-page", '<path d="M12 5v14M5 12h14"/>');
  addSubBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    runAddSubpage();
  });
  const moveBtn = iconButton(
    "ops-docs-tree-btn-move",
    "Move page",
    '<path d="M7 7h12m0 0-3-3m3 3-3 3M17 17H5m0 0 3-3m-3 3 3 3"/>',
  );
  moveBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    runMove();
  });

  const moreBtn = iconButton(
    "ops-docs-tree-more",
    "Page actions",
    '<circle cx="5" cy="12" r="1.2"/><circle cx="12" cy="12" r="1.2"/><circle cx="19" cy="12" r="1.2"/>',
  );
  moreBtn.setAttribute("aria-haspopup", "menu");
  moreBtn.setAttribute("aria-expanded", "false");
  const menu = document.createElement("div");
  menu.className = "dk-menu ops-docs-tree-menu";
  menu.setAttribute("role", "menu");
  menu.setAttribute("aria-label", `Actions for ${doc.title || basename(doc.path)}`);
  menu.hidden = true;
  const closeMenu = ({ restoreFocus = false } = {}) => {
    if (menu.hidden) return;
    menu.hidden = true;
    moreBtn.setAttribute("aria-expanded", "false");
    document.removeEventListener("click", closeOnOutside, true);
    if (restoreFocus) moreBtn.focus();
  };
  function closeOnOutside(event) {
    if (!actions.contains(event.target)) closeMenu();
  }
  const menuActions = [["Move page", runMove]];
  if (depth < 2) menuActions.unshift(["Add sub-page", runAddSubpage]);
  for (const [label, run] of menuActions) {
    const item = document.createElement("button");
    item.type = "button";
    item.className = "dk-menu__item";
    item.setAttribute("role", "menuitem");
    item.textContent = label;
    item.addEventListener("click", (e) => {
      e.stopPropagation();
      closeMenu();
      run();
    });
    menu.append(item);
  }
  moreBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    if (!menu.hidden) return closeMenu({ restoreFocus: true });
    menu.hidden = false;
    moreBtn.setAttribute("aria-expanded", "true");
    document.addEventListener("click", closeOnOutside, true);
    menu.querySelector("button")?.focus();
  });
  menu.addEventListener("keydown", (e) => {
    const items = [...menu.querySelectorAll("button")];
    const at = items.indexOf(document.activeElement);
    if (e.key === "Escape") {
      e.preventDefault();
      closeMenu({ restoreFocus: true });
    } else if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      items[(at + (e.key === "ArrowDown" ? 1 : items.length - 1)) % items.length]?.focus();
    } else if (e.key === "Tab") {
      closeMenu();
    }
  });

  if (depth < 2) actions.append(addSubBtn);
  actions.append(moveBtn, moreBtn, menu);
  row.append(actions);

  row.addEventListener("dragstart", (e) => {
    e.dataTransfer.setData("text/plain", doc.path);
    e.dataTransfer.effectAllowed = "move";
    row.classList.add("is-dragging");
  });

  row.addEventListener("dragend", () => {
    row.classList.remove("is-dragging");
    documentList.querySelectorAll(".ops-docs-tree-row.is-drop-target").forEach((el) => {
      el.classList.remove("is-drop-target");
    });
  });

  row.addEventListener("dragover", (e) => {
    const allDocs = documents;
    const draggedPath = e.dataTransfer.getData("text/plain");
    const draggedDoc = allDocs.find((d) => d.path === draggedPath);
    if (depth >= 2 || (draggedDoc && isDescendant(draggedDoc.id, doc.id, allDocs))) {
      e.dataTransfer.dropEffect = "none";
      return;
    }
    e.preventDefault();
    e.dataTransfer.dropEffect = "move";
    row.classList.add("is-drop-target");
  });

  row.addEventListener("dragleave", () => {
    row.classList.remove("is-drop-target");
  });

  row.addEventListener("drop", async (e) => {
    e.preventDefault();
    row.classList.remove("is-drop-target");
    const draggedPath = e.dataTransfer.getData("text/plain");
    if (!draggedPath || draggedPath === doc.path) return;
    const allDocs = documents;
    const draggedDoc = allDocs.find((d) => d.path === draggedPath);
    if (depth >= 2 || (draggedDoc && isDescendant(draggedDoc.id, doc.id, allDocs))) return;
    await moveDocToParent(draggedPath, doc.id);
  });

  nodeContainer.append(row);

  if (hasChildren) {
    childrenContainer = document.createElement("div");
    childrenContainer.className = "ops-docs-tree-children";
    childrenContainer.hidden = !isExpanded;
    for (const childNode of node.children) {
      childrenContainer.append(renderTreeNode(childNode, depth + 1));
    }
    nodeContainer.append(childrenContainer);
  }

  return nodeContainer;
}


renderCatalog();
