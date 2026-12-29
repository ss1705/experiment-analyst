"use strict";
// Every value from the server is written with textContent: report text is never run as HTML.
const runId = location.pathname.split("/").pop();
const byId = (id) => document.getElementById(id);
let reportHash = null;

const STATUS = {
  pending: "Waiting for your decision",
  processing: "A decision was recorded and is being processed",
  published: "Published",
  rejected: "Rejected. Nothing was published",
  expired: "Expired without a decision. Nothing was published",
};
const BANNER = { not_trustworthy: "bad", trustworthy: "good", not_judged: "warn", no_clear_difference: "info" };
const GROUPS = [
  ["required", "The four required checks", "Each one must be run before the agent can finish."],
  ["other", "The events this test does not measure",
    "Code compares them every time; if they differ, the agent looks for where."],
  ["claim", "The note's claim, tested against the data", "A claim is a lead, never evidence."],
  ["again", "Looked at again after correcting a problem",
    "A problem can hide or fake another, so the agent looks again with it corrected."],
];
const NEUTRAL = ["effect_estimate", "note_check"]; // answers that are neither good nor bad news

function element(tag, text, className) {
  const node = document.createElement(tag);
  node.textContent = text;
  if (className) node.className = className;
  return node;
}

function chip(check) {
  const kind = check.state === "problem" ? "problem" : check.state === "unknown" ? "unknown"
    : NEUTRAL.includes(check.tool) ? "info" : "ok";
  return element("span", check.answer, `chip ${kind}`);
}

function checkRow(check) {
  const row = document.createElement("tr");
  const evidence = document.createElement("td");
  evidence.appendChild(element("strong", check.question));
  if (check.key) evidence.appendChild(element("div", check.key, "hint"));
  const more = document.createElement("details");
  more.appendChild(element("summary", "Show all numbers"));
  const figures = document.createElement("ul");
  for (const figure of check.figures) figures.appendChild(element("li", figure));
  more.appendChild(figures);
  more.appendChild(element("p", `Tool: ${check.tool}. Agent's stated reason (written by the model): ${check.why}`, "hint"));
  evidence.appendChild(more);
  const answer = document.createElement("td");
  answer.appendChild(chip(check));
  row.append(element("td", `[${check.n}]`), evidence, answer);
  return row;
}

function checkTables(checks) {
  const nodes = [], order = [];
  for (const [name, title, hint] of GROUPS) {
    // Reviews saved before groups existed have none: they are all listed as required checks.
    const rows = checks.filter((c) => c.n > 0 && (c.group || "required") === name);
    if (!rows.length) continue;
    order.push(rows.map((c) => `[${c.n}]`).join(" "));
    const table = document.createElement("table");
    const head = document.createElement("tr");
    head.append(element("th", "[n]"), element("th", "Question"), element("th", "Answer"));
    table.append(head, ...rows.map(checkRow));
    nodes.push(element("div", title, "group"), element("p", hint, "hint"), table);
  }
  byId("checks").replaceChildren(...nodes);
  byId("order").textContent = order.join(", then ");
}

// "Guardrail: ..." marks what code checked or stopped.
function stepItem(text) {
  const item = document.createElement("li");
  if (text.startsWith("Guardrail: ")) {
    item.append(element("span", "Guardrail", "chip info"),
      document.createTextNode(` ${text[11].toUpperCase()}${text.slice(12)}`));
  } else {
    item.textContent = text;
  }
  return item;
}

// The raw notes are other people's text: textContent only, inside a block labelled untrusted.
function showNotes(notes) {
  byId("notes").hidden = !notes;
  if (!notes) return;
  byId("flag").textContent = notes.flag || "";
  byId("flag").hidden = !notes.flag;
  const raw = notes.raw === null ? ["The text could not be loaded."]
    : notes.raw.length ? notes.raw : ["No text is attached."];
  byId("raw-notes").replaceChildren(...raw.map((text) => element("li", text)));
  const given = notes.claims.map((text) => element("li", text));
  if (!given.length) {
    given.push(element("li", notes.status === "read" ? "No claims." : "Nothing: the text was not processed."));
  }
  for (const text of notes.rejected) given.push(element("li", `Rejected by code. ${text}`, "problem"));
  byId("claims").replaceChildren(...given);
}

function showNumbers(numbers) {
  const boxes = [];
  for (const [key, extra] of [["reported", ""], ["corrected", " fixed"]]) {
    const box = numbers && numbers[key];
    if (!box) continue;
    const node = document.createElement("div");
    node.className = "num" + extra;
    node.append(element("div", box.label, "label"), element("div", box.value, "value"),
      element("div", box.note, "note"));
    boxes.push(node);
  }
  if (boxes.length === 1) boxes[0].classList.add("only");
  byId("numbers").replaceChildren(...boxes);
  byId("numbers").hidden = !boxes.length;
}

function showBanner(title, kind, text) {
  byId("result").textContent = title;
  byId("banner").className = `banner ${kind}`;
  byId("banner-text").textContent = text;
}

function showSummary(data) {
  const summary = data.summary;
  const kind = BANNER[data.verdict.cannot_tell_reason || data.verdict.trust] || "info";
  showBanner(summary.result, kind, summary.banner || summary.reasons[0] || "");
  showNumbers(summary.numbers);
  byId("reasons").replaceChildren(...summary.reasons.map((text) => element("li", text)));
  byId("next").textContent = summary.next_step;
  showNotes(data.notes);
  checkTables(data.checks);
  byId("steps").replaceChildren(...data.steps.map(stepItem));
  byId("steps-title").textContent = `How the agent got there (${data.steps.length} steps)`;
  byId("effort").textContent = `Work done: ${data.effort}.`;
  byId("top").hidden = false;
  byId("detail").hidden = false;
}

// A corrected report leads with the reviewer's result, never with the agent's.
function showReviewer(review) {
  showBanner(review.result, BANNER[review.trust] || "info",
    `The reviewer set the findings to: ${review.findings}. The agent's result, before the correction, was: ${review.agent_result}.`);
  const lines = [`The reviewer set the findings to: ${review.findings}.`,
    `The agent's result, before the correction, was: ${review.agent_result}.`];
  if (review.note) lines.push(`Reviewer note: ${review.note}`);
  byId("reasons").replaceChildren(...lines.map((text) => element("li", text)));
  byId("next").textContent = review.next_step;
}

const MEMORY_WARNING = {
  not_saved: ". Warning: this case was NOT saved to memory",
  unknown: ". Warning: it could not be checked whether this case was saved to memory",
};

async function load() {
  const response = await fetch(`/api/approvals/${runId}`);
  const data = await response.json();
  if (!response.ok) {
    byId("status").textContent = data.error;
    return;
  }
  reportHash = data.report_sha256;
  byId("status").textContent = (STATUS[data.status] || data.status) + (MEMORY_WARNING[data.memory] || "");
  byId("status").className = MEMORY_WARNING[data.memory] ? "status warning" : "status";
  byId("report").textContent = data.published_report || data.report;
  // A saved review may hold only the report text.
  if (data.summary) showSummary(data);
  else byId("full").open = true;
  if (data.summary && data.reviewer) showReviewer(data.reviewer);
  byId("content").hidden = false;
  byId("form").hidden = data.status !== "pending" && data.status !== "processing";
}

byId("form").addEventListener("change", () => {
  byId("correction").hidden = new FormData(byId("form")).get("decision") !== "correct";
});

byId("form").addEventListener("submit", async (event) => {
  event.preventDefault();
  const button = event.target.querySelector("button");
  const decision = new FormData(event.target).get("decision");
  const body = { decision, report_sha256: reportHash };
  if (decision === "correct") {
    body.labels = [...document.querySelectorAll("input[name=label]:checked")].map((box) => box.value);
    body.note = byId("note").value;
    // The server refuses these too, but only with a generic sentence.
    if (!body.labels.length) {
      byId("message").textContent = "Choose at least one finding to correct to.";
      return;
    }
    if (body.labels.includes("genuine") && body.labels.length > 1) {
      byId("message").textContent = "“Healthy result” cannot be combined with a problem. Choose one or the other.";
      return;
    }
  }
  button.disabled = true;
  // Messages appear next to the button, where the reviewer is looking.
  byId("message").textContent = "Sending…";
  try {
    const response = await fetch(`/api/approvals/${runId}/decision`, {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Reviewer-Token": byId("token").value },
      body: JSON.stringify(body),
    });
    const data = await response.json();
    if (response.ok) {
      byId("message").textContent = "";
      await load();
      window.scrollTo(0, 0);
    } else {
      byId("message").textContent = data.error;
    }
  } catch {
    byId("message").textContent = "The server could not be reached. Try again.";
  } finally {
    button.disabled = false;
  }
});

load().catch(() => { byId("status").textContent = "The server could not be reached."; });
