export const PART_THRESHOLD = 8 * 1024 * 1024;
export const ACCEPTED_TYPES = ["image/png", "image/jpeg", "image/webp", "image/gif"];
export const MAX_BYTES = 256 * 1024 * 1024;

export async function sha256Hex(file, subtle = globalThis.crypto.subtle) {
  const bytes = await subtle.digest("SHA-256", await file.arrayBuffer());
  return Array.from(new Uint8Array(bytes), (byte) => byte.toString(16).padStart(2, "0")).join("");
}

async function putPartWithRetry(part, blob, { fetchImpl, sleep, retries }) {
  for (let attempt = 0; ; attempt += 1) {
    try {
      const response = await fetchImpl(part.url, { method: "PUT", body: blob });
      if (!response.ok) {
        const error = new Error(`Upload part ${part.partNumber} failed (${response.status}).`);
        error.status = response.status;
        throw error;
      }
      const etag = response.headers?.get("ETag");
      if (!etag) {
        throw new Error(
          `Upload part ${part.partNumber} succeeded without an ETag header. Ensure R2 CORS exposes ETag.`,
        );
      }
      return { partNumber: part.partNumber, etag };
    } catch (error) {
      if (attempt >= retries || /without an ETag header/.test(error.message)) throw error;
      await sleep(500 * 2 ** attempt);
    }
  }
}

export async function uploadBytes(
  request,
  file,
  digest,
  {
    fetchImpl = fetch,
    sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
    retries = 3,
  } = {},
) {
  const params = new URLSearchParams({
    filename: file.name,
    mimeType: file.type,
    sizeBytes: String(file.size),
    sha256: digest,
  });
  const endpoint = file.size > PART_THRESHOLD ? "/v2/upload/multipart" : "/v2/upload";
  const reservation = await request(`${endpoint}?${params}`);

  if (reservation.mode === "r2") {
    const response = await fetchImpl(reservation.url, {
      method: "PUT",
      headers: reservation.headers,
      body: file,
    });
    if (!response.ok) {
      throw Object.assign(new Error(`Direct upload failed (${response.status}).`), { status: response.status });
    }
  } else if (reservation.mode === "local") {
    await request(reservation.url, {
      method: "PUT",
      headers: { "Content-Type": file.type },
      body: file,
    });
  } else if (reservation.mode === "multipart") {
    const parts = [];
    for (const part of reservation.parts) {
      const start = (part.partNumber - 1) * reservation.chunkSizeBytes;
      const chunk = file.slice(start, start + part.sizeBytes);
      parts.push(await putPartWithRetry(part, chunk, { fetchImpl, sleep, retries }));
    }
    await request("/v2/upload/multipart/complete", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ reservationId: reservation.reservationId, parts }),
    });
  } else {
    throw new Error(`Unsupported upload mode: ${reservation.mode}`);
  }

  return reservation.reservationId;
}

export async function captureFile(request, batchId, entryId, file, deps = {}) {
  const digest = await sha256Hex(file, deps.subtle);
  const [match] = await request("/capture-batches/check-hashes", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ hashes: [digest] }),
  });

  if (match?.rejected) {
    throw Object.assign(new Error("This image did not pass safety checks"), { status: 422 });
  }

  const commitBody = match?.itemId
    ? { sha256: digest }
    : { reservationId: await uploadBytes(request, file, digest, deps) };

  return request(`/capture-batches/${batchId}/entries/${entryId}/commit`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(commitBody),
  });
}
