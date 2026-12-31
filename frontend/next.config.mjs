const apiOrigin = (process.env.CURIO_API_ORIGIN || "http://127.0.0.1:8000").replace(/\/$/, "");

export default {
  devIndicators: false,
  // The first OCR request can download model files before processing starts.
  experimental: { proxyTimeout: 180_000 },
  async redirects() {
    return [{ source: "/books", destination: "/search", permanent: false }];
  },
  async rewrites() {
    return ["saved-items", "capture-batches", "folders", "automation", "v2"].map((resource) => ({
      source: `/api/${resource}/:path*`,
      destination: `${apiOrigin}/${resource}/:path*`,
    }));
  },
};
