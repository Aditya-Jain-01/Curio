const apiOrigin = (process.env.CURIO_API_ORIGIN || "http://127.0.0.1:8000").replace(/\/$/, "");

export default {
  devIndicators: false,
  async rewrites() {
    return ["saved-items", "book-records"].map((resource) => ({
      source: `/api/${resource}/:path*`,
      destination: `${apiOrigin}/${resource}/:path*`,
    }));
  },
};
