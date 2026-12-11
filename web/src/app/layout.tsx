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
  src: "./fonts/inter-latin-wght.woff2",
  weight: "100 900",
  variable: "--font-inter",
  display: "swap",
});
const mono = localFont({
  src: "./fonts/geist-mono-wght.woff2",
  weight: "100 900",
  variable: "--font-geist-mono",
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
