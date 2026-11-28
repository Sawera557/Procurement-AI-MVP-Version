import "./globals.css";
import type { Metadata } from "next";
import Link from "next/link";
import TokenBox from "@/components/TokenBox";

export const metadata: Metadata = { title: "GMT Procurement AI", description: "AI procurement employee dashboard" };

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body>
        <div className="top">
          <Link href="/">GMT Procurement AI</Link>
          <span className="sp" />
          <TokenBox />
        </div>
        <div className="wrap">{children}</div>
      </body>
    </html>
  );
}
