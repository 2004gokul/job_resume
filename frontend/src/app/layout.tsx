import type { Metadata } from "next";
import type { ReactNode } from "react";
import "./product.css";
import "./workflow.css";
import AppShell from "./ui/AppShell";

export const metadata: Metadata = {
  title: "Job Agent | Your career workspace",
  description: "Private local-first job search and resume workflow",
};

export default function RootLayout({ children }: Readonly<{ children: ReactNode }>) {
  // Browser extensions can inject data-* attributes on <html> before React
  // hydrates. Tolerate root attributes only; descendants remain checked.
  return <html lang="en" suppressHydrationWarning><body><AppShell>{children}</AppShell></body></html>;
}
