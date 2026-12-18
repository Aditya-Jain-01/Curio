import Library from "./library";

export default function Home() {
  return (
    <main className="shell">
      <header className="masthead">
        <span className="wordmark">CURIO</span>
        <h1>Screenshot library</h1>
      </header>
      <Library />
    </main>
  );
}
