import type { Metadata, Viewport } from "next";

import "./globals.css";

export const metadata: Metadata = {
  title: {
    default: "HiringMap — see who is hiring near you",
    template: "%s · HiringMap",
  },
  description:
    "Open a map of India and see which companies are hiring in any area, grouped by domain.",
};

export const viewport: Viewport = {
  // The map fills the viewport; user-scaling the page instead of the map is
  // never what someone wants on mobile.
  width: "device-width",
  initialScale: 1,
  maximumScale: 1,
};

export default function RootLayout({
  children,
}: Readonly<{ children: React.ReactNode }>) {
  return (
    <html lang="en-IN" suppressHydrationWarning>
      <body className="min-h-dvh font-sans antialiased">{children}</body>
    </html>
  );
}
