"use client";

import Link from "next/link";
import { useEffect, useMemo, useRef, useState } from "react";
import { exploreCategories, graphConnections, matchingItems, relationBetween } from "./connections.mjs";
import { exploreSourceHref } from "./location.mjs";
import styles from "./explore.module.css";

const graphLimit = 9;
const mediaLabels = {
  note: "Note",
  image: "Image",
  video: "Video",
  youtube_video: "YouTube video",
  youtube_short: "YouTube Short",
  instagram_reel: "Instagram Reel",
  article: "Article",
  link: "Link",
};
const layouts = [
  [[50, 48]],
  [[28, 36], [72, 65]],
  [[51, 21], [24, 64], [77, 67]],
  [[23, 25], [72, 21], [28, 70], [76, 75]],
  [[23, 25], [73, 23], [51, 48], [25, 74], [76, 79]],
  [[17, 23], [48, 19], [82, 25], [18, 73], [51, 65], [80, 76]],
  [[17, 18], [50, 16], [81, 22], [26, 51], [73, 50], [23, 79], [76, 82]],
  [[17, 18], [48, 14], [81, 20], [27, 49], [73, 49], [16, 80], [46, 77], [81, 81]],
  [[17, 18], [49, 14], [81, 20], [22, 49], [52, 47], [82, 52], [17, 80], [48, 77], [78, 81]],
];

function Icon({ name, size = 18 }) {
  const paths = {
    graph: <><path d="m6 8 5-4m3 2 4 10m-10-5 8 6" /><circle cx="5" cy="10" r="2.5" /><circle cx="13" cy="4" r="2.5" /><circle cx="18" cy="18" r="2.5" /></>,
    list: <><path d="M9 6h11M9 12h11M9 18h11" /><path d="M4 6h.1M4 12h.1M4 18h.1" strokeWidth="2.8" /></>,
    search: <><circle cx="10.5" cy="10.5" r="5.5" /><path d="m15 15 4 4" /></>,
    plus: <path d="M12 5v14M5 12h14" />,
    minus: <path d="M5 12h14" />,
    reset: <><path d="M4 10a8 8 0 1 1 1.5 7M4 10V4m0 6h6" /></>,
    arrow: <path d="M5 12h14m-6-6 6 6-6 6" />,
    note: <><path d="M6 3h8l4 4v14H6zM13 3v5h5M9 12h6m-6 4h6" /></>,
    image: <><rect x="4" y="5" width="16" height="14" rx="2" /><path d="m5 16 5-5 4 4 2-2 3 3" /><circle cx="15.5" cy="9" r="1" /></>,
    link: <><path d="m10 14 4-4m-6 2-2 2a3 3 0 0 0 4 4l2-2m0-8 2-2a3 3 0 0 1 4 4l-2 2" /></>,
  };
  return <svg width={size} height={size} viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.55" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">{paths[name]}</svg>;
}

function itemTitle(item) {
  return item.title || item.original_filename || item.note?.trim() || item.url || "Untitled item";
}

function itemType(item) {
  return mediaLabels[item.media_type] || mediaLabels[item.kind] || "Saved item";
}

function itemIcon(item) {
  return ["image", "note", "link"].includes(item.kind) ? item.kind : "link";
}

function edgeId({ from, to }) {
  return [from.saved_item_id, to.saved_item_id].sort().join(":");
}

function belongsTo(edge, item) {
  return Boolean(edge && item && (edge.from === item || edge.to === item));
}

function graphPath([fromX, fromY], [toX, toY]) {
  const middleX = (fromX + toX) * 5;
  return `M ${fromX * 10} ${fromY * 10} C ${middleX} ${fromY * 10}, ${middleX} ${toY * 10}, ${toX * 10} ${toY * 10}`;
}

function Graph({ items, connections, selectedItem, selectedEdge, onItem, onEdge, zoom, scroller }) {
  const positions = layouts[items.length - 1];
  const coordinates = new Map(items.map((item, index) => [item, positions[index]]));
  const displayedEdges = connections.filter((edge) => edge !== selectedEdge);
  if (selectedEdge) displayedEdges.push(selectedEdge);

  return (
    <div className={styles.scroller} ref={scroller} tabIndex={0} aria-label="Scrollable connections graph">
      <div className={styles.board} style={{ "--zoom": zoom / 100 }}>
        <svg className={styles.lines} viewBox="0 0 1000 1000" preserveAspectRatio="none" aria-label="Connections">
          {displayedEdges.map((edge) => {
            const name = `Connection between ${itemTitle(edge.from)} and ${itemTitle(edge.to)}`;
            const active = edge === selectedEdge;
            const path = graphPath(coordinates.get(edge.from), coordinates.get(edge.to));
            return (
              <g
                key={edgeId(edge)}
                className={styles.edge}
                data-active={active}
                role="button"
                aria-label={name}
                aria-pressed={active}
                tabIndex={0}
                onClick={() => onEdge(edge)}
                onKeyDown={(event) => {
                  if (event.key === "Enter" || event.key === " ") {
                    event.preventDefault();
                    onEdge(edge);
                  }
                }}
              >
                <path d={path} className={styles.edgeTarget} vectorEffect="non-scaling-stroke" />
                <path d={path} className={styles.edgeLine} vectorEffect="non-scaling-stroke" />
              </g>
            );
          })}
        </svg>
        {items.map((item) => {
          const [x, y] = coordinates.get(item);
          return (
            <button
              className={styles.node}
              key={item.saved_item_id}
              style={{ left: `${x}%`, top: `${y}%` }}
              aria-pressed={selectedItem === item || belongsTo(selectedEdge, item)}
              onClick={() => onItem(item)}
              title={itemTitle(item)}
            >
              <span className={styles.nodeType}><Icon name={itemIcon(item)} size={14} />{itemType(item)}</span>
              <strong>{itemTitle(item)}</strong>
              {item.category && <span className={styles.nodeCategory}>{item.category}</span>}
            </button>
          );
        })}
      </div>
    </div>
  );
}

function SourceCard({ item, evidence, side, location }) {
  return (
    <div className={styles.source}>
      <span className={styles.nodeType}><Icon name={itemIcon(item)} size={15} />{itemType(item)}</span>
      <h3>{itemTitle(item)}</h3>
      {evidence && (
        <ul className={styles.evidence}>
          {evidence.map((match) => (
            <li key={`${match.field}:${match[side]}`}><span>{match.field}</span> {match[side]}</li>
          ))}
        </ul>
      )}
      <Link className={styles.sourceLink} href={exploreSourceHref(item.saved_item_id, location)}>
        View source <Icon name="arrow" size={15} />
      </Link>
    </div>
  );
}

function Inspector({ edge, item, related, onEdge, location }) {
  const tagCount = edge?.evidence.filter(({ field }) => field === "Tag").length ?? 0;
  const category = edge?.evidence.find(({ field }) => field === "Category");
  const reasons = [
    tagCount > 0 && `share ${tagCount} ${tagCount === 1 ? "tag" : "tags"}`,
    category && `are both in ${category.from}`,
  ].filter(Boolean);

  return (
    <aside className={styles.inspector} aria-labelledby="explore-inspector-title">
      <div className={styles.inspectorHeading}>
        <span className={styles.inspectorIcon}><Icon name="graph" /></span>
        <h2 id="explore-inspector-title">{edge || !item ? "Selected connection" : "Selected source"}</h2>
      </div>
      {edge ? (
        <>
          <div className={styles.reason}>
            <h3>Why they connect</h3>
            <p>These sources {reasons.join(" and ")}.</p>
          </div>
          <h3 className={styles.evidenceHeading}>Matching evidence</h3>
          <SourceCard item={edge.from} evidence={edge.evidence} side="from" location={location} />
          <SourceCard item={edge.to} evidence={edge.evidence} side="to" location={location} />
        </>
      ) : item ? (
        <>
          <SourceCard item={item} location={location} />
          <h3 className={styles.evidenceHeading}>Connections</h3>
          {related.length ? (
            <ul className={styles.related}>
              {related.map((relation) => (
                <li key={edgeId(relation)}>
                  <button onClick={() => onEdge(relation)}>
                    {itemTitle(relation.from === item ? relation.to : relation.from)} <Icon name="arrow" size={15} />
                  </button>
                </li>
              ))}
            </ul>
          ) : <p className={styles.hint}>No shared tags or categories in this view.</p>}
        </>
      ) : (
        <p className={styles.hint}>Select a source or a line to inspect a connection.</p>
      )}
    </aside>
  );
}

export default function Explore({ initial }) {
  const [resource, setResource] = useState({ items: null, error: "" });
  const [revision, setRevision] = useState(0);
  const [category, setCategory] = useState(initial.category);
  const [search, setSearch] = useState(initial.search);
  const [view, setView] = useState(initial.view);
  const [zoom, setZoom] = useState(initial.zoom);
  const [selection, setSelection] = useState(initial.selection);
  const scroller = useRef(null);

  useEffect(() => {
    function refresh() { setRevision((value) => value + 1); }
    window.addEventListener("curio:saved-items-changed", refresh);
    return () => window.removeEventListener("curio:saved-items-changed", refresh);
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    async function loadItems() {
      try {
        const response = await fetch("/api/saved-items", { cache: "no-store", signal: controller.signal });
        if (!response.ok) throw new Error("Unable to load sources.");
        const items = await response.json();
        if (!Array.isArray(items)) throw new Error("Unable to load sources.");
        if (!controller.signal.aborted) setResource({ items, error: "" });
      } catch {
        if (!controller.signal.aborted) setResource({ items: null, error: "Unable to load sources." });
      }
    }
    loadItems();
    return () => controller.abort();
  }, [revision]);

  const categories = useMemo(() => exploreCategories(resource.items ?? []), [resource.items]);
  const filtered = useMemo(() => matchingItems(resource.items ?? [], search, category), [resource.items, search, category]);
  const graphItems = useMemo(() => filtered.slice(0, graphLimit), [filtered]);
  const connections = useMemo(() => graphConnections(graphItems), [graphItems]);
  const visible = view === "graph" ? graphItems : filtered;
  const selectedItem = visible.find((item) => item.saved_item_id === selection?.item);
  const graphEdge = connections.find((edge) => edgeId(edge) === selection?.edge);
  const listEdge = view === "list" && selection?.edge
    ? selection.edge.split(":").map((id) => visible.find((item) => item.saved_item_id === id))
    : [];
  const selectedEdge = selection
    ? graphEdge ?? (listEdge.every(Boolean) && listEdge.length === 2 ? relationBetween(...listEdge) : null)
    : connections[0];
  const related = !selectedItem
    ? []
    : view === "graph"
      ? connections.filter((edge) => belongsTo(edge, selectedItem))
      : visible.map((item) => relationBetween(selectedItem, item)).filter(Boolean);

  function changeScope(setValue, value) {
    setValue(value);
    setSelection(null);
  }

  function selectItem(item) {
    setSelection({ item: item.saved_item_id });
  }

  function selectEdge(edge) {
    setSelection({ edge: edgeId(edge) });
  }

  function resetZoom() {
    setZoom(100);
    scroller.current?.scrollTo(0, 0);
  }

  return (
    <div className={styles.explore}>
      <h1 className={styles.title}>Connections</h1>
      <div className={styles.toolbar} aria-label="Explore controls">
        <label className={styles.scope}>
          <span>Scope</span>
          <select value={category} onChange={(event) => changeScope(setCategory, event.target.value)}>
            <option value="">All sources</option>
            {categories.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>
        <label className={styles.search}>
          <Icon name="search" />
          <input
            type="search"
            aria-label="Search sources"
            placeholder="Search sources"
            value={search}
            onChange={(event) => changeScope(setSearch, event.target.value)}
          />
        </label>
        <div className={styles.viewGroup} role="group" aria-label="View">
          <button aria-pressed={view === "graph"} onClick={() => changeScope(setView, "graph")}><Icon name="graph" size={16} /> Graph</button>
          <button aria-pressed={view === "list"} onClick={() => changeScope(setView, "list")}><Icon name="list" size={16} /> List</button>
        </div>
        <div className={styles.zoomGroup} role="group" aria-label="Graph zoom">
          <button aria-label="Zoom out" disabled={view !== "graph" || zoom === 70} onClick={() => setZoom((value) => Math.max(70, value - 15))}>
            <Icon name="minus" size={17} />
          </button>
          <output aria-label="Zoom level">{zoom}%</output>
          <button aria-label="Zoom in" disabled={view !== "graph" || zoom === 160} onClick={() => setZoom((value) => Math.min(160, value + 15))}>
            <Icon name="plus" size={17} />
          </button>
          <button aria-label="Reset zoom" title="Reset zoom" disabled={view !== "graph"} onClick={resetZoom}>
            <Icon name="reset" size={17} />
          </button>
        </div>
      </div>
      <div className={styles.workspace}>
        <section className={styles.stage} aria-label={view === "graph" ? "Connections graph" : "Sources list"}>
          {resource.error ? (
            <div className={styles.empty}>
              <p role="alert">{resource.error}</p>
              <button className={styles.retry} onClick={() => {
                setResource({ items: null, error: "" });
                setRevision((value) => value + 1);
              }}>Try again</button>
            </div>
          ) : !resource.items ? (
            <p className={styles.empty} role="status">Loading sources…</p>
          ) : !filtered.length ? (
            <div className={styles.empty}>
              <Icon name="graph" size={30} />
              {resource.items.length ? (
                <><p>No sources match your filters.</p><button className={styles.retry} onClick={() => {
                  changeScope(setCategory, "");
                  changeScope(setSearch, "");
                }}>Clear filters</button></>
              ) : (
                <p>Save sources with shared tags or categories to see connections here.</p>
              )}
            </div>
          ) : view === "graph" ? (
            <Graph items={graphItems} connections={connections} selectedItem={selectedItem} selectedEdge={selectedEdge}
              onItem={selectItem} onEdge={selectEdge} zoom={zoom} scroller={scroller} />
          ) : (
            <ul className={styles.list}>
              {filtered.map((item) => (
                <li key={item.saved_item_id}>
                  <button onClick={() => selectItem(item)} aria-pressed={selectedItem === item || belongsTo(selectedEdge, item)}>
                    <span className={styles.listIcon}><Icon name={itemIcon(item)} /></span>
                    <span><strong>{itemTitle(item)}</strong><small>{itemType(item)}{item.category ? ` / ${item.category}` : ""}</small></span>
                    <Icon name="arrow" size={17} />
                  </button>
                </li>
              ))}
            </ul>
          )}
          {view === "graph" && filtered.length > graphItems.length && (
            <button className={styles.graphLimit} onClick={() => changeScope(setView, "list")}>
              Showing {graphItems.length} of {filtered.length} sources · View all
            </button>
          )}
        </section>
        <Inspector edge={selectedEdge} item={selectedItem} related={related} onEdge={selectEdge}
          location={{ category, search, view, zoom, selection }} />
      </div>
    </div>
  );
}
