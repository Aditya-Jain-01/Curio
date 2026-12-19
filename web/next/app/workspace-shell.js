"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useState } from "react";
import CaptureDialog from "./capture-dialog";
import WorkspaceIcon from "./workspace-icon";

const navigation = [
  ["/", "Home"], ["/library", "Library"], ["/search", "Search"],
  ["/collections", "Collections"], ["/ask", "Ask"], ["/explore", "Explore"],
];

export default function WorkspaceShell({ children }) {
  const pathname = usePathname();
  const [theme, setTheme] = useState("light");
  useEffect(() => {
    const saved = localStorage.getItem("curio-theme");
    if (saved === "dark") {
      document.documentElement.dataset.theme = saved;
      setTheme(saved);
    }
  }, []);
  const active = pathname.startsWith("/items/") ? "/library" : pathname;
  return (
    <div className="workspace-shell">
      <header className="workspace-sidebar">
        <Link className="wordmark" href="/" aria-label="Curio home">
          <span className="wordmark-icon" aria-hidden="true" />Curio
        </Link>
        <span className="workspace-name">Personal Research</span>
        <CaptureDialog onSaved={() => window.dispatchEvent(new Event("curio:saved-items-changed"))} />
        <nav className="workspace-nav" aria-label="Workspace">
          {navigation.map(([href, label]) => (
            <Link key={href} href={href} aria-current={active === href ? "page" : undefined}>
              <WorkspaceIcon name={label} /><span>{label}</span>
            </Link>
          ))}
        </nav>
        <label className="theme-picker">Theme
          <select value={theme} onChange={(event) => {
            const value = event.target.value;
            document.documentElement.dataset.theme = value;
            setTheme(value);
            localStorage.setItem("curio-theme", value);
          }}>
            <option value="light">Light</option>
            <option value="dark">Dark</option>
          </select>
        </label>
      </header>
      <main className="app-main" id="main-content">{children}</main>
    </div>
  );
}
