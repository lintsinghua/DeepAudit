const dns = require("dns").promises;
const net = require("net");

const ALLOWED_DOMAINS = new Set(["hooks.partner.example.com", "events.trusted.example.org"]);

function isPrivateOrReservedIp(ip) {
  if (net.isIPv4(ip)) {
    const [a, b] = ip.split(".").map(Number);
    if (a === 10 || a === 127 || a === 0) return true;
    if (a === 169 && b === 254) return true;
    if (a === 172 && b >= 16 && b <= 31) return true;
    if (a === 192 && b === 168) return true;
    if (a === 100 && b >= 64 && b <= 127) return true;
    return false;
  }
  const lower = ip.toLowerCase();
  return lower === "::1" || lower.startsWith("fc") || lower.startsWith("fd") || lower.startsWith("fe80") || lower.startsWith("::ffff:");
}

async function resolveAndValidateWebhookUrl(rawUrl) {
  if (typeof rawUrl !== "string") throw new Error("Invalid URL");
  const parsed = new URL(rawUrl);
  if (parsed.protocol !== "https:") throw new Error("HTTPS only");
  if (!ALLOWED_DOMAINS.has(parsed.hostname)) throw new Error("Domain not allowlisted");
  if (parsed.port && parsed.port !== "443") throw new Error("Disallowed port");

  const records = await dns.lookup(parsed.hostname, { all: true });
  if (!records.length) throw new Error("Unresolvable host");
  for (const rec of records) {
    if (isPrivateOrReservedIp(rec.address)) {
      throw new Error("Blocked private/reserved IP");
    }
  }
  return { url: parsed.toString(), pinnedIp: records[0].address, hostname: parsed.hostname };
}

module.exports = { resolveAndValidateWebhookUrl, isPrivateOrReservedIp };
