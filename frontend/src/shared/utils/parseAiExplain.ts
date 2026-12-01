interface AiExplanation {
  what: string;
  why: string;
  how: string;
  learn_more?: string;
}

function plainText(value: unknown): string {
  if (value == null) return "";
  if (typeof value !== "object") return String(value);
  try {
    return JSON.stringify(value) ?? "";
  } catch {
    return "";
  }
}

function record(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}

function httpLink(value: unknown): string | undefined {
  if (typeof value !== "string" || !/^https?:\/\//i.test(value.trim())) return;
  try {
    const url = new URL(value.trim());
    if (url.protocol === "http:" || url.protocol === "https:") return url.href;
  } catch {
    // An incomplete or malformed link is omitted from the explanation.
  }
}

export function parseAiExplain(input: unknown): AiExplanation | string {
  let value = input;
  if (typeof input === "string") {
    try {
      value = JSON.parse(input);
    } catch {
      return input;
    }
  }
  const fields = record(value) ? value.xai ?? value : value;
  if (record(fields)) {
    const parts = [fields.what, fields.why, fields.how];
    if (parts.every(part => part == null || ["string", "number", "boolean"].includes(typeof part))) {
      const [what, why, how] = parts.map(part => plainText(part).trim());
      const learn_more = httpLink(fields.learn_more);
      if (what || why || how || learn_more) return { what, why, how, learn_more };
    }
  }
  return plainText(value);
}
