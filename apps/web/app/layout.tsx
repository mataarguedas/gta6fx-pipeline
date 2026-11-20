import type { Metadata } from "next";
import { Inter } from "next/font/google";
import "./globals.css";

const inter = Inter({
  variable: "--font-inter",
  subsets: ["latin"],
  display: "swap",
});

export const metadata: Metadata = {
  title: "GTA 6 Effect Tracker",
  description:
    "Estimated change in reported US crime after the GTA 6 launch, compared against a modeled counterfactual, with uncertainty intervals.",
};

export default function RootLayout({ children }: LayoutProps<"/">) {
  return (
    <html lang="en" className={`${inter.variable} h-full antialiased`}>
      <body className="flex min-h-full flex-col bg-obsidian text-porcelain">{children}</body>
    </html>
  );
}
