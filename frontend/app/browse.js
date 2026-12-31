"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import InboxBatch from "./inbox-batch";
import { FolderNavigation } from "./folders";
import { mediaLabels, useResource } from "./library";
import { useBrowsePages } from "./browse-pages";
import { browseLocation, highlightExcerpt, hybridFilters, locationParams, searchResultId } from "./search-location.mjs";

export function sourceTitle(item) {
  return item.title || item.original_filename || item.note || item.url || "Untitled item";
}

function ItemPreview({ item, search }) {
  const [failed, setFailed] = useState(false);
  if (item.kind === "image" && !failed && (!item.image_access || item.image_access === "ready")) {
    const position = item.ocr_match?.position ?? 0;
    const sized = position === 0 && item.image_width && item.image_height;
    return (
      <span className={search ? "search-thumbnail" : "artifact-image"} aria-hidden="true">
        <img
          src={`/api${item.thumbnail || `/saved-items/${encodeURIComponent(item.saved_item_id)}/images/${position}?tier=sm`}`}
          width={sized ? item.image_width : undefined}
          height={sized ? item.image_height : undefined}
          alt="" loading="lazy" onError={() => setFailed(true)}
        />
      </span>
    );
  }
  if (!search && item.kind === "note" && item.note) {
    return <span className="artifact-note" aria-hidden="true"><span>{item.note}</span></span>;
  }
  return <span className="media-tile artifact-preview" data-media={item.media_type} aria-hidden="true" />;
}

function excerpt(item, query) {
  if (item.searchMatch) return { ...highlightExcerpt(item.searchMatch.text, query), label: item.searchMatch.label };
  query = query.trim().replace(/^"([^"]+)"$/, "$1");
  if (!query) return null;
  const fields = [
    ["Extracted text (OCR)", item.ocr_match?.raw_text],
    ["Note", item.note], ["Description", item.description], ["Title", item.title],
    ["Filename", item.original_filename], ["Tags", item.tags?.join(", ")],
    ["Category", item.category], ["URL", item.url], ["Linked metadata", item.linked_match],
  ];
  for (const [label, value] of fields) {
    const index = value?.toLowerCase().indexOf(query.toLowerCase()) ?? -1;
    if (index < 0) continue;
    const start = Math.max(0, index - 55);
    const end = Math.min(value.length, index + query.length + 72);
    return { label, start: (start ? "…" : "") + value.slice(start, index), match: value.slice(index, index + query.length), end: value.slice(index + query.length, end) + (end < value.length ? "…" : "") };
  }
  return null;
}

const one = (value) => typeof value === "string" ? value : "";
const colors = { Black: "212121", White: "f5f5f5", Gray: "808080", Red: "d43333", Orange: "ed831d", Yellow: "e5c726", Green: "399a4f", Blue: "306ac5", Purple: "7e52b2", Pink: "d56a98" };

function rememberResult(event) {
  if (event.defaultPrevented || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
  window.history.replaceState(window.history.state, "", `#${event.currentTarget.id}`);
}

export default function Browse({ filters = {}, search = false, collections = false, home = false }) {
  const router = useRouter();
  const { q, kind, tag, folder, color, cursors } = browseLocation(filters);
  const category = one(filters.category);
  const batch = category === "inbox" && /^[0-9a-f-]{36}$/i.test(one(filters.batch)) ? filters.batch : "";
  const view = ["list", "masonry"].includes(filters.view) ? filters.view : "grid";
  const sort = ["oldest", "title"].includes(filters.sort) ? filters.sort : "newest";
  const path = search ? "/search" : collections ? "/collections" : home ? "/" : "/library";
  const isLibrary = path === "/library";
  const review = isLibrary && filters.review === "tags" ? "tags" : "";
  const folders = useResource(isLibrary || search ? "/folders" : null);
  const facets = useResource("/saved-items/facets");
  const after = one(filters.after);
  const legacy = locationParams({ q: q.trim().replace(/^"([^"]+)"$/, "$1").slice(0, 500), category, kind, tag, folder, review, sort, after }).toString();
  const mode = after || (!search && (q || sort !== "newest" || review)) ? "legacy" : search && q.trim() ? "search" : "filter";
  const source = useBrowsePages({ mode, query: q, filters: hybridFilters({ kind, tag, folder, category, color }), legacy }, cursors);
  const searchInput = useRef(null);
  const restoredHash = useRef("");
  const pendingFilters = useRef(null);
  useEffect(() => {
    const pending = pendingFilters.current;
    if (pending && (pending.q !== q ||
      (pending.kind === kind && pending.category === category && pending.tag === tag && pending.folder === folder && pending.color === color))) {
      pendingFilters.current = null;
    }
  }, [q, category, kind, tag, folder, color]);
  useEffect(() => {
    const hash = window.location.hash;
    if (source.loading || (!source.data && !source.error) || !hash.startsWith("#result-") || hash === restoredHash.current) return;
    restoredHash.current = hash;
    const result = document.getElementById(hash.slice(1));
    (result || searchInput.current)?.focus({ preventScroll: true });
    result?.scrollIntoView({ block: "nearest" });
  }, [source.loading, source.data, source.error]);
  const categories = facets.data?.categories ?? [];
  const tags = new Map((facets.data?.tags ?? []).map((label) => [label.toLowerCase(), label]));
  if (tag && !tags.has(tag.toLowerCase())) tags.set(tag.toLowerCase(), tag);
  const entries = source.data?.items ?? [];

  function href(nextPath, overrides = {}) {
    const params = locationParams({ q, category, kind, tag, folder, color, review, view: view === "grid" ? "" : view, sort: sort === "newest" ? "" : sort, ...overrides });
    if (batch && params.get("category") === "inbox") params.set("batch", batch);
    return params.size ? `${nextPath}?${params}` : nextPath;
  }

  function changeFilter(name, value) {
    if (!search) {
      router.push(href(path, { [name]: value }));
      return;
    }
    const previous = pendingFilters.current?.q === q ? pendingFilters.current : { q, kind, category, tag, folder, color };
    const next = { ...previous, [name]: value };
    pendingFilters.current = next;
    router.push(href(path, next));
  }

  const selectedFolder = folders.data?.find((entry) => entry.id === folder);
  const title = review ? "Tag review" : search ? "Search" : collections ? "Collections" : folder ? selectedFolder?.name || "Folder" :
    category === "inbox" ? "Inbox" : category || (home ? "Home" : "Library");
  const origin = search ? "search" : collections ? "collections" : home ? "home" : "library";
  const itemLink = (item, extras) => href(`/items/${encodeURIComponent(item.saved_item_id)}`, { from: origin, after, cursor: cursors, ...extras });

  return (
    <section className={`browse-shell${search ? " search-screen" : ""}`}>
      <div className="browse-heading"><h1>{title}</h1></div>
      {isLibrary && <FolderNavigation folder={folder} resource={folders} />}
      {category === "inbox" && <InboxBatch batchId={batch} />}
      <div className="browse-tools">
        {!search && (
          <nav className="collection-tabs" aria-label="Library views">
            <Link href={href(path, { category: "", folder: "", review: "" })} aria-current={!category && !folder && !review ? "page" : undefined}>{collections ? "All collections" : "Recent"}</Link>
            <Link href={href("/library", { category: "inbox", folder: "", review: "" })} aria-current={category === "inbox" ? "page" : undefined}>Inbox{facets.data ? ` ${facets.data.inbox_count}` : ""}</Link>
            {isLibrary && <Link href="/library?review=tags" aria-current={review ? "page" : undefined}>Review tags</Link>}
            {categories.map((name) => <Link key={name} href={href(path, { category: name, folder: "", review: "" })} aria-current={category === name ? "page" : undefined}>{name}</Link>)}
          </nav>
        )}
        <form className="browse-search" key={q} action="/search">
          <input ref={searchInput} autoFocus={search && !q} type="search" name="q" maxLength={1000} defaultValue={q} aria-label="Search library" placeholder={search ? "Search saved items and their text" : "Search library, notes, tags…"} />
          {category && <input type="hidden" name="category" value={category} />}
          {kind && <input type="hidden" name="kind" value={kind} />}
          {tag && <input type="hidden" name="tag" value={tag} />}
          {folder && <input type="hidden" name="folder" value={folder} />}
          {color && <input type="hidden" name="color" value={color} />}
          <button type="submit" className="secondary">Search</button>
        </form>
        {!search && <nav className="view-tabs" aria-label="Library layout">{["grid", "list", "masonry"].map((value) => (
          <Link key={value} href={href(path, { view: value === "grid" ? "" : value })} aria-current={view === value ? "page" : undefined}>{value[0].toUpperCase() + value.slice(1)}</Link>
        ))}</nav>}
        <select aria-label="Filter by kind" value={kind} onChange={(event) => changeFilter("kind", event.target.value)}>
          <option value="">All kinds</option>
          {Object.entries(mediaLabels).map(([key, label]) => <option key={key} value={key}>{label}</option>)}
        </select>
        {search ? (
          <select aria-label="Filter by collection" value={category} onChange={(event) => changeFilter("category", event.target.value)}>
            <option value="">All collections</option><option value="inbox">Inbox</option>
            {categories.map((name) => <option key={name}>{name}</option>)}
          </select>
        ) : (
          <select aria-label="Sort items" value={sort} onChange={(event) => router.push(href(path, { sort: event.target.value === "newest" ? "" : event.target.value }))}>
            <option value="newest">Newest first</option><option value="oldest">Oldest first</option><option value="title">Title A–Z</option>
          </select>
        )}
        <select aria-label="Filter by tag" value={tag.toLowerCase()} onChange={(event) => changeFilter("tag", event.target.value)}>
          <option value="">All tags</option>
          {[...tags].sort((a, b) => a[1].localeCompare(b[1])).map(([key, label]) => (
            <option value={key} key={key}>{label}</option>
          ))}
        </select>
        {search && (folder || folders.data?.length > 0) && (
          <select aria-label="Filter by folder" value={folder} onChange={(event) => changeFilter("folder", event.target.value)}>
            <option value="">All folders</option>
            {folder && !selectedFolder && <option value={folder}>Selected folder</option>}
            {folders.data?.map((entry) => <option value={entry.id} key={entry.id}>{entry.name}</option>)}
          </select>
        )}
        {search && <div className="search-colors" role="group" aria-label="Dominant color">
          <button type="button" className="secondary" aria-pressed={!color} onClick={() => changeFilter("color", "")}>Any color</button>
          {Object.entries(colors).map(([name, value]) => (
            <button key={value} type="button" className="secondary color-swatch" aria-label={name}
              title={name} aria-pressed={color === value} onClick={() => changeFilter("color", value)}>
              <span aria-hidden="true" style={{ backgroundColor: `#${value}` }} />
            </button>
          ))}
        </div>}
      </div>
      {review && <div className="actions">
        <button className="secondary" type="button" onClick={source.reload}>Refresh suggestions</button>
        <Link href="/automation">Automation rules</Link>
      </div>}
      {source.error && <p role="alert" className="panel feedback">{source.error} <button className="secondary" onClick={source.reload}>Retry</button></p>}
      {!source.data && !source.error && <p role="status">Loading saved items…</p>}
      {search && source.data && <p className="search-count" role="status">{q || kind || category || tag || folder || color
        ? `${entries.length} ${entries.length === 1 ? "result" : "results"}${source.data.next_cursor ? " loaded" : ""}`
        : "Recent items"}</p>}
      {source.data && !entries.length && <p className="panel">{search && q ? "No results match your search. Try a different term or clear a filter." : q || kind || category || tag || color ? "No items match these filters." : review ? "No tag suggestions to review." : folder ? "Add a saved item to this folder from its details." : "Capture a file, link, or note to start your library."}</p>}
      <ul className="artifact-list" data-layout={search ? "results" : view}>
        {entries.map((item) => {
          const match = search ? excerpt(item, q) : null;
          const region = item.searchMatch?.region ?? item.ocr_match?.id;
          const hasBox = item.searchMatch?.hasBox ?? Boolean(item.ocr_match?.bounding_box);
          const target = region ? { match: "ocr", region } : item.searchMatch?.note ? { match: "note" } : {};
          const status = ["pending", "processing"].includes(item.enrichment_status) ? "Processing" : item.enrichment_status === "failed" ? "Failed" : "Ready";
          return (
            <li key={item.saved_item_id} className="artifact-card">
              <Link id={searchResultId(item.saved_item_id)} onClick={rememberResult} className="artifact-link" href={itemLink(item, target)}>
                <ItemPreview key={item.ocr_match?.position ?? 0} item={item} search={search} />
                <span className="artifact-info">
                  <strong>{sourceTitle(item)}</strong>
                  {match && <span className="result-excerpt">{match.start}{match.match && <mark>{match.match}</mark>}{match.end}</span>}
                  <span className="artifact-meta">
                    <span>{mediaLabels[item.media_type] ?? item.kind}{item.category ? ` · ${item.category}` : ""}</span>
                    {search && match ? <span className="status-chip">{match.label}</span> : <span className="status-chip" data-status={status}>{status}</span>}
                  </span>
                </span>
              </Link>
              {search && hasBox && region && (
                <Link id={searchResultId(item.saved_item_id, "region")} onClick={rememberResult} className="open-match" href={itemLink(item, { ...target, via: "region" })}>Open matched region</Link>
              )}
            </li>
          );
        })}
      </ul>
      {(after || (source.data?.next_cursor && !cursors.includes(source.data.next_cursor))) && <nav className="actions" aria-label="Result pages">
        {after && <Link href={href(path)}>First page</Link>}
        {source.data?.next_cursor && !cursors.includes(source.data.next_cursor) && <button type="button" className="secondary" disabled={source.loading}
          onClick={() => router.replace(href(path, { after, cursor: [...cursors, source.data.next_cursor] }), { scroll: false })}>
          {source.loading ? "Loading more…" : "Load more"}
        </button>}
      </nav>}
    </section>
  );
}
