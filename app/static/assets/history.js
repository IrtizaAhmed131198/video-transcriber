import {createTranscriptEditor, timestamp} from "./transcript-editor.js";

const pageSize = 10;
const dateFormat = new Intl.DateTimeFormat(undefined, {dateStyle: "medium", timeStyle: "short"});

export function createHistory(statusLabels, terminalStatuses) {
  const list = document.querySelector("#history-list");
  const status = document.querySelector("#history-status");
  const previous = document.querySelector("#history-prev");
  const next = document.querySelector("#history-next");
  const pagination = document.querySelector("#history-pagination");
  const detail = document.querySelector("#history-transcript");
  let offset = 0;
  let nextOffset = null;
  let requestNumber = 0;
  let detailRequest = 0;
  let openedJob;
  let editor;

  function action(label, handler) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "button button-outlined";
    button.textContent = label;
    button.addEventListener("click", handler);
    return button;
  }

  async function openTranscript(job) {
    if (openedJob === job.id) {
      detail.querySelector("h3")?.focus();
      return;
    }
    const request = ++detailRequest;
    try {
      const response = await fetch(`/api/jobs/${job.id}/transcript`, {cache: "no-store"});
      if (!response.ok) throw new Error("Transcript unavailable");
      const transcript = await response.json();
      if (request !== detailRequest) return;
      if (editor?.isDirty() && !window.confirm("Discard unsaved edits and open another transcript?")) return;
      const card = document.createElement("article");
      card.className = "panel transcript-card";
      const title = document.createElement("h3");
      title.textContent = job.filename;
      title.dir = "auto";
      title.tabIndex = -1;
      const metadata = document.createElement("p");
      metadata.className = "field-note";
      metadata.textContent = `${dateFormat.format(new Date(job.created_at))} · ${timestamp(transcript.duration_ms)}`;
      if (!transcript.segments.length) metadata.textContent += " · No speech detected";
      editor = createTranscriptEditor(job.id, transcript);
      openedJob = job.id;
      card.append(title, metadata, editor.element);
      detail.replaceChildren(card);
      title.focus();
      title.scrollIntoView({block: "nearest"});
    } catch {
      if (request === detailRequest) status.textContent = "Could not open the saved transcript. Refresh history and try again.";
    }
  }

  function batchCard(batch) {
    const card = document.createElement("article");
    card.className = "panel history-batch";
    const title = document.createElement("h3");
    const date = document.createElement("time");
    date.dateTime = batch.created_at;
    date.textContent = dateFormat.format(new Date(batch.created_at));
    title.append(date, ` · ${batch.jobs.length} ${batch.jobs.length === 1 ? "file" : "files"}`);
    const entries = document.createElement("ul");
    entries.className = "file-list";
    for (const job of batch.jobs) {
      const row = document.createElement("li");
      row.className = "file-row";
      const label = document.createElement("div");
      label.className = "file-label";
      const name = document.createElement("bdi");
      name.className = "file-name";
      name.textContent = job.filename;
      label.append(name);
      if (job.error) {
        const message = document.createElement("p");
        message.className = "field-note";
        message.textContent = job.error.message;
        label.append(message);
      }
      const state = document.createElement("span");
      state.className = "file-result";
      state.dataset.status = job.status;
      state.textContent = statusLabels[job.status];
      if (job.status === "transcribing" && job.progress !== null) state.textContent += ` ${job.progress}%`;
      row.append(label, state);
      if (job.status === "completed") {
        row.append(action("Open transcript", () => openTranscript(job)));
      } else if (!terminalStatuses.has(job.status) && job.status !== "cancelling") {
        row.append(action("Cancel", async (event) => {
          const button = event.currentTarget;
          button.disabled = true;
          try {
            const response = await fetch(`/api/jobs/${job.id}/cancel`, {method: "POST"});
            if (!response.ok) throw new Error("Cancellation unavailable");
            await load(offset);
          } catch {
            status.textContent = "Could not cancel the file. Refresh history and try again.";
            button.disabled = false;
          }
        }));
      }
      entries.append(row);
    }
    card.append(title, entries);
    return card;
  }

  async function load(pageOffset = 0) {
    const request = ++requestNumber;
    try {
      const response = await fetch(`/api/jobs?limit=${pageSize}&offset=${pageOffset}`, {cache: "no-store"});
      if (!response.ok) throw new Error("History unavailable");
      const result = await response.json();
      if (request !== requestNumber) return;
      const cards = result.batches.map(batchCard);
      offset = pageOffset;
      nextOffset = result.next_offset;
      previous.disabled = offset === 0;
      next.disabled = nextOffset === null;
      pagination.hidden = previous.disabled && next.disabled;
      list.replaceChildren(...cards);
      status.textContent = cards.length ? "" : "No transcription history yet.";
    } catch {
      if (request === requestNumber) status.textContent = "Could not load transcription history. Try refreshing it.";
    }
  }

  document.querySelector("#history-refresh").addEventListener("click", () => load(offset));
  previous.addEventListener("click", () => load(Math.max(0, offset - pageSize)));
  next.addEventListener("click", () => { if (nextOffset !== null) load(nextOffset); });
  load();
  return {refreshLatest: () => { if (offset === 0) load(); }, isDirty: () => editor?.isDirty() || false};
}
