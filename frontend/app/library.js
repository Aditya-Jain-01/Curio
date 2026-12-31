"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { ItemFolders } from "./folders";
import ItemAssistant from "./item-assistant";
import { request, useResource } from "./resources";

const savedItems = "/saved-items";
export const mediaLabels = {
  note: "Note",
  image: "Image",
  video: "Video",
  youtube_video: "YouTube video",
  youtube_short: "YouTube Short",
  instagram_reel: "Instagram Reel",
  article: "Article",
  link: "Link",
};

export { request, useResource } from "./resources";

function Feedback({ message, error = false }) {
  return <p className="feedback" role={error ? "alert" : "status"}>{message}</p>;
}

function OriginalLink({ path }) {
  return <a href={`/api${path}`} target="_blank" rel="noreferrer">Open original</a>;
}

function ItemMetadata({ item, suggestions, onSave, onDismissTag, busy, reviewTags }) {
  const fields = ["title", "description", "category"];
  const [edits, setEdits] = useState({});
  const draft = Object.fromEntries(fields.map((field) => [field, edits[field] ?? item[field] ?? ""]));
  const tags = edits.tags ?? item.tags.join(", ");
  const hasSuggestions = ["title", "description"].some((field) => (
    !draft[field].trim() && suggestions?.[field]
  ));

  function change(event) {
    const { name, value } = event.target;
    setEdits((current) => ({ ...current, [name]: value }));
  }

  return (
    <details className="edit-details" open={reviewTags || undefined}>
      <summary>{hasSuggestions ? "Review OCR suggestions" : "Edit item details"}</summary>
      <form onSubmit={async (event) => {
        event.preventDefault();
        const changes = Object.fromEntries(fields
          .filter((field) => field in edits)
          .map((field) => [field, draft[field].trim() || null]));
        if ("tags" in edits) changes.tags = splitTags(tags);
        if (await onSave(changes)) setEdits({});
      }}>
        <label htmlFor="screenshot-title">Display title</label>
        <input id="screenshot-title" name="title" value={draft.title} onChange={change} maxLength={500} disabled={busy} />
        <label htmlFor="screenshot-description">Description</label>
        <textarea id="screenshot-description" name="description" value={draft.description} onChange={change} maxLength={2000} rows={3} disabled={busy} />
        <label htmlFor="screenshot-category">Category</label>
        <input id="screenshot-category" name="category" value={draft.category} onChange={change} maxLength={80} disabled={busy} />
        <label htmlFor="item-tags">Tags (comma-separated)</label>
        <input id="item-tags" name="tags" value={tags} onChange={change} disabled={busy} />
        {item.tag_suggestions?.filter(({ tag }) => !splitTags(tags).some(
          (value) => value.toLowerCase() === tag.toLowerCase(),
        )).map(({ tag, excerpt, source_kind: sourceKind }) => (
          <div key={tag} className="tag-suggestion">
            <strong>{tag}</strong>
            <p className="result-excerpt">
              {sourceKind === "ocr" ? "Image text · " : sourceKind === "vision_caption" ? "AI caption · " : ""}{excerpt}
            </p>
            <button type="button" className="secondary" disabled={busy || splitTags(tags).length >= 50} onClick={() => {
              setEdits((current) => ({ ...current, tags: [...splitTags(tags), tag].join(", ") }));
            }}>Add suggested tag</button>
            <button type="button" className="secondary" disabled={busy} onClick={() => onDismissTag(tag)}>
              Dismiss suggestion
            </button>
          </div>
        ))}
        <div className="actions">
          {hasSuggestions && (
            <button className="secondary" type="button" disabled={busy} onClick={() => setEdits((current) => ({
              ...current,
              ...Object.fromEntries(["title", "description"]
                .filter((field) => !draft[field].trim() && suggestions[field])
                .map((field) => [field, suggestions[field]])),
            }))}>
              Use OCR suggestions
            </button>
          )}
          <button disabled={busy}>Save details</button>
        </div>
      </form>
    </details>
  );
}

function splitTags(value) {
  return value.split(",").map((tag) => tag.trim()).filter(Boolean);
}

function ScreenshotPage({ image, path, mentions, onProcessed, zoom, match }) {
  const [result, setResult] = useState(null);
  const [processing, setProcessing] = useState(false);
  const [error, setError] = useState("");
  const [dimensions, setDimensions] = useState(null);
  const regionElement = useRef(null);

  async function process() {
    setProcessing(true);
    setError("");
    try {
      setResult(await request(`${path}/process`, { method: "POST" }));
      onProcessed();
    } catch (failure) {
      setError(failure.message);
    } finally {
      setProcessing(false);
    }
  }

  const visibleMentions = result ?? mentions;
  const box = match?.position === image.position ? match.bounding_box : null;

  useEffect(() => {
    if (box && dimensions) regionElement.current?.scrollIntoView({ block: "center", inline: "nearest" });
  }, [box, dimensions]);

  return (
    <article className="screenshot-page" id={`item-image-${image.position}`} tabIndex={-1}>
      <h3>{image.original_filename}</h3>
      {image.access_state === "pending" && <p role="status">Checking image safety…</p>}
      {image.access_state === "rejected" && <p role="status">This image is unavailable.</p>}
      {image.access_state !== "pending" && image.access_state !== "rejected" && <>
      <div className="preview item-preview">
        <div className="image-stage" style={{ width: `${zoom}%` }}>
          <img src={`/api${path}`} alt={image.original_filename} loading="lazy" onLoad={(event) => {
            const { naturalWidth, naturalHeight } = event.currentTarget;
            setDimensions([naturalWidth, naturalHeight]);
          }} />
          {box && dimensions && (
            <span ref={regionElement} className="ocr-region" role="img" aria-label={`Extracted match: ${match.raw_text}`} style={{
              left: `${100 * box[0] / dimensions[0]}%`,
              top: `${100 * box[1] / dimensions[1]}%`,
              width: `${100 * (box[2] - box[0]) / dimensions[0]}%`,
              height: `${100 * (box[3] - box[1]) / dimensions[1]}%`,
            }} />
          )}
        </div>
      </div>
      <div className="actions">
        <OriginalLink path={path} />
        <button className="secondary" onClick={process} disabled={processing}>
          {processing ? "Processing…" : "Process image"}
        </button>
      </div>
      </>}
      {error && <Feedback message={error} error />}
      {result?.length === 0 && <Feedback message="Image processed." />}
      {visibleMentions.length > 0 && (
        <ul className="mentions">
          {visibleMentions.map((mention) => (
            <li key={mention.id}>
              <strong>{mention.value}</strong>
              <span>{mention.kind} from “{mention.raw_text}”</span>
            </li>
          ))}
        </ul>
      )}
    </article>
  );
}

export default function Library({ initialItemId = "", returnHref = "/", matchedQuery = "", matchedRegion = "", matchedNote = false, reviewTags = false }) {
  const itemId = initialItemId;
  const [tab, setTab] = useState(matchedQuery || matchedRegion ? "Extracted text" : "Details");
  const [citedRegion, setCitedRegion] = useState("");
  const [zoom, setZoom] = useState(100);
  const [copyStatus, setCopyStatus] = useState("");
  const [metadataBusy, setMetadataBusy] = useState(false);
  const [metadataStatus, setMetadataStatus] = useState(null);

  const items = useResource(tab === "Related" ? savedItems : null);
  const itemPath = itemId ? `${savedItems}/${itemId}` : null;
  const item = useResource(itemPath, true);
  const isImage = item.data?.kind === "image";
  const extractions = useResource(isImage ? `${itemPath}/extractions` : null);
  const extractedText = useResource(isImage ? `${itemPath}/text` : null);
  const suggestions = useResource(isImage && item.data.metadata_editable ? `${itemPath}/suggestions` : null);
  const enrichmentStatus = item.data?.enrichment_status;
  const ocrStatus = item.data?.ocr_status ?? enrichmentStatus;
  const reloadExtractedText = extractedText.reload;
  useEffect(() => {
    if (isImage && ["complete", "unavailable", "failed"].includes(ocrStatus)) {
      reloadExtractedText();
    }
  }, [isImage, ocrStatus, reloadExtractedText]);

  async function saveMetadata(changes) {
    if (!Object.keys(changes).length) return true;
    setMetadataBusy(true);
    setMetadataStatus(null);
    try {
      await request(itemPath, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(changes),
      });
      item.reload();
      window.dispatchEvent(new Event("curio:saved-items-changed"));
      suggestions.reload();
      setMetadataStatus({ itemId, message: "Item details saved." });
      return true;
    } catch (error) {
      setMetadataStatus({ itemId, message: error.message, error: true });
      return false;
    } finally {
      setMetadataBusy(false);
    }
  }

  async function dismissTagSuggestion(tag) {
    setMetadataBusy(true);
    setMetadataStatus(null);
    try {
      await request(`${itemPath}/tag-suggestions?${new URLSearchParams({ tag })}`, { method: "DELETE" });
      window.dispatchEvent(new Event("curio:saved-items-changed"));
      setMetadataStatus({ itemId, message: "Tag suggestion dismissed." });
    } catch (error) {
      setMetadataStatus({ itemId, message: error.message, error: true });
    } finally {
      setMetadataBusy(false);
    }
  }
  const data = item.data;
  const fromSearch = returnHref.startsWith("/search");
  const activeRegion = citedRegion || matchedRegion;
  const listedRegion = activeRegion ? extractedText.data?.find((entry) => entry.id === activeRegion) : null;
  const targetPath = isImage && activeRegion && extractedText.data && !listedRegion
    ? `${itemPath}/text?region=${encodeURIComponent(activeRegion)}` : null;
  const target = useResource(targetPath);
  const region = listedRegion ?? target.data?.[0];
  const visibleRegions = region && !listedRegion ? [...(extractedText.data ?? []), region] : extractedText.data;
  useEffect(() => {
    if (matchedNote && data?.note) document.getElementById("item-original-note")?.focus();
  }, [matchedNote, data?.note]);
  const original = data?.images[0];
  const title = data?.title || data?.original_filename || "Saved item";
  const related = (items.data ?? []).filter((candidate) => (
    candidate.saved_item_id !== itemId && data &&
    ((data.category && candidate.category?.toLowerCase() === data.category.toLowerCase()) ||
      candidate.tags?.some((tag) => data.tags.some((sourceTag) => sourceTag.toLowerCase() === tag.toLowerCase())))
  ));

  async function copyExtracted() {
    try {
      await navigator.clipboard.writeText(extractedText.data.map((entry) => entry.raw_text).join("\n"));
      setCopyStatus("Copied extracted text.");
    } catch {
      setCopyStatus("Could not copy. Select the text and copy it manually.");
    }
  }

  return (
    <div className={`viewer-screen${fromSearch ? " search-reader" : ""}`}>
      <header className="viewer-toolbar">
        <Link href={returnHref} scroll={fromSearch ? false : undefined} className={fromSearch ? "reader-return" : undefined}>← Back to {fromSearch ? "Search" : returnHref.startsWith("/explore") ? "Explore" : returnHref.startsWith("/ask") ? "Ask" : returnHref.startsWith("/collections") ? "Collections" : "Library"}</Link>
        <h1>{title}</h1>
        {data?.category && <span className="status-chip">{data.category}</span>}
        {original && <div className="viewer-actions">
          <button className="secondary" type="button" aria-label="Zoom out" onClick={() => setZoom((value) => Math.max(50, value - 25))} disabled={zoom === 50}>−</button>
          <output aria-label="Image zoom">{zoom}%</output>
          <button className="secondary" type="button" aria-label="Zoom in" onClick={() => setZoom((value) => Math.min(250, value + 25))} disabled={zoom === 250}>+</button>
          <button className="secondary" type="button" onClick={() => setZoom(100)}>Fit</button>
          {original.access_state === "ready" && <a className="toolbar-link" href={`/api${itemPath}/images/${original.position}`} download={original.original_filename}>Download original</a>}
        </div>}
      </header>
      {item.error && <Feedback message={item.error} error />}
      {!data && !item.error && <Feedback message="Loading item…" />}
      {data && <div className="viewer-grid">
        <section className="viewer-stage" aria-label="Source preview">
          {data.note && <p className="panel item-note" id="item-original-note" tabIndex={-1}>{data.note}</p>}
          {data.url && <p className="panel"><a href={data.url} target="_blank" rel="noreferrer">Open original</a></p>}
          {data.images.map((image) => (
            <ScreenshotPage
              key={`${itemId}/${image.position}`}
              image={image}
              path={`${itemPath}/images/${image.position}`}
              mentions={extractions.data?.filter((mention) => mention.position === image.position) ?? []}
              onProcessed={() => { extractions.reload(); extractedText.reload(); suggestions.reload(); }}
              zoom={zoom}
              match={region}
            />
          ))}
        </section>
        <aside className="panel viewer-inspector" aria-label="Item inspector">
          <div className="workspace-nav inspector-tabs" role="group" aria-label="Inspector view">
            {["Details", "Extracted text", "Related", "Ask"].map((value) => (
              <button type="button" key={value} className={tab === value ? "" : "secondary"} aria-pressed={tab === value} onClick={() => setTab(value)}>{value}</button>
            ))}
          </div>
          {tab === "Ask" && <ItemAssistant item={data} extractedText={extractedText} onCite={setCitedRegion} />}
          {tab === "Details" && <>
            <h2>Source metadata</h2>
            <p>{mediaLabels[data.media_type]}</p>
            {data.description && <p>{data.description}</p>}
            {data.tags.length > 0 && (
              <nav className="collection-tabs item-tag-links" aria-label="Item tags">
                {data.tags.map((tag) => <Link key={tag} href={`/library?${new URLSearchParams({ tag })}`}>{tag}</Link>)}
              </nav>
            )}
            {["pending", "processing"].includes(enrichmentStatus) && <Feedback message="Preparing item details…" />}
            {enrichmentStatus === "unavailable" && <Feedback message="No source text available for an automatic description." />}
            {enrichmentStatus === "failed" && <Feedback message="Automatic description failed. You can add one in item details." />}
            {data.metadata_editable && <ItemMetadata key={itemId} item={data} suggestions={suggestions.data}
              onSave={saveMetadata} onDismissTag={dismissTagSuggestion} busy={metadataBusy} reviewTags={reviewTags} />}
            {data.metadata_editable && <ItemFolders itemId={itemId} />}
            {suggestions.error && <Feedback message={suggestions.error} error />}
            {metadataStatus?.itemId === itemId && <Feedback {...metadataStatus} />}
          </>}
          {tab === "Extracted text" && <>
            <h2>Extracted text</h2>
            {extractedText.error && <Feedback message={extractedText.error} error />}
            {isImage && !extractedText.data && !extractedText.error && <Feedback message="Loading extracted text…" />}
            {!!extractedText.data?.length && <button type="button" className="secondary" onClick={copyExtracted}>Copy all</button>}
            {copyStatus && <Feedback message={copyStatus} />}
            {!extractedText.data?.length && data.description && <p className="result-excerpt">{data.description}</p>}
            {extractedText.data?.length === 0 && !data.description && <p>Process the image to look for supported text.</p>}
            {matchedRegion && (target.data?.length === 0 || target.error) && <p>The matching region is no longer available.</p>}
            {!isImage && !data.description && <p>No extracted text is available for this source.</p>}
            <ul className="mentions">{visibleRegions?.map((entry) => (
              <li key={entry.id} aria-current={entry.id === activeRegion ? "true" : undefined}>{entry.raw_text}</li>
            ))}</ul>
          </>}
          {tab === "Related" && <>
            <h2>Related items</h2>
            {items.error && <Feedback message={items.error} error />}
            {!items.data && !items.error && <Feedback message="Loading related items…" />}
            {items.data && !related.length && <p>No items share a collection or tag with this source.</p>}
            <ul className="related-items">{related.map((entry) => <li key={entry.saved_item_id}><Link href={`/items/${entry.saved_item_id}`}>{entry.title || entry.original_filename || entry.note || entry.url}</Link></li>)}</ul>
          </>}
        </aside>
      </div>}
    </div>
  );
}
