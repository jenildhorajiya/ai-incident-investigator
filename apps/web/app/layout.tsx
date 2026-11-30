import type { Metadata } from "next";
import type { ReactNode } from "react";
import { Navigation } from "./components/navigation";
import "./globals.css";

export const metadata: Metadata = {
  title: { default: "AI Incident Investigator", template: "%s | AI Incident Investigator" },
  description: "Inspect checkout telemetry and evidence-grounded investigation reports.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body>
        <a className="skip-link" href="#content">Skip to content</a>
        <div className="shell">
          <Navigation />
          <main className="content" id="content">{children}</main>
        </div>
      </body>
    </html>
  );
}
