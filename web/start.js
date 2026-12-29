"use strict";
// Start an investigation and show the agent's steps as they happen. Everything from the server is
// written with textContent. The password is kept only in the page, never stored.
const byId = (id) => document.getElementById(id);
const RUN_ID = /^[0-9a-f]{32}$/;
const EXPERIMENT = /^exp_[0-9]{4}$/;
const NO_REPORT = {
  cannot_investigate: "That experiment cannot be investigated.",
  budget_exhausted: "The investigation ran out of its limits.",
  llm_error: "The AI service could not be reached.",
  no_conclusion: "The investigation could not reach a conclusion.",
  insufficient_data: "There was not enough data to judge.",
};
let steps = 0;
let running = false;

// The investigation runs only while this page holds the request open: closing or reloading stops it.
function setRunning(on) {
  running = on;
  byId("start").disabled = on;
  byId("stay").hidden = !on;
}

window.addEventListener("beforeunload", (event) => {
  if (!running) return;
  event.preventDefault(); // the browser asks the person to confirm leaving
  event.returnValue = "";
});

function element(tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

// The server writes "Guardrail: ..." for what code checked or stopped; the page tags it.
function stepNode(text) {
  const item = document.createElement("li");
  item.className = /^(Changed its view|Added a second look)/.test(text) ? "change" : "run";
  if (text.startsWith("Guardrail: ")) {
    item.append(element("span", "Guardrail", "chip info"),
      document.createTextNode(` ${text[11].toUpperCase()}${text.slice(12)}`));
  } else {
    item.textContent = text;
  }
  return item;
}

// The steps of one stage of the run arrive together, so the page cannot know what comes next:
// a plain "working" line shows while the next one is awaited.
function show(live) {
  const list = byId("live");
  list.querySelector(".now")?.remove();
  for (const text of live) {
    list.append(stepNode(text));
    steps += 1;
  }
  list.append(element("li", "Working on the next step…", "now"));
  byId("count").textContent = `${steps} steps so far`;
}

function finish(done) {
  byId("live").querySelector(".now")?.remove();
  byId("progress-title").textContent = `Finished investigating ${byId("experiment").value.trim()}.`;
  byId("count").textContent = `${steps} steps`;
  const box = byId("linkbox");
  box.className = "linkbox";
  box.replaceChildren();
  byId("copy").hidden = true;
  byId("text-box").hidden = true;
  if (done.status === "awaiting_approval" && RUN_ID.test(done.run_id)) {
    const link = element("a", "Open the report to review it");
    link.href = `/approve/${done.run_id}`;
    box.append(element("strong", "The report is ready for your decision."), document.createElement("br"),
      document.createTextNode(`Result: ${done.result || "see the report"}`), document.createElement("br"), link);
    byId("after").textContent = "Nothing is published until you approve it there.";
    byId("copy").hidden = !navigator.clipboard;
    byId("copy").onclick = () => navigator.clipboard.writeText(String(done.approve_url)).then(
      () => { byId("copy").textContent = "Copied"; }, () => { byId("copy").textContent = "Could not copy"; });
  } else {
    box.className = "linkbox stopped";
    box.textContent = (NO_REPORT[done.status] || "The investigation ended without a report to review.")
      + " Nothing was published.";
    byId("after").textContent = "";
    if (done.report) {
      byId("report-text").textContent = done.report;
      byId("text-box").hidden = false;
    }
  }
  byId("result").hidden = false;
}

function fail(text) {
  byId("live").querySelector(".now")?.remove();
  byId("message").textContent = text;
}

function parse(block) {
  const kind = /^event: (.*)$/m.exec(block);
  const data = /^data: (.*)$/m.exec(block);
  if (!kind || !data) return null;
  try { return [kind[1], JSON.parse(data[1])]; } catch { return null; }
}

async function readStream(response) {
  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "", finished = false;
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let cut;
    while ((cut = buffer.indexOf("\n\n")) >= 0) {
      const parsed = parse(buffer.slice(0, cut));
      buffer = buffer.slice(cut + 2);
      if (!parsed) continue;
      const [kind, data] = parsed;
      // An error inside the run is a step; the final event says how the run ended.
      if (kind === "done") { finished = true; finish(data); }
      else if (Array.isArray(data.lines)) show(data.lines);
    }
  }
  if (!finished) fail("The investigation failed. Nothing was published.");
}

byId("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const experiment = byId("experiment").value.trim();
  byId("message").textContent = "";
  if (!EXPERIMENT.test(experiment)) {
    byId("message").textContent = "That is not an experiment id. Ids look like exp_0109.";
    return;
  }
  setRunning(true);
  byId("result").hidden = true;
  byId("live").replaceChildren();
  byId("progress-title").textContent = `Investigating ${experiment}…`;
  byId("count").textContent = "";
  steps = 0;
  byId("progress").hidden = false;
  try {
    const response = await fetch("/api/investigate", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Reviewer-Token": byId("token").value },
      body: JSON.stringify({ experiment_id: experiment }),
    });
    if (!response.ok) {
      // The server's refusals are fixed sentences (wrong password, limits, locked); anything else is not shown.
      const data = await response.json().catch(() => ({}));
      byId("progress").hidden = true;
      byId("message").textContent = typeof data.error === "string" && data.error.length < 200
        ? data.error : "The server could not start the investigation.";
      return;
    }
    await readStream(response);
  } catch {
    byId("progress").hidden = steps === 0;
    fail("The server could not be reached. Nothing was published.");
  } finally {
    setRunning(false);
  }
});

byId("again").addEventListener("click", () => {
  byId("result").hidden = true;
  byId("progress").hidden = true;
  byId("experiment").value = "";
  byId("experiment").focus();
});
