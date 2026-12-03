import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import indexHtml from "../../../../index.html?raw";
import { installDomPatch } from "../domPatch";

function wrapTextLikeTranslator() {
  const parent = document.createElement("p");
  const text = parent.appendChild(document.createTextNode("Original"));
  const wrapper = parent.appendChild(document.createElement("font"));
  wrapper.appendChild(text);
  return { parent, text, wrapper };
}

describe("installDomPatch", () => {
  let restore: () => void;

  beforeEach(() => {
    restore = installDomPatch();
    vi.spyOn(console, "warn").mockImplementation(() => {});
  });

  afterEach(() => {
    restore();
    vi.restoreAllMocks();
  });

  it("preserves insertion order, removal and native return values", () => {
    const parent = document.createElement("p");
    const first = document.createTextNode("First");
    const last = document.createTextNode("Last");

    expect(parent.insertBefore(last, null)).toBe(last);
    expect(parent.insertBefore(first, last)).toBe(first);
    expect(Array.from(parent.childNodes)).toEqual([first, last]);
    expect(parent.removeChild(first)).toBe(first);
    expect(first.parentNode).toBeNull();
    expect(Array.from(parent.childNodes)).toEqual([last]);
    expect(console.warn).not.toHaveBeenCalled();
  });

  it("skips removal after a translator moves the text or detaches it entirely", () => {
    const { parent, text, wrapper } = wrapTextLikeTranslator();

    expect(parent.removeChild(text)).toBe(text);
    expect(text.parentNode).toBe(wrapper);
    expect(wrapper.parentNode).toBe(parent);

    wrapper.removeChild(text);
    expect(parent.removeChild(text)).toBe(text);
    expect(text.parentNode).toBeNull();
    expect(console.warn).toHaveBeenCalledTimes(1);
    expect(console.warn).toHaveBeenCalledWith(expect.stringContaining("removeChild"));
  });

  it("leaves both nodes in place when a translator moves the insertion reference", () => {
    const { parent, text, wrapper } = wrapTextLikeTranslator();
    const source = document.createElement("div");
    const newNode = source.appendChild(document.createElement("em"));

    expect(parent.insertBefore(newNode, text)).toBe(newNode);
    expect(newNode.parentNode).toBe(source);
    expect(text.parentNode).toBe(wrapper);
    expect(Array.from(parent.childNodes)).toEqual([wrapper]);
    expect(console.warn).toHaveBeenCalledWith(expect.stringContaining("insertBefore"));
  });

  it("preserves native errors for invalid arguments and invalid hierarchies", () => {
    const parent = document.createElement("div");
    const text = document.createTextNode("Text");
    const typeError = expect.objectContaining({ name: "TypeError" });

    expect(() => Reflect.apply(parent.removeChild, parent, [{}])).toThrow(typeError);
    expect(() => Reflect.apply(parent.removeChild, undefined, [text])).toThrow(typeError);
    expect(() => Reflect.apply(parent.insertBefore, parent, [text])).toThrow(typeError);
    expect(() => parent.insertBefore(parent, null)).toThrow(expect.objectContaining({ name: "HierarchyRequestError" }));
    expect(console.warn).not.toHaveBeenCalled();
  });

  it("keeps the same methods when installed twice", () => {
    const { removeChild, insertBefore } = Node.prototype;

    expect(installDomPatch()).toBe(restore);
    expect(Node.prototype.removeChild).toBe(removeChild);
    expect(Node.prototype.insertBefore).toBe(insertBefore);
  });
});

it("opts the entry document out of browser translation", () => {
  const { documentElement, head } = new DOMParser().parseFromString(indexHtml, "text/html");
  expect(documentElement.getAttribute("translate")).toBe("no");
  expect(documentElement.classList.contains("notranslate")).toBe(true);
  expect(head.querySelector('meta[name="google"][content="notranslate"]')).not.toBeNull();
});
