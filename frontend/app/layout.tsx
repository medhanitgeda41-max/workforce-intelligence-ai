import type { Metadata } from "next";
import "@fontsource-variable/archivo/standard.css";
import "./globals.css";
import Shell from "@/components/Shell";

export const metadata: Metadata = { title: "Workforce Intelligence AI", description: "Multi-agent workforce planning demonstration with simulated data." };
export default function Layout({ children }: { children: React.ReactNode }) {
  return <html lang="en"><body><Shell>{children}</Shell></body></html>;
}
