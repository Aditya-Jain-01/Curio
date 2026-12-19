import "./globals.css";
import WorkspaceShell from "./workspace-shell";

export const metadata = {
  title: "Curio",
  description: "Capture, organize, and revisit your sources.",
};

export default function RootLayout({ children }) {
  return (
    <html lang="en">
      <body><WorkspaceShell>{children}</WorkspaceShell></body>
    </html>
  );
}
