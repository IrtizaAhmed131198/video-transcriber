import {createTranscriptEditor, timestamp} from "./transcript-editor.js";
import {createHistory} from "./history.js";

const form = document.querySelector("#upload-form");
const fileInput = document.querySelector("#file-input");
const browse = document.querySelector("#browse");
const dropZone = document.querySelector("#drop-zone");
const list = document.querySelector("#file-list");
const count = document.querySelector("#file-count");
const settings = document.querySelector("#settings");
const model = document.querySelector("#model");
const language = document.querySelector("#language");
const task = document.querySelector("#task");
const transcribe = document.querySelector("#transcribe");
const feedback = document.querySelector("#feedback");
const feedbackMessage = document.querySelector("#feedback-message");
const progress = document.querySelector("#upload-progress");
const serverStatus = document.querySelector("#server-status");
const themeToggle = document.querySelector("#theme-toggle");
const transcripts = document.querySelector("#transcripts");
const transcriptList = document.querySelector("#transcript-list");
const languageNames = new Intl.DisplayNames(["en"], {type: "language"});
const preference = window.matchMedia("(prefers-color-scheme: dark)");
const modelNotes = {
  tiny: "Fastest option for quick checks.",
  base: "Recommended starting point for CPU processing.",
  small: "Uses more processing time and memory than Base.",
  medium: "Uses the most processing time and memory.",
};

let configuration;
let files = [];
let busy = false;
let jobs = [];
const resultCards = new Map();
const cancellationRequests = new Set();
const terminalStatuses = new Set(["completed", "failed", "cancelled"]);
const cancelledResult = {status: "cancelled", message: "Transcription cancelled."};
const statusLabels = {
  queued: "Queued", loading: "Loading model", decoding: "Decoding", transcribing: "Transcribing",
  cancelling: "Cancelling", completed: "Complete", failed: "Failed", cancelled: "Cancelled",
};
const history = createHistory(statusLabels, terminalStatuses);
let dragDepth = 0;
let savedTheme;
try {
  savedTheme = localStorage.getItem("video-transcriber-theme");
} catch {
  // Theme still works in this tab when browser storage is unavailable.
}

function applyTheme() {
  const dark = savedTheme === "dark" || (savedTheme !== "light" && preference.matches);
  document.documentElement.dataset.theme = dark ? "dark" : "light";
  themeToggle.setAttribute("aria-pressed", String(dark));
}

themeToggle.addEventListener("click", () => {
  savedTheme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  applyTheme();
  try {
    localStorage.setItem("video-transcriber-theme", savedTheme);
  } catch {
    // Browser storage is optional.
  }
});
preference.addEventListener("change", applyTheme);
applyTheme();

function showFeedback(message, kind = "info") {
  feedback.hidden = !message;
  feedback.dataset.kind = kind;
  feedbackMessage.textContent = message;
}

function formatSize(bytes) {
  if (bytes < 1024) return `${bytes} B`;
  const mebibyte = 1024 ** 2;
  const unit = bytes < mebibyte ? "KiB" : "MiB";
  const value = bytes / (unit === "KiB" ? 1024 : mebibyte);
  return `${new Intl.NumberFormat(undefined, {maximumFractionDigits: 1}).format(value)} ${unit}`;
}

function extension(filename) {
  const dot = filename.lastIndexOf(".");
  return dot > 0 ? filename.slice(dot).toLowerCase() : "";
}

function fileRow(file, index) {
  const row = document.createElement("li");
  row.className = "file-row";
  const kind = document.createElement("span");
  kind.className = "file-kind";
  kind.textContent = extension(file.name).slice(1).toUpperCase();
  const label = document.createElement("span");
  label.className = "file-label";
  const name = document.createElement("bdi");
  name.className = "file-name";
  name.textContent = file.name;
  const size = document.createElement("span");
  size.className = "file-size";
  size.textContent = formatSize(file.size);
  label.append(name, size);
  row.append(kind, label);
  const job = jobs[index];
  if (job) {
    const status = document.createElement("span");
    status.className = "file-result";
    status.dataset.status = job.status;
    status.textContent = statusLabels[job.status];
    if (job.status === "transcribing" && job.progress !== null) {
      status.textContent += ` ${job.progress}%`;
    }
    row.append(status);
    if (!terminalStatuses.has(job.status)) {
      const cancel = document.createElement("button");
      cancel.type = "button";
      cancel.className = "cancel-button";
      cancel.dataset.jobId = job.id;
      cancel.textContent = "Cancel";
      cancel.setAttribute("aria-label", `Cancel ${file.name}`);
      cancel.disabled = job.status === "cancelling" || cancellationRequests.has(job.id);
      cancel.addEventListener("click", () => cancelJob(job.id));
      row.append(cancel);
      return row;
    }
  }
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "remove-button";
  remove.textContent = "×";
  remove.setAttribute("aria-label", `Remove ${file.name}`);
  remove.disabled = busy;
  remove.addEventListener("click", () => {
    files.splice(index, 1);
    invalidate();
    const next = list.querySelectorAll("button")[Math.min(index, files.length - 1)];
    (next || browse).focus();
  });
  row.append(remove);
  return row;
}

function render() {
  const focusedJob = document.activeElement?.dataset.jobId;
  count.textContent = `${files.length} selected`;
  list.hidden = files.length === 0;
  list.replaceChildren(...files.map(fileRow));
  if (focusedJob) {
    const buttons = Array.from(list.querySelectorAll(".cancel-button"));
    const focused = buttons.find((button) => button.dataset.jobId === focusedJob);
    if (focused && !focused.disabled) focused.focus();
  }
  browse.disabled = !configuration || busy;
  settings.disabled = !configuration || busy;
  transcribe.disabled = !configuration?.installed_models.includes(model.value) || busy || files.length === 0;
  transcribe.textContent = busy ? "Transcribing…" : "Transcribe files";
}

function invalidate() {
  jobs = [];
  showFeedback("");
  render();
}

function renderResults() {
  jobs.forEach((job, index) => {
    const result = job.result || (job.status === "cancelled" ? cancelledResult : null);
    if (!result || resultCards.has(job.id)) return;
    const card = document.createElement("article");
    card.className = "panel transcript-card";
    card.dataset.index = index;
    const title = document.createElement("h3");
    title.textContent = files[index].name;
    title.dir = "auto";
    const detail = document.createElement("p");
    detail.className = "field-note";
    card.append(title, detail);
    let editor;
    if (result.status === "failed" || result.status === "cancelled") {
      detail.classList.add("transcript-error");
      detail.textContent = result.message;
    } else {
      const source = result.source_language ? languageNames.of(result.source_language) : "Undetermined language";
      detail.textContent = `${source} · ${timestamp(result.duration_ms)}`;
      if (job.options.task === "translate") detail.textContent += " · English translation";
      if (!result.segments.length) detail.textContent += " · No speech detected";
      editor = createTranscriptEditor(job.id, result);
      card.append(editor.element);
    }
    resultCards.set(job.id, editor);
    const following = Array.from(transcriptList.children).find((item) => Number(item.dataset.index) > index);
    transcriptList.insertBefore(card, following || null);
  });
  transcripts.hidden = resultCards.size === 0;
}

function hasUnsavedEdits() {
  return Array.from(resultCards.values()).some((editor) => editor?.isDirty());
}

function warnBeforeLeaving(event) {
  if (!hasUnsavedEdits() && !history.isDirty()) return;
  event.preventDefault();
  event.returnValue = "";
}

window.addEventListener("beforeunload", warnBeforeLeaving);

function syncJobs() {
  renderResults();
  const finished = jobs.filter((job) => terminalStatuses.has(job.status)).length;
  if (finished === jobs.length) {
    busy = false;
    progress.hidden = true;
    const completed = jobs.filter((job) => job.status === "completed").length;
    const cancelled = jobs.filter((job) => job.status === "cancelled").length;
    const failed = jobs.length - completed - cancelled;
    const summary = [`${completed} of ${jobs.length} ${jobs.length === 1 ? "file" : "files"} transcribed.`];
    if (failed) summary.push(`${failed} failed.`);
    if (cancelled) summary.push(`${cancelled} cancelled.`);
    showFeedback(summary.join(" "), failed ? "error" : cancelled ? "info" : "success");
    history.refreshLatest();
  } else {
    const values = jobs.map((job) => terminalStatuses.has(job.status) ? 100 : job.progress);
    if (values.some((value) => value === null)) progress.removeAttribute("value");
    else progress.value = values.reduce((total, value) => total + value, 0) / jobs.length;
    showFeedback(finished ? `${finished} of ${jobs.length} finished.` : "Transcribing locally…");
  }
  render();
}

async function pollJobs() {
  const batchId = jobs[0]?.id;
  while (busy && batchId === jobs[0]?.id) {
    await new Promise((resolve) => setTimeout(resolve, 650));
    if (!busy || batchId !== jobs[0]?.id) break;
    const previous = jobs;
    try {
      const next = await Promise.all(previous.map(async (job) => {
        if (terminalStatuses.has(job.status)) return job;
        const response = await fetch(`/api/jobs/${job.id}`, {cache: "no-store"});
        if (response.status === 404) {
          return {...job, status: "failed", result: {status: "failed", message: "This job is no longer available on the server."}};
        }
        if (!response.ok) throw new Error("Status unavailable");
        return response.json();
      }));
      if (!previous.every((job, index) => job.id === jobs[index]?.id)) return;
      jobs = next.map((job, index) => {
        const current = jobs[index];
        if (terminalStatuses.has(current.status)) return current;
        if (current.status === "cancelling" && !terminalStatuses.has(job.status)) return current;
        return job;
      });
      syncJobs();
    } catch {
      if (busy && previous[0].id === jobs[0]?.id) {
        showFeedback("Could not refresh job status. Retrying…", "error");
      }
    }
  }
}

async function cancelJob(id) {
  cancellationRequests.add(id);
  render();
  try {
    const response = await fetch(`/api/jobs/${id}/cancel`, {method: "POST"});
    if (!response.ok) throw new Error("Cancellation unavailable");
    const updated = await response.json();
    if (jobs.some((job) => job.id === id)) {
      jobs = jobs.map((job) => job.id === id && !terminalStatuses.has(job.status) ? updated : job);
      syncJobs();
    }
  } catch {
    if (busy) showFeedback("Could not cancel the file. Try again.", "error");
  } finally {
    cancellationRequests.delete(id);
    render();
  }
}

function addFiles(incoming) {
  if (!configuration || busy || !incoming.length) return;
  const problems = [];
  let size = files.reduce((total, file) => total + file.size, 0);
  for (const file of incoming) {
    if (!configuration.extensions.includes(extension(file.name))) {
      problems.push(`${file.name} has an unsupported format.`);
    } else if (!file.size) {
      problems.push(`${file.name} is empty.`);
    } else if (file.size > configuration.max_file_bytes) {
      problems.push(`${file.name} exceeds the per-file limit.`);
    } else if (files.length >= configuration.max_batch_files || size + file.size >= configuration.max_request_bytes) {
      problems.push("The batch limit was reached.");
      break;
    } else {
      files.push(file);
      size += file.size;
    }
  }
  invalidate();
  if (problems.length) showFeedback(problems.join(" "), "error");
}

browse.addEventListener("click", () => fileInput.click());
fileInput.addEventListener("change", () => {
  addFiles(fileInput.files);
  fileInput.value = "";
});

function isFileDrag(event) {
  return Array.from(event.dataTransfer?.types || []).includes("Files");
}

window.addEventListener("dragover", (event) => {
  if (isFileDrag(event)) event.preventDefault();
});
window.addEventListener("drop", (event) => {
  if (isFileDrag(event)) event.preventDefault();
});
dropZone.addEventListener("dragenter", (event) => {
  if (!isFileDrag(event)) return;
  dragDepth += 1;
  if (configuration && !busy) dropZone.classList.add("is-over");
});
dropZone.addEventListener("dragleave", () => {
  dragDepth = Math.max(0, dragDepth - 1);
  if (!dragDepth) dropZone.classList.remove("is-over");
});
dropZone.addEventListener("drop", (event) => {
  if (!isFileDrag(event)) return;
  event.preventDefault();
  dragDepth = 0;
  dropZone.classList.remove("is-over");
  addFiles(event.dataTransfer.files);
});

settings.addEventListener("change", () => {
  document.querySelector("#model-note").textContent = modelNotes[model.value] || "";
  invalidate();
});

form.addEventListener("submit", (event) => {
  event.preventDefault();
  if (transcribe.disabled) return;
  if (hasUnsavedEdits() && !window.confirm("Discard unsaved edits and start a new transcription?")) return;

  const data = new FormData();
  for (const file of files) data.append("files", file);
  data.append("model", model.value);
  data.append("task", task.value);
  data.append("language", language.value);
  busy = true;
  jobs = [];
  transcriptList.inert = true;
  render();
  showFeedback("Uploading to the local server…");
  progress.hidden = false;
  progress.removeAttribute("value");

  const request = new XMLHttpRequest();
  function finish(message, kind) {
    busy = false;
    transcriptList.inert = false;
    progress.hidden = true;
    showFeedback(message, kind);
    render();
  }
  request.upload.addEventListener("progress", (upload) => {
    if (upload.lengthComputable) progress.value = upload.loaded * 100 / upload.total;
  });
  request.upload.addEventListener("load", () => {
    progress.removeAttribute("value");
    showFeedback("Queuing local jobs…");
  });
  request.addEventListener("load", () => {
    const result = request.response;
    if (request.status === 202 && Array.isArray(result?.jobs) && result.jobs.length === files.length) {
      resultCards.clear();
      transcriptList.replaceChildren();
      transcriptList.inert = false;
      jobs = result.jobs;
      syncJobs();
      pollJobs();
    } else {
      const reference = result?.request_id ? ` Request ID ${result.request_id}.` : "";
      finish(`${result?.message || "The local server could not transcribe these files."}${reference}`, "error");
    }
  });
  request.addEventListener("error", () => finish("The local server could not be reached. Try again.", "error"));
  request.open("POST", form.action);
  request.responseType = "json";
  request.send(data);
});

async function loadConfiguration() {
  try {
    const response = await fetch("/api/uploads/options", {cache: "no-store"});
    if (!response.ok) throw new Error("Options unavailable");
    const options = await response.json();
    const languages = options.languages
      .map((code) => [code, languageNames.of(code)])
      .sort((left, right) => left[1].localeCompare(right[1], "en"));
    for (const [code, name] of languages) language.add(new Option(name, code));
    for (const key of options.models) {
      const installed = options.installed_models.includes(key);
      const name = key[0].toUpperCase() + key.slice(1);
      const option = new Option(installed ? name : `${name} (not installed)`, key);
      option.disabled = !installed;
      model.add(option);
    }
    model.value = options.installed_models.includes("base") ? "base" : (options.installed_models[0] || "");
    document.querySelector("#model-note").textContent = modelNotes[model.value] || "Install a multilingual model locally to transcribe.";
    fileInput.accept = options.extensions.join(",");
    document.querySelector("#formats").textContent = options.extensions.map((ext) => ext.slice(1).toUpperCase()).join(" · ");
    document.querySelector("#limits").textContent =
      `Up to ${options.max_batch_files} files · ${formatSize(options.max_file_bytes)} per file · ${formatSize(options.max_request_bytes)} per batch`;
    configuration = options;
    serverStatus.textContent = "Local server ready";
    serverStatus.dataset.status = "online";
  } catch {
    serverStatus.textContent = "Server unavailable";
    serverStatus.dataset.status = "offline";
    showFeedback("Could not load upload settings from the local server. Refresh to try again.", "error");
  }
  render();
}

loadConfiguration();
