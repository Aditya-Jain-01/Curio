"use client";

import { useEffect, useState } from "react";
import { findBookMatches } from "./book-matches.mjs";

const savedItems = "/saved-items";
const bookRecords = "/book-records";

async function request(path, options) {
  const response = await fetch(`/api${path}`, { cache: "no-store", ...options });
  if (response.status === 204) return null;
  const data = await response.json().catch(() => null);
  if (response.ok && data !== null) return data;
  const detail = data?.detail;
  const message = typeof detail === "string" ? detail : detail?.message;
  throw Object.assign(new Error(message || `Request failed (${response.status}).`), { detail });
}

function useResource(path) {
  const [resource, setResource] = useState(null);
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    if (!path) return;
    const controller = new AbortController();
    request(path, { signal: controller.signal }).then(
      (data) => {
        if (!controller.signal.aborted) setResource({ path, data });
      },
      (error) => {
        if (!controller.signal.aborted) setResource({ path, error: error.message });
      },
    );
    return () => controller.abort();
  }, [path, revision]);

  return {
    data: path && resource?.path === path ? resource.data : null,
    error: path && resource?.path === path ? resource.error : null,
    reload: () => setRevision((value) => value + 1),
  };
}

function Feedback({ message, error = false }) {
  return <p className="feedback" role={error ? "alert" : "status"}>{message}</p>;
}

function OriginalLink({ path }) {
  return <a href={`/api${path}`} target="_blank" rel="noreferrer">Open original</a>;
}

function ScreenshotMetadata({ item, suggestions, onSave, busy }) {
  const fields = ["title", "description", "category"];
  const [draft, setDraft] = useState(() => Object.fromEntries(
    fields.map((field) => [field, item[field] ?? ""]),
  ));
  const hasSuggestions = ["title", "description"].some((field) => (
    !draft[field].trim() && suggestions?.[field]
  ));

  function change(event) {
    const { name, value } = event.target;
    setDraft((current) => ({ ...current, [name]: value }));
  }

  return (
    <details className="edit-details">
      <summary>{hasSuggestions ? "Review OCR suggestions" : "Edit screenshot details"}</summary>
      <form onSubmit={(event) => {
        event.preventDefault();
        const changes = Object.fromEntries(fields
          .map((field) => [field, draft[field].trim() || null])
          .filter(([field, value]) => value !== (item[field] ?? null)));
        onSave(changes);
      }}>
        <label htmlFor="screenshot-title">Display title</label>
        <input id="screenshot-title" name="title" value={draft.title} onChange={change} maxLength={500} disabled={busy} />
        <label htmlFor="screenshot-description">Description</label>
        <textarea id="screenshot-description" name="description" value={draft.description} onChange={change} maxLength={2000} rows={3} disabled={busy} />
        <label htmlFor="screenshot-category">Category</label>
        <input id="screenshot-category" name="category" value={draft.category} onChange={change} maxLength={80} disabled={busy} />
        <div className="actions">
          {hasSuggestions && (
            <button className="secondary" type="button" disabled={busy} onClick={() => setDraft((current) => ({
              ...current,
              title: current.title.trim() ? current.title : suggestions.title ?? "",
              description: current.description.trim() ? current.description : suggestions.description ?? "",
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

function ScreenshotPage({ image, path, mentions, book, isLinked, onAttach, onProcessed, bookBusy }) {
  const [result, setResult] = useState(null);
  const [processing, setProcessing] = useState(false);
  const [error, setError] = useState("");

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
  const attachLabel = isLinked ? "Attached" : "Attach to selected book";

  return (
    <article className="screenshot-page">
      <h3>{image.original_filename}</h3>
      <div className="preview">
        <img src={`/api${path}`} alt={image.original_filename} loading="lazy" />
      </div>
      <div className="actions">
        <OriginalLink path={path} />
        <button className="secondary" onClick={process} disabled={processing}>
          {processing ? "Processing…" : "Process image"}
        </button>
        {book && (
          <button onClick={() => onAttach(image.position)} disabled={isLinked || bookBusy}>
            {attachLabel}
          </button>
        )}
      </div>
      {error && <Feedback message={error} error />}
      {result?.length === 0 && <Feedback message="No supported author found." />}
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

export default function Library() {
  const [searchText, setSearchText] = useState("");
  const [query, setQuery] = useState("");
  const [categoryText, setCategoryText] = useState("");
  const [category, setCategory] = useState("");
  const [itemId, setItemId] = useState("");
  const [bookId, setBookId] = useState("");
  const [uploading, setUploading] = useState(false);
  const [uploadStatus, setUploadStatus] = useState(null);
  const [bookBusy, setBookBusy] = useState(false);
  const [bookStatus, setBookStatus] = useState(null);
  const [suggestedBook, setSuggestedBook] = useState(null);
  const [metadataBusy, setMetadataBusy] = useState(false);
  const [metadataStatus, setMetadataStatus] = useState(null);

  const items = useResource(`${savedItems}?${new URLSearchParams({ q: query, category })}`);
  const itemPath = itemId ? `${savedItems}/${itemId}` : null;
  const item = useResource(itemPath);
  const extractions = useResource(itemPath ? `${itemPath}/extractions` : null);
  const suggestions = useResource(item.data?.metadata_editable ? `${itemPath}/suggestions` : null);
  const books = useResource(bookRecords);
  const book = useResource(bookId ? `${bookRecords}/${bookId}` : null);

  async function upload(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const body = new FormData(form);
    setUploading(true);
    setUploadStatus(null);
    try {
      const saved = await request(savedItems, { method: "POST", body });
      form.reset();
      setItemId(saved.saved_item_id);
      setSearchText("");
      setQuery("");
      setCategoryText("");
      setCategory("");
      items.reload();
      setUploadStatus({ message: "Screenshots saved." });
    } catch (error) {
      if (error.detail?.saved_item_id) setItemId(error.detail.saved_item_id);
      setUploadStatus({ message: error.message, error: true });
    } finally {
      setUploading(false);
    }
  }

  async function createBook(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const title = fields.get("title").trim();
    const author = fields.get("author").trim();
    if (!title) {
      setBookStatus({ message: "Enter a book title.", error: true });
      return;
    }
    setBookBusy(true);
    setBookStatus(null);
    setSuggestedBook(null);
    try {
      if (author) {
        const matches = findBookMatches(await request(bookRecords), title, author);
        if (matches.length > 0) {
          books.reload();
          if (matches.length === 1) {
            setSuggestedBook(matches[0]);
          } else {
            setBookStatus({ message: "Several books match. Use Select a book to review them." });
          }
          return;
        }
      }
      const created = await request(bookRecords, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ title, author: author || null }),
      });
      form.reset();
      setBookId(created.id);
      books.reload();
      setBookStatus({ message: "Book created. Attach a screenshot from the library." });
    } catch (error) {
      setBookStatus({ message: error.message, error: true });
    } finally {
      setBookBusy(false);
    }
  }

  async function attach(position) {
    setBookBusy(true);
    setBookStatus(null);
    try {
      await request(`${bookRecords}/${bookId}/sources/${itemId}/${position}`, { method: "PUT" });
      book.reload();
      setBookStatus({ message: "Screenshot attached." });
    } catch (error) {
      setBookStatus({ message: error.message, error: true });
    } finally {
      setBookBusy(false);
    }
  }

  async function saveMetadata(changes) {
    if (!Object.keys(changes).length) return;
    setMetadataBusy(true);
    setMetadataStatus(null);
    try {
      await request(itemPath, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(changes),
      });
      item.reload();
      items.reload();
      suggestions.reload();
      setMetadataStatus({ itemId, message: "Screenshot details saved." });
    } catch (error) {
      setMetadataStatus({ itemId, message: error.message, error: true });
    } finally {
      setMetadataBusy(false);
    }
  }

  async function editBook(event) {
    event.preventDefault();
    const fields = new FormData(event.currentTarget);
    setBookBusy(true);
    setBookStatus(null);
    try {
      await request(`${bookRecords}/${bookId}`, {
        method: "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          title: fields.get("title").trim(),
          author: fields.get("author").trim() || null,
        }),
      });
      book.reload();
      books.reload();
      setBookStatus({ message: "Book details saved." });
    } catch (error) {
      setBookStatus({ message: error.message, error: true });
    } finally {
      setBookBusy(false);
    }
  }

  async function unlink(source) {
    setBookBusy(true);
    setBookStatus(null);
    try {
      await request(`${bookRecords}/${bookId}/sources/${source.saved_item_id}/${source.position}`, { method: "DELETE" });
      book.reload();
      setBookStatus({ message: "Screenshot detached from this book." });
    } catch (error) {
      setBookStatus({ message: error.message, error: true });
    } finally {
      setBookBusy(false);
    }
  }

  return (
    <div className="workspace">
      <aside className="panel inbox" aria-labelledby="saved-heading">
        <h2 id="saved-heading">Saved screenshots</h2>
        <form onSubmit={upload}>
          <label htmlFor="images">Add PNG screenshots</label>
          <input id="images" name="image" type="file" accept="image/png" multiple required />
          <label htmlFor="note">Note <span>(optional)</span></label>
          <textarea id="note" name="note" rows={2} />
          <button disabled={uploading}>{uploading ? "Saving…" : "Save screenshots"}</button>
          {uploadStatus && <Feedback {...uploadStatus} />}
        </form>
        <form
          className="search"
          onSubmit={(event) => {
            event.preventDefault();
            setQuery(searchText.trim());
            setCategory(categoryText.trim());
          }}
        >
          <label htmlFor="search">Search screenshots</label>
          <div className="actions">
            <input id="search" type="search" value={searchText} onChange={(event) => setSearchText(event.target.value)} placeholder="Title, note or filename" />
          </div>
          <label htmlFor="category-filter">Filter by category</label>
          <input id="category-filter" value={categoryText} onChange={(event) => setCategoryText(event.target.value)} />
          <button className="secondary">Search</button>
        </form>
        {items.error && <Feedback message={items.error} error />}
        {!items.error && !items.data && <Feedback message="Loading screenshots…" />}
        {items.data?.length === 0 && <p>{query || category ? "No matching screenshots." : "No screenshots yet."}</p>}
        <ul className="saved-list">
          {items.data?.map((saved) => (
            <li key={saved.saved_item_id}>
              <button aria-current={itemId === saved.saved_item_id} onClick={() => setItemId(saved.saved_item_id)}>
                {saved.title || saved.note || saved.original_filename}
                {saved.category && <small className="saved-category">{saved.category}</small>}
              </button>
            </li>
          ))}
        </ul>
      </aside>

      <section className="panel viewer" aria-labelledby="selected-heading">
        <h2 id="selected-heading">Selected screenshot</h2>
        {!itemId && <p>Choose a saved screenshot or upload a PNG.</p>}
        {item.error && <Feedback message={item.error} error />}
        {itemId && !item.data && !item.error && <Feedback message="Loading screenshot…" />}
        {item.data?.title && <h3>{item.data.title}</h3>}
        {item.data?.description && <p>{item.data.description}</p>}
        {item.data?.note && <p className="item-note">{item.data.note}</p>}
        {item.data?.metadata_editable && (
          <ScreenshotMetadata
            key={JSON.stringify([itemId, item.data.title, item.data.description, item.data.category])}
            item={item.data}
            suggestions={suggestions.data}
            onSave={saveMetadata}
            busy={metadataBusy}
          />
        )}
        {suggestions.error && <Feedback message={suggestions.error} error />}
        {metadataStatus?.itemId === itemId && <Feedback {...metadataStatus} />}
        {extractions.error && <Feedback message={extractions.error} error />}
        {item.data?.images.map((image) => (
          <ScreenshotPage
            key={`${itemId}/${image.position}`}
            image={image}
            path={`${itemPath}/images/${image.position}`}
            mentions={extractions.data?.filter((mention) => mention.position === image.position) ?? []}
            book={book.data}
            isLinked={book.data?.sources.some((source) => (
              source.saved_item_id === itemId && source.position === image.position
            ))}
            onAttach={attach}
            onProcessed={suggestions.reload}
            bookBusy={bookBusy}
          />
        ))}
      </section>

      <section className="panel books" aria-labelledby="books-heading">
        <h2 id="books-heading">Books</h2>
        <label htmlFor="book-select">Select a book</label>
        <select
          id="book-select"
          value={bookId}
          disabled={bookBusy || !books.data?.length}
          onChange={(event) => {
            setBookId(event.target.value);
            setBookStatus(null);
            setSuggestedBook(null);
          }}
        >
          <option value="">{books.data?.length ? "Choose a book" : "No books available"}</option>
          {books.data?.map((record) => (
            <option value={record.id} key={record.id}>
              {record.author ? `${record.title} by ${record.author}` : record.title}
            </option>
          ))}
        </select>
        {books.error && <Feedback message={books.error} error />}
        <details className="create-book">
          <summary>Create a book</summary>
          <form onSubmit={createBook} onChange={() => setSuggestedBook(null)}>
            <label htmlFor="book-title">Title</label>
            <input id="book-title" name="title" maxLength={500} required disabled={bookBusy} />
            <label htmlFor="book-author">Author <span>(optional)</span></label>
            <input id="book-author" name="author" maxLength={500} disabled={bookBusy} />
            {suggestedBook ? (
              <div className="book-match">
                <Feedback message={`Existing book found: ${suggestedBook.title} by ${suggestedBook.author}.`} />
                <button
                  type="button"
                  disabled={bookBusy}
                  onClick={() => {
                    setBookId(suggestedBook.id);
                    setSuggestedBook(null);
                    setBookStatus({ message: "Book selected. Attach a screenshot from the library." });
                  }}
                >
                  Use existing book
                </button>
              </div>
            ) : (
              <button disabled={bookBusy}>Create book</button>
            )}
          </form>
        </details>
        {bookStatus && <Feedback {...bookStatus} />}
        {book.error && <Feedback message={book.error} error />}
        {bookId && !book.data && !book.error && <Feedback message="Loading book…" />}
        {book.data && (
          <div className="book-detail">
            <h3>{book.data.title}</h3>
            {book.data.author && <p className="book-author">{book.data.author}</p>}
            <details className="edit-details">
              <summary>Edit book details</summary>
              <form key={JSON.stringify([bookId, book.data.title, book.data.author])} onSubmit={editBook}>
                <label htmlFor="edit-book-title">Title</label>
                <input id="edit-book-title" name="title" defaultValue={book.data.title} maxLength={500} required disabled={bookBusy} />
                <label htmlFor="edit-book-author">Author <span>(optional)</span></label>
                <input id="edit-book-author" name="author" defaultValue={book.data.author ?? ""} maxLength={500} disabled={bookBusy} />
                <button disabled={bookBusy}>Save book details</button>
              </form>
            </details>
            <h4>Linked originals <span>{book.data.sources.length}</span></h4>
            {book.data.sources.length === 0 && <p>Choose a screenshot and attach it to this book.</p>}
            <ul className="sources">
              {book.data.sources.map((source) => (
                <li key={source.media_asset_id}>
                  <img src={`/api${source.image_url}`} alt="" loading="lazy" />
                  <div>
                    <strong>{source.original_filename}</strong>
                    <OriginalLink path={source.image_url} />
                    <button className="secondary" onClick={() => unlink(source)} disabled={bookBusy}>
                      Detach <span className="visually-hidden">{source.original_filename}</span>
                    </button>
                  </div>
                </li>
              ))}
            </ul>
          </div>
        )}
      </section>
    </div>
  );
}
