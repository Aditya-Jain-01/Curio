"use client";

import { useEffect, useRef, useState } from "react";
import { request } from "./resources";
import { hybridCard, mergeItemPages } from "./search-location.mjs";

async function loadPage({ mode, query, filters, legacy }, cursor, signal) {
  if (mode === "legacy") {
    const params = new URLSearchParams(legacy);
    if (cursor) params.set("after", cursor);
    const data = await request(`/saved-items/page?${params}`, { signal });
    return { items: data.items, nextCursor: data.next_cursor, mode };
  }
  const path = mode === "search" ? "/v2/search" : "/v2/resources/filter";
  try {
    const data = await request(path, {
      method: "POST", signal, headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ ...filters, ...(mode === "search" ? { query } : {}), cursor, limit: 20 }),
    });
    if (mode === "search" && !cursor && data.total === 0 && !filters.color) {
      return loadPage({ mode: "legacy", legacy }, cursor, signal);
    }
    return { items: mode === "search" ? data.hits.map(hybridCard) : data.items, nextCursor: data.nextCursor, mode };
  } catch (error) {
    if (error.status === 503 && !cursor && !filters.color) {
      return loadPage({ mode: "legacy", legacy }, cursor, signal);
    }
    throw error;
  }
}

export function useBrowsePages(config, cursors) {
  const [revision, setRevision] = useState(0);
  const [state, setState] = useState(null);
  const cache = useRef({ key: "", pages: [] });
  const configKey = JSON.stringify(config);
  const trailKey = JSON.stringify(cursors);
  const key = `${revision}:${configKey}`;

  useEffect(() => {
    const reload = () => setRevision((value) => value + 1);
    window.addEventListener("curio:saved-items-changed", reload);
    return () => window.removeEventListener("curio:saved-items-changed", reload);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    const configuration = JSON.parse(configKey);
    const trail = [null, ...JSON.parse(trailKey)];
    const saved = cache.current.key === key ? cache.current.pages : [];
    const pages = [];
    let refreshTimer;

    async function load() {
      try {
        for (const [index, cursor] of trail.entries()) {
          const cached = saved[index];
          const keep = cached?.cursor === cursor && pages.every((page, offset) => page === saved[offset]);
          const mode = pages[0]?.mode ?? configuration.mode;
          const page = keep ? cached : { ...await loadPage({ ...configuration, mode }, cursor, controller.signal), cursor };
          if (controller.signal.aborted) return;
          pages.push(page);
        }
        cache.current = { key, pages };
        const items = mergeItemPages(pages);
        setState({ configKey, trailKey, items, nextCursor: pages.at(-1).nextCursor });
        if (items.some((item) => item.image_access === "pending")) {
          refreshTimer = setTimeout(() => setRevision((value) => value + 1), 2000);
        }
      } catch (error) {
        if (!controller.signal.aborted) setState((current) => ({ ...(current?.configKey === configKey ? current : {}), configKey, trailKey, error: error.message }));
      }
    }

    load();
    return () => { controller.abort(); clearTimeout(refreshTimer); };
  }, [configKey, key, trailKey]);

  const result = state?.configKey === configKey ? state : {};
  return {
    data: result.items ? { items: result.items, next_cursor: result.nextCursor } : null,
    loading: result.trailKey !== trailKey,
    error: result.error,
    reload: () => setRevision((value) => value + 1),
  };
}
