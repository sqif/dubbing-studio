import type { Metadata, Viewport } from "next";
import type { ReactNode } from "react";
import Link from "next/link";
import "./globals.css";

export const metadata: Metadata = {
  title: {
    default: "Dubbing Studio: translate a video and re-sync the lips",
    template: "%s · Dubbing Studio",
  },
  description:
    "Upload a video, pick Arabic, French, Russian, Spanish or English, and get it back dubbed in the speaker's voice with lips that match.",
};

export const viewport: Viewport = {
  colorScheme: "light dark",
  themeColor: [
    { media: "(prefers-color-scheme: light)", color: "#e9ecea" },
    { media: "(prefers-color-scheme: dark)", color: "#171c1f" },
  ],
};

export default function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  return (
    <html lang="en" data-theme="wave">
      <body>
        <a className="skip-link" href="#main">
          Skip to main content
        </a>
        <header className="site-header">
          <div className="container site-header__inner">
            <Link href="/" className="brand">
              <span className="brand__mark" aria-hidden="true" />
              <span>Dubbing Studio</span>
            </Link>
            <span className="site-header__tagline">Arabic, French, Russian, Spanish and English</span>
          </div>
        </header>
        {children}
        <footer className="site-footer">
          <div className="container">
            <p>
              Only dub videos you own or have permission to use. Voice cloning and lip-sync change how real people sound
              and look.
            </p>
          </div>
        </footer>
      </body>
    </html>
  );
}
