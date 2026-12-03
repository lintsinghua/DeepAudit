"""Indexed, bounded lookups used to link imports and calls after all files are parsed."""

import posixpath
import re
import sqlite3

from .languages import EXTENSIONS


def family(language: str) -> str:
    if language in {"javascript", "typescript", "vue"}:
        return "js"
    if language in {"c", "cpp"}:
        return "native"
    if language in {"java", "kotlin"}:
        return "jvm"
    return language


class Resolver:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def _path(
        self, base: str, extensions: tuple[str, ...], index: str = "", suffix: bool = False
    ) -> str | None:
        base = posixpath.normpath(base)
        if base == ".." or base.startswith(("../", "/")):
            return None
        candidates = [base, *(base + ext for ext in extensions)]
        if index:
            candidates.extend(
                posixpath.normpath(posixpath.join(base, index + ext)) for ext in extensions
            )
        for candidate in candidates:
            if self.db.execute(
                "SELECT 1 FROM files WHERE file_path=? AND language IS NOT NULL", (candidate,)
            ).fetchone():
                return candidate
        if suffix:
            for candidate in candidates:
                # Reversing the path turns a component-aligned suffix search into an index range.
                prefix = candidate[::-1]
                rows = self.db.execute(
                    "SELECT file_path FROM files WHERE reversed_path>=? AND reversed_path<? AND language IS NOT NULL LIMIT 2",
                    (prefix + "/", prefix + "0"),
                ).fetchall()
                if len(rows) == 1:
                    return rows[0][0]
                if rows:
                    break
        return None

    def _package(self, language: str, package: str) -> tuple[str | None, str | None]:
        file = self.db.execute(
            "SELECT file_path FROM files WHERE language=? AND package=? ORDER BY file_path LIMIT 1",
            (language, package),
        ).fetchone()
        return (file[0], package) if file else (None, None)

    def import_path(self, item: sqlite3.Row) -> tuple[str | None, str | None]:
        module, name = item["imported_module"], item["imported_name"]
        directory, lang = posixpath.dirname(item["file_path"]), item["language"]
        ext = EXTENSIONS[lang]
        if lang == "go":
            parts = module.strip("/").split("/")
            for i in range(len(parts)):
                group = "/".join(parts[i:])
                file = self.db.execute(
                    "SELECT file_path FROM files WHERE directory=? AND language='go' ORDER BY file_path LIMIT 1",
                    (group,),
                ).fetchone()
                if file:
                    return file[0], group
            # The Go package name can differ from its import path.
            groups = self.db.execute(
                "SELECT DISTINCT directory FROM files WHERE language='go' AND package=? LIMIT 2",
                (parts[-1],),
            ).fetchall()
            if len(groups) == 1:
                group = groups[0][0]
                row = self.db.execute(
                    "SELECT file_path FROM files WHERE directory=? AND language='go' ORDER BY file_path LIMIT 1",
                    (group,),
                ).fetchone()
                return row[0], group
            return None, None
        if lang == "python":
            dots = len(module) - len(module.lstrip("."))
            base = module[dots:].replace(".", "/")
            if dots:
                base = posixpath.join(directory, "../" * (dots - 1), base)
            if name and name.isidentifier():
                submodule = self._path(posixpath.join(base, name), ext, "__init__", suffix=not dots)
                if submodule:
                    return submodule, None
            return self._path(base, ext, "__init__", suffix=not dots), None
        if family(lang) == "js":
            if not module.startswith("."):
                return None, None
            ext = EXTENSIONS["typescript"] + EXTENSIONS["javascript"]
            base = posixpath.join(directory, module)
            path = self._path(base, ext + EXTENSIONS["vue"], "index")
            if not path and posixpath.splitext(base)[1] in EXTENSIONS["javascript"]:
                path = self._path(posixpath.splitext(base)[0], ext)
            return path, None
        if lang in {"java", "kotlin", "csharp"} or (lang == "php" and "\\" in module):
            dotted = module.strip("\\").replace("\\", ".")
            rows = self.db.execute(
                "SELECT DISTINCT file_path FROM symbols WHERE qualified_name=? AND family=? LIMIT 2",
                (dotted, family(lang)),
            ).fetchall()
            if len(rows) == 1:
                return rows[0][0], None
            package = self._package(lang, dotted)
            if package[0]:
                return package
            return self._path(dotted.replace(".", "/"), ext, suffix=True), None
        if lang == "rust":
            parts = module.split("::")
            if parts[0] == "crate":
                parts = parts[1:]
                directory = "src"
            elif parts[0] == "self":
                parts = parts[1:]
            while parts and parts[0] == "super":
                directory = posixpath.dirname(directory)
                parts = parts[1:]
            for length in (len(parts), len(parts) - 1):
                if length > 0:
                    file = self._path(
                        posixpath.join(directory, *parts[:length]), ext, "mod", suffix=True
                    )
                    if file:
                        return file, None
            return None, None
        relative = self._path(posixpath.join(directory, module), ext)
        if relative or module.startswith("."):
            return relative, None
        return self._path(module, ext, suffix=True), None

    def imports_for(self, path: str) -> list[sqlite3.Row]:
        return self.db.execute("SELECT * FROM imports WHERE file_path=?", (path,)).fetchall()

    def _candidates(
        self, name: str, group: str, where: str = "", params: tuple = (), default: bool = False
    ):
        condition = "is_default=1" if default else "name=?"
        keys = () if default else (name,)
        query = f"SELECT symbol_id, file_path, parent_name, kind, is_declaration FROM symbols WHERE family=? AND {condition} {where}"
        # Prefer executable definitions to prototypes, and constructors to their containing type.
        for declaration, kinds in (
            (0, "('function','method','route')"),
            (0, "('class','struct')"),
            (1, "('function','method')"),
        ):
            rows = self.db.execute(
                f"{query} AND is_declaration=? AND kind IN {kinds} LIMIT 2",
                (group, *keys, *params, declaration),
            ).fetchall()
            if rows:
                return rows
        return []

    def _import_candidates(
        self, item: sqlite3.Row, name: str, group: str, owner: str | None, default: bool
    ):
        file, package = item["resolved_file_path"], item["resolved_group"]
        if not file:
            return []
        where, params = "AND file_path=?", (file,)
        if package is not None:
            column = "directory" if group == "go" else "package"
            where, params = (
                f"AND file_path IN (SELECT file_path FROM files WHERE {column}=?)",
                (package,),
            )
        elif group == "native" and posixpath.splitext(file)[1].lower() in {
            ".h",
            ".hh",
            ".hpp",
            ".hxx",
        }:
            # Bind through the included header to the implementation, even if its basename differs.
            declarations = self._candidates(name, group, where, params)
            if not declarations:
                return []
            where = """AND file_path IN (
                SELECT file_path FROM files WHERE stem_path=?
                UNION SELECT file_path FROM imports WHERE resolved_file_path=?
            )"""
            params = (posixpath.splitext(file)[0], file)
        if owner:
            # The receiver can be a class alias or an instance of a specifically imported class.
            for parent in dict.fromkeys((owner, item["imported_name"])):
                if parent and parent not in {"*", "default"}:
                    matched = self._candidates(
                        name,
                        group,
                        where + " AND parent_name=? COLLATE NOCASE",
                        (*params, parent),
                        default,
                    )
                    if matched:
                        return matched
        return self._candidates(name, group, where, params, default)

    def resolve_call(
        self,
        file: str,
        group: str,
        name: str,
        qualifier: str | None,
        imports: list[sqlite3.Row],
        enclosing: str | None = None,
    ):
        """Return (id, file, confidence). Equally plausible callees stay unresolved."""
        parts = re.findall(r"[^\W\d]\w*", qualifier or "")
        owner = parts[-1] if parts else None
        receiver = enclosing if owner in {None, "self", "this", "super"} else owner
        local = []
        if receiver:
            local = self._candidates(
                name, group, "AND file_path=? AND parent_name=? COLLATE NOCASE", (file, receiver)
            )
        if not local:
            local = self._candidates(name, group, "AND file_path=?", (file,))

        best: dict[str, sqlite3.Row] = {}
        best_rank = 0
        for item in imports:
            imported, alias = item["imported_name"], item["alias"]
            binding = alias or imported or re.split(r"[/\\.]", item["imported_module"])[-1]
            direct = not qualifier and binding == name
            qualified = bool(parts and binding in parts)
            if not (direct or qualified or qualifier or imported in {None, "*"}):
                continue
            lookup = imported if direct and imported not in {None, "*", "default"} else name
            default = direct and (imported == "default" or (imported is None and group == "js"))
            matches = self._import_candidates(item, lookup, group, owner, default)
            if default and not matches:
                matches = self._import_candidates(item, lookup, group, owner, False)
            if not matches:
                continue
            rank = 1
            if direct or qualified:
                rank = 3
            elif imported and any(r["parent_name"] == imported for r in matches):
                rank = 2
            if rank > best_rank:
                best.clear()
                best_rank = rank
            if rank == best_rank:
                for match in matches:
                    best[match["symbol_id"]] = match
                    if len(best) > 1:
                        break
        if best_rank == 3 or (best and (len(local) != 1 or local[0]["is_declaration"])):
            if len(best) == 1:
                item = next(iter(best.values()))
                return item["symbol_id"], item["file_path"], 0.95
            return None, None, 0.0
        if len(local) == 1 and not local[0]["is_declaration"]:
            return local[0]["symbol_id"], file, 0.9
        matches = self._candidates(name, group)
        if len(matches) == 1:
            return matches[0]["symbol_id"], matches[0]["file_path"], 0.8
        if owner and len(matches) > 1:
            matches = self._candidates(name, group, "AND parent_name=? COLLATE NOCASE", (owner,))
            if len(matches) == 1:
                return matches[0]["symbol_id"], matches[0]["file_path"], 0.6
        return None, None, 0.0
