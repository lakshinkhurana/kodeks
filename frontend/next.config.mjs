const staticExport = process.env.KODEKS_STATIC_EXPORT === "1";
const dashboardOrigin = process.env.NEXT_PUBLIC_KODEKS_URL || (
  staticExport ? "https://kodeks-api-fr0d.onrender.com" : ""
);
const backendOrigin = (process.env.KODEKS_BACKEND_URL || "http://127.0.0.1:18756").replace(/\/$/, "");

const backendPaths = [
  "/api/:path*",
  "/dashboard/:path*",
  "/dashboard-assets/:path*",
  "/login",
  "/login/github",
  "/logout",
  "/auth/callback",
];

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  env: { NEXT_PUBLIC_KODEKS_URL: dashboardOrigin },
  ...(staticExport ? {
    output: "export",
    basePath: "/kodeks",
  } : {
    async rewrites() {
      return backendPaths.map((source) => ({ source, destination: backendOrigin + source }));
    },
  }),
};

export default nextConfig;
