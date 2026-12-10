import type { Metadata } from "next";
import localFont from "next/font/local";
import type { ReactNode } from "react";

import "./globals.css";

export const metadata: Metadata = {
  title: "decision-tracker",
  description: "Why the deliberate choices in a codebase exist, and which ones have gone stale.",
};

// Self-hosted with next/font: preloaded, no layout shift, no request to a font service.
// Both are OFL; the licences are next to the files in ./fonts.
const sans = localFont({
  src: "./fonts/schibsted-grotesk-latin-wght.woff2",
  weight: "400 900",
  variable: "--font-schibsted",
  display: "swap",
});
const mono = localFont({
  src: [
    { path: "./fonts/ibm-plex-mono-latin-400.woff2", weight: "400" },
    { path: "./fonts/ibm-plex-mono-latin-500.woff2", weight: "500" },
  ],
  variable: "--font-plex-mono",
  display: "swap",
});

// every page shows live API data
export const dynamic = "force-dynamic";

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en" className={`${sans.variable} ${mono.variable}`}>
      <body className="min-h-screen font-sans antialiased">{children}</body>
    </html>
  );
}
