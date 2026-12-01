const REDACTED = "[REDACTED]";
const credentialKey = /(?:authorization|cookies?|passwords?|passwd|api[_-]?keys?|tokens?|secrets?|custom[_-]?headers)(?:[_-]?(?:key|value|hash|confirmation))?$/i;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

// Log the endpoint only. Query strings and fragments may contain nested redirect URLs.
export function sanitizeLogUrl(url: string): string {
  return url.split(/[?#]/, 1)[0].replace(/(\/\/)[^/\s]*@/g, "$1[REDACTED]@");
}

function redactText(text: string): string {
  return text
    .replace(/(?:https?:\/\/|\/)[^\s"'<>]+/gi, sanitizeLogUrl)
    .replace(/\b((?:proxy-)?authorization|(?:set-)?cookie)\s*:\s*[^\r\n]*/gi, "$1: [REDACTED]")
    .replace(/\b(Bearer|Basic)\s+[^\s"'<>;,\]}]+/gi, "$1 [REDACTED]")
    .replace(/(\b[\w-]*(?:authorization|cookies?|password|passwd|api[_-]?key|token|secret)["']?\s*[:=]\s*)(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*'|[^\s&;,"'}]+)/gi, "$1[REDACTED]");
}

/** Make a detached, JSON-safe copy before handing data to storage, listeners or the console. */
export function sanitizeLogData(input: unknown): unknown {
  const ancestors = new WeakSet<object>();

  function scrub(value: unknown, key = ""): unknown {
    if (typeof value === "function" || typeof value === "symbol") return undefined;
    if (typeof value === "string") {
      if (/^(?:url|href|baseURL)$/i.test(key)) return redactText(sanitizeLogUrl(value));
      // Older log entries can contain serialized errors, request bodies or headers.
      if (/^\s*(?:\{|\[)/.test(value)) {
        try {
          return JSON.stringify(scrub(JSON.parse(value)));
        } catch { /* Scrub malformed JSON as ordinary log text. */ }
      }
      return redactText(value);
    }
    if (!isRecord(value)) return typeof value === "bigint" ? String(value) : value;
    if (ancestors.has(value)) return "[Circular]";
    ancestors.add(value);
    try {
      if (Array.isArray(value)) {
        return value.map((item, index) => {
          // Fetch header tuples and split console arguments can put the value after its label.
          const previous = value[index - 1];
          const label = typeof previous === "string" ? previous.replace(/\s*[:=]?\s*(?:%[soO])?\s*$/, "") : "";
          return credentialKey.test(label) || /\bBearer$/i.test(label) ? REDACTED : scrub(item);
        });
      }
      if (value.isAxiosError || value.name === "AxiosError" || (isRecord(value.response) && "status" in value.response)) {
        const config = isRecord(value.config) ? value.config : {};
        const response = isRecord(value.response) ? value.response : {};
        const status = response.status ?? value.status;
        return {
          message: typeof value.message === "string" ? redactText(value.message) : undefined,
          code: typeof value.code === "string" ? redactText(value.code) : undefined,
          status: typeof status === "number" ? status : undefined,
          method: typeof config.method === "string" ? redactText(config.method) : undefined,
          url: typeof config.url === "string" ? redactText(sanitizeLogUrl(config.url)) : undefined,
        };
      }
      if (value instanceof Error) {
        return { name: redactText(value.name), message: redactText(value.message), stack: scrub(value.stack) };
      }
      if (value instanceof Date) return value.toJSON();
      return Object.fromEntries(Object.entries(value).map(([field, item]) => [
        field,
        credentialKey.test(field) || (key.toLowerCase() === "config" && field.toLowerCase() === "headers")
          ? REDACTED : scrub(item, field),
      ]));
    } finally {
      ancestors.delete(value);
    }
  }
  return scrub(input);
}
