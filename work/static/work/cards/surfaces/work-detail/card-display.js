export function humanLinkName(name) {
  if (!name || !/^https?:\/\//i.test(name)) return name;
  try {
    const url = new URL(name);
    const domain = url.hostname.replace(/^www\./, "");
    const path = url.pathname.replace(/\/$/, "");
    if (!path || path === "") return domain;
    if (domain.includes("google.com") && path.includes("/document/")) {
      return `Google doc (${domain})`;
    }
    if (domain.includes("luma.com")) {
      return `Luma event (${domain}${path})`;
    }
    if (domain.includes("meetup.com")) {
      return `Meetup event (${domain})`;
    }
    if (domain.includes("linkedin.com")) {
      return `LinkedIn (${domain}${path})`;
    }
    return `${domain}${path.length > 28 ? path.slice(0, 25) + "…" : path}`;
  } catch {
    return name;
  }
}
