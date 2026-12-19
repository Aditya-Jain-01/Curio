import assert from "node:assert/strict";
import test from "node:test";
import * as capture from "../web/next/app/capture-entry.mjs";

test("retries a PNG with the same manifest and upload entry", async () => {
  const file = new File(["test"], "fixture.png", { type: "image/png" });
  const calls = [];
  const request = async (path, options) => {
    calls.push([path, options]);
    if (options.method === "POST") return { id: "batch", entries: [{ id: "entry" }] };
    if (calls.length === 2) throw new Error("Lost upload response");
    return { saved_item_id: "original", processing_state: "pending" };
  };

  await assert.rejects(capture.savePng(request, file, "intent"), /Lost upload response/);
  assert.equal((await capture.savePng(request, file, "intent")).saved_item_id, "original");
  for (const [manifest, upload] of [calls.slice(0, 2), calls.slice(2)]) {
    assert.equal(manifest[0], "/capture-batches");
    assert.equal(manifest[1].headers["Idempotency-Key"], "intent");
    assert.deepEqual(JSON.parse(manifest[1].body).entries, [
      { kind: "file", client_entry_id: "intent", filename: "fixture.png", expected_bytes: 4 },
    ]);
    assert.equal(upload[0], "/capture-batches/batch/entries/entry/file");
    assert.equal(upload[1].body.get("image").name, "fixture.png");
  }
});

test("saves original note text with a retryable Inbox manifest", async () => {
  const note = "  First line\n\nSecond line  ";
  const request = async (path, options) => {
    assert.equal(path, "/capture-batches");
    assert.equal(options.headers["Idempotency-Key"], "note-intent");
    assert.deepEqual(JSON.parse(options.body).entries, [
      { kind: "note", client_entry_id: "note-intent", note },
    ]);
    return { id: "batch", entries: [{ saved_item_id: "note-id" }] };
  };
  assert.equal((await capture.saveNote(request, note, "note-intent")).saved_item_id, "note-id");
});

test("captures an exact URL without resolving it", async () => {
  const url = "https://Example.invalid/read?part=2&next=%2F#intro";
  const request = async (path, options) => {
    assert.equal(path, "/capture-batches");
    assert.equal(options.headers["Idempotency-Key"], "link-intent");
    assert.deepEqual(JSON.parse(options.body).entries, [
      { kind: "link", client_entry_id: "link-intent", url },
    ]);
    return { id: "batch", entries: [{ saved_item_id: "link-id" }] };
  };
  assert.equal((await capture.saveLink(request, url, "link-intent")).saved_item_id, "link-id");
});

test("stages unrelated PNGs and a standalone note before uploading", async () => {
  const files = [new File(["first"], "first.png"), new File(["second"], "second.png")];
  const request = async (path, options) => {
    assert.equal(path, "/capture-batches");
    assert.equal(options.headers["Idempotency-Key"], "batch-key");
    assert.deepEqual(JSON.parse(options.body).entries, [
      { kind: "file", client_entry_id: "file-0", filename: "first.png", expected_bytes: 5 },
      { kind: "file", client_entry_id: "file-1", filename: "second.png", expected_bytes: 6 },
      { kind: "note", client_entry_id: "note", note: "Independent note" },
    ]);
    return { id: "batch" };
  };
  assert.equal((await capture.stageFiles(request, files, "Independent note", "batch-key")).id, "batch");
});
