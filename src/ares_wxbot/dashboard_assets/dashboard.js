"use strict";

const toggle = document.querySelector("#refresh");
toggle.closest("label").hidden = false;

async function refreshDashboard() {
  if (!toggle.checked || document.hidden) {
    return;
  }
  try {
    const response = await fetch(window.location.href, { cache: "no-store" });
    if (!response.ok) {
      throw new Error("Dashboard fetch failed");
    }
    const updated = new DOMParser().parseFromString(await response.text(), "text/html");
    const source = document.querySelector("#source");
    source.replaceWith(updated.querySelector("#source"));
    const products = document.querySelector("#products");
    const next = updated.querySelector("#products");
    const open = [...products.querySelectorAll("details[open]")];
    for (const message of open) {
      const replacement = next.querySelector("#" + CSS.escape(message.id));
      if (replacement) {
        replacement.open = true;
      }
    }
    const focused = products.contains(document.activeElement) ? document.activeElement : null;
    const focusedMessage = focused?.closest("details");
    products.replaceWith(next);
    if (focusedMessage) {
      const element = focused.matches("a") ? " a" : " summary";
      const replacement = next.querySelector("#" + CSS.escape(focusedMessage.id) + element);
      (replacement ?? document.querySelector("#manual-refresh")).focus({ preventScroll: true });
    }
  } catch {
    const source = document.querySelector("#source");
    source.classList.add("unavailable");
    source.querySelector("h2 span").textContent = "Refresh failed";
    source.querySelector("p").textContent = "The page could not refresh. Product and feed times below are from the last displayed view.";
  }
}

window.setInterval(refreshDashboard, 30_000);
