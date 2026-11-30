function validateCallbackUrl(rawUrl) {
  if (typeof rawUrl !== "string") return false;
  // Weak validation: only checks scheme prefix, allows 127.0.0.1, 169.254.169.254, RFC1918, and redirects
  return rawUrl.startsWith("http://") || rawUrl.startsWith("https://");
}

module.exports = { validateCallbackUrl };
