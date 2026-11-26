export function timestamp(milliseconds) {
  const seconds = Math.floor(milliseconds / 1000);
  const fields = [Math.floor(seconds / 3600), Math.floor(seconds / 60) % 60, seconds % 60];
  const fraction = String(milliseconds % 1000).padStart(3, "0");
  return `${fields.map((value) => String(value).padStart(2, "0")).join(":")}.${fraction}`;
}

function button(label, className = "button button-outlined") {
  const element = document.createElement("button");
  element.type = "button";
  element.className = className;
  element.textContent = label;
  return element;
}

export function createTranscriptEditor(jobId, transcript) {
  let revision = transcript.revision;
  let saved = transcript.segments.map((segment) => segment.text);
  let saving = false;
  let conflict = false;
  const endpoint = `/api/jobs/${jobId}/transcript`;
  const editor = document.createElement("div");
  const controls = document.createElement("div");
  controls.className = "transcript-controls";
  const save = button("Save edits", "button button-primary editor-save");
  const copy = button("Copy text");
  const reload = button("Discard draft and reload");
  const exportLabel = document.createElement("label");
  exportLabel.className = "export-format";
  exportLabel.textContent = "Export format";
  const format = document.createElement("select");
  for (const name of ["TXT", "SRT", "VTT", "JSON"]) format.add(new Option(name, name.toLowerCase()));
  format.value = "txt";
  exportLabel.append(format);
  const download = document.createElement("a");
  download.textContent = "Download";
  download.className = "button button-outlined export-download";
  download.setAttribute("download", "");
  controls.append(save, copy, exportLabel, download, reload);
  const status = document.createElement("p");
  status.className = "field-note editor-status";
  status.setAttribute("role", "status");

  const list = document.createElement("ul");
  list.className = "transcript-segments";
  const inputs = transcript.segments.map((segment, index) => {
    const row = document.createElement("li");
    const time = document.createElement("span");
    time.className = "segment-time";
    time.textContent = `${timestamp(segment.start_ms)} – ${timestamp(segment.end_ms)}`;
    const text = document.createElement("textarea");
    text.dir = "auto";
    text.rows = 2;
    text.maxLength = 5000;
    text.value = segment.text;
    text.setAttribute("aria-label", `Segment ${index + 1}, ${time.textContent}`);
    text.addEventListener("input", () => { setStatus(""); updateControls(); });
    row.append(time, text);
    list.append(row);
    return text;
  });
  editor.append(controls, status);
  if (inputs.length) editor.append(list);

  function isDirty() {
    return inputs.some((input, index) => input.value !== saved[index]);
  }

  function currentText() {
    return inputs.map((input) => input.value.trim()).filter(Boolean).join("\n");
  }

  function setStatus(message, isError = false) {
    status.textContent = message;
    status.dataset.kind = isError ? "error" : "info";
  }

  function updateControls() {
    const dirty = isDirty();
    save.disabled = saving || conflict || !dirty;
    copy.disabled = !currentText();
    reload.hidden = !conflict;
    reload.disabled = saving;
    if (dirty || saving || conflict) {
      download.removeAttribute("href");
      download.setAttribute("aria-disabled", "true");
      if (!status.textContent && dirty && !conflict) setStatus("Save your changes before downloading.");
    } else {
      download.href = `/api/jobs/${jobId}/export/${format.value}`;
      download.removeAttribute("aria-disabled");
    }
  }

  function useSaved(result) {
    revision = result.revision;
    saved = result.segments.map((segment) => segment.text);
    inputs.forEach((input, index) => { input.value = saved[index]; });
  }

  function setSaving(value) {
    saving = value;
    inputs.forEach((input) => { input.readOnly = value; });
    updateControls();
  }

  save.addEventListener("click", async () => {
    if (save.disabled) return;
    const edits = inputs.flatMap((input, index) => input.value === saved[index] ? [] : [{index, text: input.value}]);
    setStatus("Saving…");
    setSaving(true);
    try {
      const response = await fetch(endpoint, {
        method: "PATCH", headers: {"Content-Type": "application/json"},
        body: JSON.stringify({revision, edits}),
      });
      const result = await response.json();
      if (!response.ok) {
        conflict = response.status === 409 && result.code === "revision_conflict";
        setStatus(conflict ? "Another edit was saved. Copy this draft or reload the saved transcript." :
          (result.message || "Could not save the transcript."), true);
        return;
      }
      useSaved(result);
      setStatus("Edits saved.");
    } catch {
      setStatus("Could not save the transcript. Try again.", true);
    } finally {
      setSaving(false);
    }
  });

  reload.addEventListener("click", async () => {
    setSaving(true);
    try {
      const response = await fetch(endpoint, {cache: "no-store"});
      if (!response.ok) throw new Error("Transcript unavailable");
      useSaved(await response.json());
      conflict = false;
      setStatus("Saved transcript reloaded.");
    } catch {
      setStatus("Could not reload the saved transcript. Your draft is still here.", true);
    } finally {
      setSaving(false);
    }
  });

  copy.addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText(currentText());
      setStatus("Transcript copied.");
    } catch {
      setStatus("Clipboard access is unavailable. You can select and copy the text manually.", true);
    }
  });
  format.addEventListener("change", updateControls);
  updateControls();
  return {element: editor, isDirty};
}
