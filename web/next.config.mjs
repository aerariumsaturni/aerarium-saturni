/** @type {import('next').NextConfig} */
const nextConfig = {
  // Output standalone: immagine Docker minima (copia solo il server + deps usate).
  output: "standalone",
  // Niente telemetria, niente header che rivela il framework (superficie minima).
  poweredByHeader: false,
  reactStrictMode: true,
  // /settings has no page of its own: it opens the first section. Done here, before anything
  // renders, so that there is a real 307 and no flash of another screen.
  // The settings page and its proxy must never be framed (clickjacking of the login and of the
  // changes). Both headers: the old one for old browsers, the CSP one for the rest.
  async headers() {
    const noFrames = [
      { key: "X-Frame-Options", value: "DENY" },
      { key: "Content-Security-Policy", value: "frame-ancestors 'none'" },
    ];
    return [
      ...["/settings", "/settings/:path*", "/api/control/:path*"].map((source) => ({ source, headers: noFrames })),
      // The bank comes back here with a one-time code in the address: no request of this page
      // may repeat that address.
      { source: "/settings/connectors/callback", headers: [{ key: "Referrer-Policy", value: "no-referrer" }] },
    ];
  },
  async redirects() {
    return [{ source: "/settings", destination: "/settings/connectors", permanent: false }];
  },
};

export default nextConfig;
