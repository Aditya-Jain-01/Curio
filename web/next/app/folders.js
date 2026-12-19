"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { request, useResource } from "./resources";

export function folderHref(id) {
  return `/library?${new URLSearchParams({ folder: id })}`;
}

export function FolderNavigation({ folder, resource }) {
  const router = useRouter();
  const [name, setName] = useState("");
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);

  async function create(event) {
    event.preventDefault();
    if (!name.trim()) {
      setError("Enter a folder name.");
      return;
    }
    const disclosure = event.currentTarget.closest("details");
    setSaving(true);
    setError("");
    try {
      const created = await request("/folders", {
        method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name }),
      });
      setName("");
      disclosure?.removeAttribute("open");
      resource.reload();
      router.push(folderHref(created.id));
    } catch (error) {
      setError(error.message);
    } finally {
      setSaving(false);
    }
  }

  return (
    <section className="folder-shelf" aria-labelledby="library-folders">
      <h2 id="library-folders">Folders</h2>
      {resource.error && <p role="alert">{resource.error} <button type="button" className="secondary" onClick={resource.reload}>Retry</button></p>}
      {resource.data?.length > 0 && (
        <nav className="collection-tabs" aria-label="Folders">
          {resource.data.map((entry) => (
            <Link key={entry.id} href={folderHref(entry.id)} aria-current={entry.id === folder ? "page" : undefined}>{entry.name}</Link>
          ))}
        </nav>
      )}
      <details className="edit-details">
        <summary>New folder</summary>
        <form className="folder-form" onSubmit={create}>
          <label>Folder name<input value={name} onChange={(event) => setName(event.target.value)} maxLength={80} required /></label>
          <button type="submit" disabled={saving}>Create folder</button>
        </form>
        {error && <p role="alert">{error}</p>}
      </details>
    </section>
  );
}

export function ItemFolders({ itemId }) {
  const folders = useResource(`/folders?${new URLSearchParams({ item_id: itemId })}`);
  const [selection, setSelection] = useState("");
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const available = folders.data?.filter((folder) => !folder.contains_item) ?? [];
  const assigned = folders.data?.filter((folder) => folder.contains_item) ?? [];

  async function update(folderId, method) {
    setBusy(true);
    setFeedback(null);
    try {
      await request(`/folders/${folderId}/items/${itemId}`, { method });
      setSelection("");
      folders.reload();
      setFeedback({ message: method === "PUT" ? "Added to folder." : "Removed from folder." });
    } catch (error) {
      setFeedback({ message: error.message, error: true });
    } finally {
      setBusy(false);
    }
  }

  return (
    <section className="item-folders" aria-labelledby="item-folders">
      <h2 id="item-folders">Folders</h2>
      {folders.error && <p role="alert">{folders.error} <button type="button" className="secondary" onClick={folders.reload}>Retry</button></p>}
      {folders.data?.length === 0 && <Link href="/library">Create a folder in Library</Link>}
      {assigned.length > 0 && <ul className="folder-memberships">
        {assigned.map((folder) => <li key={folder.id}>
          <Link href={folderHref(folder.id)}>{folder.name}</Link>
          <button type="button" className="secondary" disabled={busy}
            aria-label={`Remove from ${folder.name}`} onClick={() => update(folder.id, "DELETE")}>Remove</button>
        </li>)}
      </ul>}
      {available.length > 0 && <form className="folder-form" onSubmit={(event) => {
        event.preventDefault();
        if (selection) update(selection, "PUT");
      }}>
        <label>Choose folder
          <select value={selection} onChange={(event) => setSelection(event.target.value)} required>
            <option value="">Select a folder</option>
            {available.map((folder) => <option value={folder.id} key={folder.id}>{folder.name}</option>)}
          </select>
        </label>
        <button type="submit" disabled={busy || !selection}>Add to folder</button>
      </form>}
      {feedback && <p role={feedback.error ? "alert" : "status"}>{feedback.message}</p>}
    </section>
  );
}
