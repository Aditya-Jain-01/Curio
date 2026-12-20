const apiOrigin = (process.env.CURIO_API_ORIGIN || "http://127.0.0.1:8000").replace(/\/$/, "");

export default {
  devIndicators: false,
  // The first OCR request can download model files before processing starts.
  experimental: { proxyTimeout: 180_000 },
  async rewrites() {
    return ["saved-items", "book-records", "capture-batches", "folders", "automation"].map((resource) => ({
      source: `/api/${resource}/:path*`,
      destination: `${apiOrigin}/${resource}/:path*`,
    }));
  },
};
