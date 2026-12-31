import assert from "node:assert/strict";
import test from "node:test";
import { captureFile, PART_THRESHOLD } from "../app/direct-upload.mjs";

function fakeSubtle(hex) {
  const bytes = new Uint8Array(hex.match(/../g).map((pair) => parseInt(pair, 16)));
  return {
    async digest() {
      return bytes.buffer;
    },
  };
}

const DIGEST = "ab".repeat(32);

test("duplicate hash skips byte upload and commits sha256", async () => {
  const file = new File(["png"], "dup.png", { type: "image/png" });
  const calls = [];
  const fetchCalls = [];
  const request = async (path, options) => {
    calls.push([path, options]);
    if (path === "/capture-batches/check-hashes") {
      return [{ sha256: DIGEST, itemId: "existing-item", assetId: "asset-1" }];
    }
    return { saved_item_id: "existing-item", duplicate: true };
  };
  const fetchImpl = async (...args) => {
    fetchCalls.push(args);
    throw new Error("should not upload bytes");
  };

  const result = await captureFile(request, "batch-1", "entry-1", file, {
    subtle: fakeSubtle(DIGEST),
    fetchImpl,
  });

  assert.equal(result.duplicate, true);
  assert.equal(fetchCalls.length, 0);
  assert.deepEqual(
    calls.map(([path]) => path),
    ["/capture-batches/check-hashes", "/capture-batches/batch-1/entries/entry-1/commit"],
  );
  assert.deepEqual(JSON.parse(calls[1][1].body), { sha256: DIGEST });
});

test("small file uses /v2/upload, puts directly to R2 with headers, and commits reservationId", async () => {
  const file = new File(["png-data"], "small.png", { type: "image/png" });
  const calls = [];
  const putCalls = [];
  const request = async (path, options) => {
    calls.push([path, options]);
    if (path === "/capture-batches/check-hashes") return [{ sha256: DIGEST, itemId: null, assetId: null }];
    if (path.startsWith("/v2/upload?")) {
      return {
        mode: "r2",
        reservationId: "res-1",
        url: "https://r2.example/put",
        headers: { "Content-Type": "image/png", "If-None-Match": "*" },
      };
    }
    return { saved_item_id: "item-1", duplicate: false };
  };
  const fetchImpl = async (url, options) => {
    putCalls.push([url, options]);
    return { ok: true, status: 200 };
  };

  const result = await captureFile(request, "batch-1", "entry-1", file, {
    subtle: fakeSubtle(DIGEST),
    fetchImpl,
  });

  assert.equal(result.saved_item_id, "item-1");
  assert.equal(putCalls.length, 1);
  assert.equal(putCalls[0][0], "https://r2.example/put");
  assert.equal(putCalls[0][1].method, "PUT");
  assert.deepEqual(putCalls[0][1].headers, { "Content-Type": "image/png", "If-None-Match": "*" });
  assert.equal(putCalls[0][1].body, file);
  assert.deepEqual(JSON.parse(calls[2][1].body), { reservationId: "res-1" });
});

test("local mode uploads bytes through request", async () => {
  const file = new File(["local"], "local.webp", { type: "image/webp" });
  const calls = [];
  const request = async (path, options) => {
    calls.push([path, options]);
    if (path === "/capture-batches/check-hashes") return [{ sha256: DIGEST, itemId: null, assetId: null }];
    if (path.startsWith("/v2/upload?")) {
      return { mode: "local", reservationId: "res-local", url: "/v2/uploads/res-local/content" };
    }
    if (path === "/v2/uploads/res-local/content") return null;
    return { saved_item_id: "item-local", duplicate: false };
  };

  await captureFile(request, "batch-1", "entry-1", file, {
    subtle: fakeSubtle(DIGEST),
    fetchImpl: async () => {
      throw new Error("should not call fetchImpl in local mode");
    },
  });

  assert.equal(calls[2][0], "/v2/uploads/res-local/content");
  assert.equal(calls[2][1].method, "PUT");
  assert.deepEqual(calls[2][1].headers, { "Content-Type": "image/webp" });
  assert.equal(calls[2][1].body, file);
});

test("large file uses multipart, retries failed part, and completes with ordered ETags", async () => {
  const size = PART_THRESHOLD + 4;
  const file = {
    name: "big.png",
    type: "image/png",
    size,
    async arrayBuffer() {
      return new ArrayBuffer(0);
    },
    slice(start, end) {
      return { start, end };
    },
  };
  const calls = [];
  const sleepCalls = [];
  let part2Attempts = 0;

  const request = async (path, options) => {
    calls.push([path, options]);
    if (path === "/capture-batches/check-hashes") return [{ sha256: DIGEST, itemId: null, assetId: null }];
    if (path.startsWith("/v2/upload/multipart?")) {
      return {
        mode: "multipart",
        reservationId: "res-mp",
        chunkSizeBytes: PART_THRESHOLD,
        parts: [
          { partNumber: 1, sizeBytes: PART_THRESHOLD, url: "https://r2.example/p1" },
          { partNumber: 2, sizeBytes: 4, url: "https://r2.example/p2" },
        ],
      };
    }
    if (path === "/v2/upload/multipart/complete") return null;
    return { saved_item_id: "item-mp", duplicate: false };
  };

  const fetchImpl = async (url) => {
    if (url.endsWith("/p1")) {
      return { ok: true, status: 200, headers: new Headers({ ETag: '"etag-1"' }) };
    }
    part2Attempts += 1;
    if (part2Attempts === 1) throw new Error("transient network drop");
    return { ok: true, status: 200, headers: new Headers({ ETag: '"etag-2"' }) };
  };

  const result = await captureFile(request, "batch-1", "entry-1", file, {
    subtle: fakeSubtle(DIGEST),
    fetchImpl,
    sleep: async (ms) => {
      sleepCalls.push(ms);
    },
  });

  assert.equal(result.saved_item_id, "item-mp");
  assert.equal(part2Attempts, 2);
  assert.deepEqual(sleepCalls, [500]);
  assert.deepEqual(JSON.parse(calls[2][1].body), {
    reservationId: "res-mp",
    parts: [
      { partNumber: 1, etag: '"etag-1"' },
      { partNumber: 2, etag: '"etag-2"' },
    ],
  });
});

test("rejected hash throws 422 without uploading", async () => {
  const file = new File(["bad"], "bad.png", { type: "image/png" });
  const request = async (path) => {
    if (path === "/capture-batches/check-hashes") return [{ sha256: DIGEST, itemId: null, assetId: null, rejected: true }];
    throw new Error(`unexpected call: ${path}`);
  };

  await assert.rejects(
    captureFile(request, "batch-1", "entry-1", file, { subtle: fakeSubtle(DIGEST) }),
    (error) => error.status === 422 && /safety checks/.test(error.message),
  );
});

test("multipart missing ETag throws CORS guidance error", async () => {
  const size = PART_THRESHOLD + 2;
  const file = {
    name: "big.png",
    type: "image/png",
    size,
    async arrayBuffer() {
      return new ArrayBuffer(0);
    },
    slice(start, end) {
      return { start, end };
    },
  };
  const request = async (path) => {
    if (path === "/capture-batches/check-hashes") return [{ sha256: DIGEST, itemId: null, assetId: null }];
    if (path.startsWith("/v2/upload/multipart?")) {
      return {
        mode: "multipart",
        reservationId: "res-mp",
        chunkSizeBytes: PART_THRESHOLD,
        parts: [{ partNumber: 1, sizeBytes: PART_THRESHOLD, url: "https://r2.example/p1" }],
      };
    }
    throw new Error(`unexpected call: ${path}`);
  };

  await assert.rejects(
    captureFile(request, "batch-1", "entry-1", file, {
      subtle: fakeSubtle(DIGEST),
      fetchImpl: async () => ({ ok: true, status: 200, headers: new Headers() }),
    }),
    /CORS.*ETag/i,
  );
});
