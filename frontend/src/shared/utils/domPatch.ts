const restorePatch = Symbol.for("deepaudit.restoreDomPatch");

function hasStaleParent(parent: Node, child: Node | null) {
  return Boolean(child && child.parentNode !== parent && child.nodeType && parent?.nodeType);
}

/** Translators can move a text node after React remembers its parent. */
export function installDomPatch(): () => void {
  const prototype: Node & { [restorePatch]?: () => void } = Node.prototype;
  if (prototype[restorePatch]) return prototype[restorePatch];

  const { removeChild, insertBefore } = prototype;
  let warned = false;

  function warnOnce(method: string) {
    if (warned) return;
    warned = true;
    globalThis.console.warn(`[DeepAudit] Skipped ${method} because a DOM node changed parents.`);
  }

  prototype.removeChild = function <T extends Node>(this: Node, child: T): T {
    if (hasStaleParent(this, child)) {
      warnOnce("removeChild");
      return child;
    }
    return Reflect.apply(removeChild, this, arguments) as T;
  };

  prototype.insertBefore = function <T extends Node>(this: Node, newNode: T, referenceNode: Node | null): T {
    if (hasStaleParent(this, referenceNode) && newNode?.nodeType) {
      warnOnce("insertBefore");
      return newNode;
    }
    return Reflect.apply(insertBefore, this, arguments) as T;
  };

  function restore() {
    if (prototype[restorePatch] !== restore) return;
    Object.assign(prototype, { removeChild, insertBefore });
    delete prototype[restorePatch];
  }
  prototype[restorePatch] = restore;
  return restore;
}
