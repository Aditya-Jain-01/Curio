function createManifest(request, entryKey, entries) {
  return request("/capture-batches", {
    method: "POST",
    headers: { "Content-Type": "application/json", "Idempotency-Key": entryKey },
    body: JSON.stringify({ entries }),
  });
}

function createCapture(request, entryKey, source) {
  return createManifest(request, entryKey, [{ ...source, client_entry_id: entryKey }]);
}

export function stageFiles(request, files, note, entryKey) {
  const entries = files.map((file, index) => ({
    kind: "file", client_entry_id: `file-${index}`, filename: file.name, expected_bytes: file.size,
  }));
  if (note.trim()) entries.push({ kind: "note", client_entry_id: "note", note });
  return createManifest(request, entryKey, entries);
}

export function uploadEntry(request, batchId, entryId, file) {
  const body = new FormData();
  body.append("image", file);
  return request(`/capture-batches/${batchId}/entries/${entryId}/file`, { method: "PUT", body });
}

export async function saveNote(request, note, entryKey) {
  const batch = await createCapture(request, entryKey, { kind: "note", note });
  return batch.entries[0];
}

export async function saveLink(request, url, entryKey) {
  const batch = await createCapture(request, entryKey, { kind: "link", url });
  return batch.entries[0];
}

export async function savePng(request, file, entryKey) {
  const batch = await createCapture(request, entryKey, {
    kind: "file", filename: file.name, expected_bytes: file.size,
  });
  return uploadEntry(request, batch.id, batch.entries[0].id, file);
}
