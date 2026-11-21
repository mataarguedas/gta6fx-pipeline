import type { Metadata } from "next";
import { Inter } from "next/font/google";

import { GlobalNav } from "@/components/design-system";
import { SiteFooter } from "@/components/sections/SiteFooter";
import { PRODUCT_NAME } from "@/lib/copy";
import { getBundle, getManifest } from "@/lib/data";
import "./globals.css";

const inter = Inter({
  variable: "--font-inter",
  subsets: ["latin"],
  display: "swap",
});

export const metadata: Metadata = {
  title: { default: PRODUCT_NAME, template: `%s · ${PRODUCT_NAME}` },
  description:
    "Estimated change in reported US crime after the GTA 6 launch, compared against a modeled counterfactual, with uncertainty intervals.",
};

export default async function RootLayout({ children }: LayoutProps<"/">) {
  const [bundle, manifest] = await Promise.all([getBundle(), getManifest()]);
  return (
    <html lang="en" className={`${inter.variable} h-full antialiased`}>
      <body className="flex min-h-full flex-col bg-obsidian text-porcelain">
        <GlobalNav />
        {children}
        <SiteFooter sources={bundle.sources} manifest={manifest} />
      </body>
    </html>
  );
}
