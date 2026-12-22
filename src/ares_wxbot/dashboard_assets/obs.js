"use strict";

async function refreshPresentation() {
  try {
    const response = await fetch("/obs", {cache: "no-store", signal: AbortSignal.timeout(5000)});
    if (!response.ok) {
      throw new Error("OBS refresh failed");
    }
    const page = new DOMParser().parseFromString(await response.text(), "text/html");
    document.querySelector("#obs-board").replaceWith(page.querySelector("#obs-board"));
  } catch {
    const board = document.querySelector("#obs-board");
    const message = document.createElement("p");
    message.textContent = "Approved alert feed unavailable.";
    board.replaceChildren(message);
  }
}

window.setInterval(refreshPresentation, 15_000);
