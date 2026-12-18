import "./globals.css";

export const metadata = {
  title: "CURIO — Screenshot library",
  description: "Save screenshots and organize their originals by book.",
};

export default function RootLayout({ children }) {
  return (
    <html lang="en">
      <body>{children}</body>
    </html>
  );
}
