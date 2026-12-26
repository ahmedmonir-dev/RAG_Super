"use strict";
// Everything from the server is added as text, never as HTML.
const chat = document.getElementById("chat");
const form = document.getElementById("form");
const input = document.getElementById("question");
const send = document.getElementById("send");
let conversation = null;
// Goes up with "New conversation", so an answer that was still loading can't revive the old one.
let generation = 0;

const STEPS = {
  query_metrics: "Computed the figures", run_sql: "Ran a SQL query",
  search_documents: "Read the documents", ask_user: "The question needs a detail",
  refuse: "Not covered", "rejected answer": "An answer failed the number check, trying again",
};

function add(parent, tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  parent.append(node);
  return node;
}

function svg(parent, tag, attributes, text) {
  const node = document.createElementNS("http://www.w3.org/2000/svg", tag);
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  if (text !== undefined) node.textContent = text;
  parent.append(node);
}

// Bars for one figure per label. Anything else is clearer as a table.
function chart(parent, result) {
  const label = result.columns.findIndex((c) => c.unit === "text");
  const figure = result.columns.findIndex((c) => c.unit !== "text");
  const texts = result.columns.filter((c) => c.unit === "text").length;
  const rows = result.shown.length;
  if (label < 0 || figure < 0 || texts !== 1 || rows < 2 || rows > 20) return;
  const values = result.values.map((row) => row[figure] ?? 0);
  const low = Math.min(0, ...values), span = Math.max(0, ...values) - low || 1;
  const left = 190, width = 390, x = (v) => left + ((v - low) / span) * width;
  const drawing = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  drawing.setAttribute("viewBox", `0 0 700 ${rows * 26 + 24}`);
  drawing.setAttribute("class", "chart");
  drawing.setAttribute("role", "img");
  drawing.setAttribute("aria-label", `Bar chart of ${result.columns[figure].name}`);
  svg(drawing, "text", { x: left, y: 14 }, result.columns[figure].name.replaceAll("_", " "));
  values.forEach((value, i) => {
    const y = i * 26 + 24, name = result.shown[i][label];
    const short = name.length > 24 ? name.slice(0, 23) + "…" : name;
    svg(drawing, "text", { x: left - 8, y: y + 14, "text-anchor": "end" }, short);
    svg(drawing, "rect", {
      x: Math.min(x(0), x(value)), y, width: Math.max(1, Math.abs(x(value) - x(0))), height: 19,
      rx: 2, class: value < 0 ? "loss" : "",
    });
    svg(drawing, "text", { x: Math.max(x(0), x(value)) + 6, y: y + 14 }, result.shown[i][figure]);
  });
  parent.append(drawing);
}

function table(parent, result) {
  const node = add(add(parent, "div", "scroll"), "table");
  const head = add(add(node, "thead"), "tr");
  for (const column of result.columns) add(head, "th", "", column.name.replaceAll("_", " "));
  const body = add(node, "tbody");
  for (const row of result.shown) {
    const line = add(body, "tr");
    for (const cell of row) add(line, "td", "", cell);
  }
  if (result.truncated) add(parent, "p", "status", "More rows exist than are shown.");
}

function details(parent, title) {
  const node = add(parent, "details");
  add(node, "summary", "", title);
  return node;
}

function show(card, answer) {
  card.replaceChildren();
  const last = answer.results.at(-1);
  // A plain table that replaced the model's text is drawn below, so only its first line is needed.
  const plain = last && answer.kind === "answer" && !answer.verified;
  add(card, "div", "text", plain ? answer.text.split("\n\n")[0] : answer.text);
  if (last && answer.kind === "answer") {
    chart(card, last);
    const box = details(card, "Table");
    box.open = plain;
    table(box, last);
    const sql = details(card, "SQL that produced it");
    add(sql, "pre", "", last.sql);
    if (last.parameters.length) add(sql, "p", "status", `Values: ${last.parameters.join(", ")}`);
  }
  if (answer.sources.length) {
    const box = details(card, `Sources (${answer.sources.length})`);
    for (const s of answer.sources) {
      add(box, "strong", "", `${s.title}, ${s.heading} [${s.source}]`);
      add(box, "p", "", s.text);
    }
  }
  const facts = [
    answer.cached ? "from the cache" : `${answer.seconds} s, ${answer.tokens} tokens`,
    answer.model, answer.prompt_version, `request ${answer.request_id}`,
  ];
  if (!answer.verified) facts.unshift("shown without the model's own text, which failed the check");
  add(card, "div", "meta", facts.join(" · "));
}

function handle(card, status, name, data, asked) {
  if (name === "step") {
    status.textContent = `${STEPS[data.name] ?? "Correcting the request"}…`;
  } else if (name === "answer") {
    if (asked === generation) conversation = data.conversation_id;
    show(card, data);
  } else {
    card.textContent = data.message;
  }
}

async function ask(question) {
  document.getElementById("examples")?.remove();
  add(chat, "div", "asked", question);
  const card = add(chat, "div", "reply");
  const status = add(card, "div", "status", "Choosing a tool…");
  card.scrollIntoView({ block: "end" });
  send.disabled = true;
  let finished = false;
  const asked = generation;
  try {
    const response = await fetch("/api/ask", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ question, conversation_id: conversation }),
    });
    if (!response.ok) {
      const body = await response.json().catch(() => ({}));
      throw new Error(typeof body.detail === "string" ? body.detail : "The question was refused.");
    }
    const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "";
    for (let part = await reader.read(); !part.done; part = await reader.read()) {
      buffer += part.value.replaceAll("\r\n", "\n");
      const events = buffer.split("\n\n");
      buffer = events.pop();
      for (const event of events) {
        const name = /^event: ?(.*)$/m.exec(event)?.[1];
        const data = /^data: ?(.*)$/m.exec(event)?.[1];
        if (!name || !data) continue;
        finished ||= name !== "step";
        handle(card, status, name, JSON.parse(data), asked);
      }
    }
    if (!finished) throw new Error("The connection ended before the answer arrived.");
  } catch (error) {
    card.textContent = error.message;
  }
  send.disabled = false;
  card.scrollIntoView({ block: "end" });
  input.focus();
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  const question = input.value.trim();
  if (!question || send.disabled) return;
  input.value = "";
  ask(question);
});
document.getElementById("examples").addEventListener("click", (event) => {
  if (event.target.matches("button")) ask(event.target.textContent);
});
document.getElementById("reset").addEventListener("click", () => {
  conversation = null;
  generation += 1;
  chat.replaceChildren();
  input.focus();
});
