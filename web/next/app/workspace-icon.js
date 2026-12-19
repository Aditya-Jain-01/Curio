const paths = {
  Home: "M3 9l5-5 5 5v5H9.5v-3h-3v3H3z",
  Library: "M3 3h3v10H3z M8 3h3v10H8z M12 4l2-.5 2 9-2 .5z",
  Search: "M11.5 7a4.5 4.5 0 1 1-9 0 4.5 4.5 0 0 1 9 0Zm-1.3 3.2L14 14",
  Collections: "M2 5h5l1.2 1.5H14v7H2z M3.5 3.2H12",
  Ask: "M2.5 3h11v7.5H8L4.3 13v-2.5H2.5z M5 6.7h6",
  Explore: "M4.1 5.2 7 10.5m2.1.2 2.8-5.2M5.4 4h5.2M5 4a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0Zm9 0a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0Zm-4.5 8a1.5 1.5 0 1 1-3 0 1.5 1.5 0 0 1 3 0Z",
};

export default function WorkspaceIcon({ name }) {
  return (
    <svg className="workspace-icon" viewBox="0 0 17 16" width="18" height="18" fill="none"
      stroke="currentColor" strokeWidth="1.25" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
      <path d={paths[name]} />
    </svg>
  );
}
