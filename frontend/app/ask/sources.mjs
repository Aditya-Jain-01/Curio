export const ASK_PAGE_LIMIT = 20;
export const MAX_ATTACHED = 100;

export function askSourcesPath(scope, after = "") {
  const params = new URLSearchParams({
    category: scope,
    limit: String(ASK_PAGE_LIMIT),
    metadata_only: "true",
  });
  if (after) params.set("after", after);
  return `/saved-items/page?${params}`;
}

export function toggleAttachment(current, id, checked) {
  if (!checked) return current.filter((itemId) => itemId !== id);
  if (current.includes(id) || current.length >= MAX_ATTACHED) return current;
  return [...current, id];
}

export function resetAskScope(nextScope) {
  return { scope: nextScope, after: "", attached: [] };
}

export function queryPassages(request, { question, scope, attached }) {
  return request("/saved-items/passages", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question, category: scope, attached_ids: attached }),
  });
}
