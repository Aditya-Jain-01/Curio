"use client";

import { useCallback, useEffect, useState } from "react";

const savedItems = "/saved-items";

export async function request(path, options) {
  const response = await fetch(`/api${path}`, { cache: "no-store", ...options });
  if (response.status === 204) return null;
  const data = await response.json().catch(() => null);
  if (response.ok && data !== null) return data;
  const detail = data?.detail;
  const message = typeof detail === "string" ? detail : detail?.message;
  throw Object.assign(new Error(message || `Request failed (${response.status}).`), { detail, status: response.status });
}

export function useResource(path, pollEnrichment = false) {
  const [resource, setResource] = useState(null);
  const [revision, setRevision] = useState(0);
  const reload = useCallback(() => setRevision((value) => value + 1), []);

  useEffect(() => {
    if (!path || (!path.startsWith(savedItems) && !path.startsWith("/capture-batches/"))) return;
    window.addEventListener("curio:saved-items-changed", reload);
    return () => window.removeEventListener("curio:saved-items-changed", reload);
  }, [path, reload]);

  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    let timer;
    async function load() {
      try {
        const data = await request(path, { signal: controller.signal });
        if (controller.signal.aborted) return;
        setResource({ path, data });
        const needsPoll = typeof pollEnrichment === "function" ? pollEnrichment(data) :
          pollEnrichment && ["pending", "processing"].includes(data.enrichment_status);
        if (needsPoll) {
          timer = setTimeout(load, 2000);
        }
      } catch (error) {
        if (!controller.signal.aborted) setResource({ path, error: error.message });
      }
    }
    load();
    return () => {
      controller.abort();
      clearTimeout(timer);
    };
  }, [path, pollEnrichment, revision]);

  return {
    data: path && resource?.path === path ? resource.data : null,
    error: path && resource?.path === path ? resource.error : null,
    reload,
  };
}
