export function createPageHeader({
  title, subtitle = "", actions = [], className = "", titleId = "",
  documentRef = document,
}) {
  const header = documentRef.createElement("header");
  header.className = `dk-page-header${className ? ` ${className}` : ""}`;
  const copy = documentRef.createElement("div");
  copy.className = "dk-page-header__main";
  const heading = documentRef.createElement("h1");
  heading.className = "dk-page-header__title";
  heading.textContent = title;
  if (titleId) heading.id = titleId;
  copy.append(heading);
  if (subtitle) {
    const description = documentRef.createElement("p");
    description.className = "dk-page-header__subtitle";
    description.textContent = subtitle;
    copy.append(description);
  }
  header.append(copy);
  if (actions.length > 0) {
    const controls = documentRef.createElement("div");
    controls.className = "dk-page-header__actions";
    controls.append(...actions);
    header.append(controls);
  }
  return header;
}
