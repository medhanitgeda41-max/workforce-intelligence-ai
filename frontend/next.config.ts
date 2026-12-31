import type { NextConfig } from "next";

// The browser talks to the API directly, so its address must be known at build time.
const api = process.env.NEXT_PUBLIC_API_URL ?? "";
if (process.env.VERCEL && (!api.startsWith("https://") || api.includes("localhost"))) {
  throw new Error("Set NEXT_PUBLIC_API_URL to the public https:// address of the backend.");
}
const connect = `'self' ${api}`.trim();

const config: NextConfig = {
  reactStrictMode: true,
  turbopack: { root: __dirname },
  async headers() {
    return [{ source: "/:path*", headers: [
      { key: "X-Content-Type-Options", value: "nosniff" },
      { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
      { key: "X-Frame-Options", value: "DENY" },
      ...(process.env.NODE_ENV === "production" ? [{ key: "Content-Security-Policy", value: `default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; font-src 'self'; connect-src ${connect}; frame-ancestors 'none'; base-uri 'self'` }] : []),
    ] }];
  },
};
export default config;
