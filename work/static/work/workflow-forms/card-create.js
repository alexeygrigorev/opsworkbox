// Optional group selection follows DataOps quick-card-create.js (a747fdb9).
const form = document.getElementById("workspace-editor");
const templates = JSON.parse(document.getElementById("card-template-data").textContent);
const selectedGroups = JSON.parse(document.getElementById("selected-card-groups").textContent);
const countValues = JSON.parse(document.getElementById("selected-card-counts").textContent);
const options = document.getElementById("card-template-options");
const templateSelect = form.elements.template_id;

function syncTemplate() {
  const selected = templates.find((template) => String(template.id) === templateSelect.value);
  const groups = [
    ...new Set(
      (selected?.taskDefinitions || [])
        .map((definition) => definition?.optionalGroup)
        .filter((group) => typeof group === "string" && group.length > 0),
    ),
  ];

  options.replaceChildren();
  form.elements.title.required = Boolean(selected && !selected.cardTitle);
  const needsEnd = (selected?.taskDefinitions || []).some((definition) => definition.anchor === "end");
  const endDate = form.elements.end_date;
  endDate.required = needsEnd;
  endDate.closest(".dk-field").hidden = !needsEnd;

  for (const group of groups) {
    const label = document.createElement("label");
    label.className = "dk-check";
    const box = document.createElement("input");
    box.name = "optional_group";
    box.type = "checkbox";
    box.value = group;
    box.checked = selectedGroups.includes(group);
    label.append(box, document.createTextNode(group === "sponsored" ? "Sponsored" : `Include ${group} tasks`));
    const row = document.createElement("div");
    row.className = "dk-field";
    row.append(label);
    options.append(row);
  }

  for (const field of selected?.countFields || []) {
    const label = document.createElement("label");
    label.textContent = field.label || field.id;
    const input = document.createElement("input");
    input.type = "number";
    input.className = "dk-input";
    input.name = `count_${field.id}`;
    input.min = field.min;
    input.max = field.max;
    input.value = countValues[field.id] ?? field.default;
    label.append(input);
    const row = document.createElement("div");
    row.className = "dk-field";
    row.append(label);
    options.append(row);
  }

  options.hidden = options.children.length === 0;
}

templateSelect.addEventListener("change", syncTemplate);
syncTemplate();
