import { bindCodeInput, describeUserCodeError, normalizeUserCode } from "./dakit/device-code.js";

document.querySelector("#card-title")?.focus({ preventScroll: true });

const currentUrl = new URL(location.href);
if (currentUrl.searchParams.has("code")) {
  currentUrl.searchParams.delete("code");
  history.replaceState(null, "", currentUrl);
}

const enter = document.querySelector("#device-enter");
if (enter) {
  const input = enter.querySelector("#device-code");
  const button = enter.querySelector("button");
  const error = enter.querySelector("#device-code-error");
  input.addEventListener("dk-code-change", ({ detail }) => {
    button.disabled = !detail.ok;
    const message = ["too_long", "invalid_char"].includes(detail.error)
      ? describeUserCodeError(detail)
      : "";
    error.textContent = message;
    error.hidden = !message;
    input.setAttribute("aria-invalid", String(Boolean(message)));
  });
  bindCodeInput(input);
  button.disabled = !normalizeUserCode(input.value).ok;
  enter.addEventListener("submit", () => {
    button.disabled = true;
    button.textContent = "Checking…";
    button.setAttribute("aria-busy", "true");
  });
}

const review = document.querySelector("#device-review");
if (review) {
  const approve = review.querySelector('[value="approve"]');
  const acknowledge = review.querySelector("#device-acknowledge");
  const countdown = review.querySelector("#device-expiration");
  const deadline = performance.now() + Number(countdown.dataset.seconds) * 1000;
  const announcement = review.querySelector("#device-expiration-alert");
  let deciding = false;

  if (acknowledge) {
    const updateApproval = () => { approve.disabled = !acknowledge.checked; };
    updateApproval();
    acknowledge.addEventListener("change", updateApproval);
  }
  review.addEventListener("submit", (event) => {
    if (deciding || !event.submitter) {
      event.preventDefault();
      return;
    }
    deciding = true;
    const action = document.createElement("input");
    action.type = "hidden";
    action.name = "action";
    action.value = event.submitter.value;
    review.append(action);
    event.submitter.textContent = action.value === "approve" ? "Authorizing…" : "Denying…";
    event.submitter.setAttribute("aria-busy", "true");
    review.querySelectorAll("button").forEach((button) => { button.disabled = true; });
  });
  const tick = () => {
    if (deciding) return;
    const remaining = Math.max(0, Math.ceil((deadline - performance.now()) / 1000));
    const seconds = String(remaining % 60).padStart(2, "0");
    countdown.textContent = Math.floor(remaining / 60) + ":" + seconds;
    if (remaining === 0) {
      location.replace(countdown.dataset.expiredUrl);
    } else {
      if (remaining <= 60 && !announcement.textContent) {
        countdown.classList.add("dk-badge", "dk-badge--warning");
        announcement.textContent = "One minute left to decide.";
      }
      window.setTimeout(tick, 1000);
    }
  };
  tick();
}
