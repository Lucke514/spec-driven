#!/usr/bin/env python3
"""Keep every feature's spec folder under specs/backlog, specs/in-progress or specs/archive.

Usage:
  python3 organize.py                               # preview: prints the plan, changes nothing
  python3 organize.py --apply                       # move every misplaced feature and fix the links
  python3 organize.py --apply --only SLUG           # one feature, after its Status changed
  python3 organize.py --apply --only SLUG --place SLUG=in-progress   # choose the folder yourself

SLUG is the feature's folder name, or its path (packages/api/specs/SLUG) when two packages share it.
--root DIR works on another directory than the current git repository.

Every specs/ folder is read, monorepo packages included; dependency, build and dot folders, submodules
and nested repositories are not. A feature goes where its Status sends it (references/spec-folders.md
holds the table). A folder whose place is not clear is listed and left alone.

Moves use `git mv`. For the features it moves, relative links and `specs/<slug>` paths are rewritten in
Markdown files, outside fenced code. Other mentions of the old path are listed: other file types, fenced
code, URLs, symlinks, text it cannot decode. Files over 20 MB are not read. Moves and link fixes are
staged, nothing is committed or deleted, and a failure puts everything back.

Exit status: 0 done or nothing to do, 1 it failed (the message says what was put back), 2 usage error.
"""
import argparse
import os
import posixpath
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
from urllib.parse import quote, unquote

STATES = ("backlog", "in-progress", "archive")
OPEN = ("draft", "in-review", "approved", "pending sign-off")
ROW_STATUSES = ("pending", "in-progress", "done", "deferred", "abandoned")
ARTIFACTS = ("spec.md", "plan.md", "tasks.md", "scope.md")
SKIP_DIRS = {"node_modules", "vendor", "dist", "build", "target", "venv", "__pycache__"}
MARKDOWN = (".md", ".mdx", ".markdown")
MAX_BYTES = 20_000_000
DEEP = "/" + "x/" * 60  # a base for relative paths that climb out of the root

RE_COMMENT = re.compile(r"<!--.*?-->", re.S)
RE_FENCE = re.compile(r"^ {0,3}(?:[-*>] ?)?\s*(`{3,}|~{3,})(.*)$")
RE_STATUS = re.compile(r"^>\s*\**Status\**\s*:\s*(.*)$", re.M | re.I)
RE_STATUS_WORD = re.compile(
    r"(draft|in-review|approved|implemented|superseded|abandoned|pending sign-off)\b\s*(.*)", re.I)
RE_DATE_ONLY = re.compile(r"[\s—–(-]*\d{4}-\d{2}-\d{2}[\s).]*")
RE_BOX = re.compile(r"^- \[([^\]])\] ?(?:Done|Waived|Deferred|Blocked)\b", re.M)
RE_OWNER = re.compile(r"^- \*\*Owner\*\*:[ \t]*(.*)$", re.M)
RE_UNCLAIMED = re.compile(r"$|[—–\[-]|(?:unassigned|unclaimed|none|nobody|tbd|n/a)\b", re.I)
RE_LINK = re.compile(r"(\]\([ \t]*|^[ \t]*\[[^\]\n]+\]:[ \t]*)(<[^>\n]+>|[^)\s<>]+)", re.M)
RE_SCHEME = re.compile(r"[a-z][a-z0-9+.-]*:", re.I)
RE_URL = re.compile(r"[a-z][a-z0-9+.-]*://[^\s<>`]+", re.I)
RE_CLIMB = re.compile(r"(?<![\w./-])(?:\.\./)+[\w@.-][\w@./-]*")


class UsageError(Exception):
    pass


class Failed(Exception):
    pass


def git(root, *args):
    env = dict(os.environ, LC_ALL="C")
    try:
        return subprocess.run(["git", "--literal-pathspecs", "-C", root, *args], env=env, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, encoding="utf-8", errors="surrogateescape")
    except FileNotFoundError:
        return subprocess.CompletedProcess(args, 127, "", "git is not installed")


def find_root(asked):
    start = asked or "."
    if not os.path.isdir(start):
        raise UsageError("%s is not a directory" % start)
    top = git(start, "rev-parse", "--show-toplevel")
    if top.returncode and "not a git repository" not in top.stderr:
        raise UsageError("git cannot read this repository: %s" % top.stderr.strip())
    return asked or (top.stdout.strip() if top.returncode == 0 else ".")


def join(root, path):
    return os.path.join(root, *path.split("/"))


def rel(path, start):
    return posixpath.relpath(DEEP + path, DEEP + start)


def decode(raw):
    if raw is None or b"\0" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def read_bytes(path):
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except OSError:
        return None


def by_fence(text):
    """[(inside a fenced block, lines)] for the whole text, line endings kept."""
    parts, fence = [(False, [])], None
    for line in text.splitlines(keepends=True):
        mark = RE_FENCE.match(line.rstrip("\r\n"))
        opens = fence is None and mark and not (mark.group(1)[0] == "`" and "`" in mark.group(2))
        if opens:
            fence = mark.group(1)
            parts.append((True, []))
        parts[-1][1].append(line)
        closes = mark and fence and not opens and mark.group(1).startswith(fence) and not mark.group(2).strip()
        if closes:
            fence = None
            parts.append((False, []))
    return parts


# --- what each folder is -------------------------------------------------------------------------

class Feature:
    def __init__(self, specs, slug, state):
        self.specs, self.slug, self.state = specs, slug, state  # state is None on the flat layout
        self.path = posixpath.join(specs, state, slug) if state else posixpath.join(specs, slug)
        self.names = (slug, self.path, posixpath.join(specs, slug))
        self.target = self.reason = None

    @property
    def home(self):
        return posixpath.join(self.specs, self.target, self.slug)


def artifact(folder, name):
    text = decode(read_bytes(os.path.join(folder, name)))
    if text is None:
        return None
    text = RE_COMMENT.sub("", text.replace("\r\n", "\n"))
    return "".join("".join(lines) for fenced, lines in by_fence(text) if not fenced)


def classify_scope(text):
    column, statuses = None, []
    for line in text.split("\n"):
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if column is None:
            names = [c.lower() for c in cells]
            column = names.index("status") if "status" in names else None
        elif not all(set(c) <= set(":- ") for c in cells):
            cell = cells[column].strip("*` ").lower() if column < len(cells) else ""
            statuses.append(next((s for s in ROW_STATUSES if cell.startswith(s)), None))
    if not statuses or None in statuses:
        return None, "scope.md has a row with no known Status"
    if all(s in ("done", "abandoned") for s in statuses):
        return "archive", "every capability is done or abandoned"
    if any(s in ("done", "in-progress") for s in statuses):
        return "in-progress", "some capabilities started, some still open"
    return "backlog", "no capability started"


def classify(folder):
    """(state, reason), or (None, why it is not clear)."""
    spec = artifact(folder, "spec.md")
    if spec is None:
        scope = artifact(folder, "scope.md")
        return classify_scope(scope) if scope is not None else (None, "no readable spec.md or scope.md")
    line = RE_STATUS.search(re.split(r"^## ", spec, maxsplit=1, flags=re.M)[0])
    if not line:
        return None, "spec.md has no `> Status:` line in its header"
    status = line.group(1).strip().strip("*`").strip()
    match = RE_STATUS_WORD.match(status)
    if not match:
        return None, "unknown Status: %s" % status
    word, rest = match.group(1).lower(), match.group(2).strip()
    tasks = spec + "\n" + (artifact(folder, "tasks.md") or "")
    boxes = [m.group(1) for m in RE_BOX.finditer(tasks)]
    if word in OPEN:
        claimed = any(not RE_UNCLAIMED.match(m.group(1).strip()) for m in RE_OWNER.finditer(tasks))
        if claimed or any(b != " " for b in boxes):
            return "in-progress", "%s, work started" % word
        return "backlog", "%s, not started" % word
    if word in ("superseded", "abandoned"):
        if re.search(r"\?|\bin part\b|partial|parcial|pending", rest, re.I):
            return None, "not sure this is finished: %s" % status
        return "archive", word
    if re.search(r"rollout|stage|blocked|pending", rest, re.I):
        return "in-progress", status
    if "!" in boxes:
        return "in-progress", "implemented, with a blocked task"
    if rest and not RE_DATE_ONLY.fullmatch(rest):
        return None, "not sure this is finished: %s" % status
    unticked = boxes.count(" ")
    return "archive", "implemented" + (", but %d of its tasks not ticked" % unticked if unticked else "")


# --- finding the features ------------------------------------------------------------------------

def is_repo(path):
    return os.path.lexists(os.path.join(path, ".git"))


def specs_folders(root):
    """(paths, skipped) of every folder named specs."""
    found, skipped = [], []
    for current, dirs, _ in os.walk(root):
        if current != root and is_repo(current):
            dirs[:] = []
            continue
        if "specs" in dirs:
            full = os.path.join(current, "specs")
            path = os.path.relpath(full, root).replace(os.sep, "/")
            if os.path.islink(full) or is_repo(full):
                skipped.append((path, "a symlink or another repository"))
            else:
                found.append(path)
        dirs[:] = sorted(d for d in dirs if d != "specs" and d not in SKIP_DIRS and not d.startswith("."))
    return found, skipped


def subfolders(path):
    return sorted(e.name for e in os.scandir(path)
                  if e.is_dir(follow_symlinks=False) and not e.name.startswith("."))


def has_artifact(path):
    return any(os.path.isfile(os.path.join(path, a)) for a in ARTIFACTS)


def discover(root):
    """(features, unclear) where unclear is a list of (path, why)."""
    folders, unclear = specs_folders(root)
    features = []
    for specs in folders:
        base = join(root, specs)
        flat = subfolders(base)
        placed = {s: subfolders(os.path.join(base, s)) for s in STATES if s in flat}
        candidates = [os.path.join(base, d) for d in flat]
        candidates += [os.path.join(base, s, d) for s, names in placed.items() for d in names]
        if not any(map(has_artifact, candidates)):
            continue  # a test suite's specs/, not this skill's
        for name in flat:
            if name not in STATES and name.lower() not in STATES:
                features.append(Feature(specs, name, None))
            elif name not in STATES or has_artifact(os.path.join(base, name)):
                unclear.append((posixpath.join(specs, name), "it clashes with the name of a state folder"))
        for state, names in placed.items():
            features += [Feature(specs, d, state) for d in names]
        unclear += [(posixpath.join(specs, e.name), "a loose file, not a feature folder")
                    for e in os.scandir(base) if e.is_file() and e.name.lower().endswith(MARKDOWN)
                    and e.name.lower() not in ("readme.md", "index.md")]
    places = {}
    for f in features:
        places.setdefault((f.specs, f.slug), []).append(f)
    kept = []
    for group in places.values():
        if len(group) > 1:
            unclear += [(f.path, "the same slug is in more than one folder") for f in group]
            continue
        feature = group[0]
        feature.target, feature.reason = classify(join(root, feature.path))
        kept.append(feature)
    return kept, unclear


def named(features, unclear, name):
    name = name.strip("/")
    hits = [f for f in features if name in f.names]
    if len(hits) == 1:
        return hits[0]
    if hits:
        raise UsageError("%s: more than one feature, give its path" % name)
    why = [reason for path, reason in unclear if name == path or path.endswith("/" + name)]
    raise UsageError("%s: %s" % (name, why[0] if why else "no such feature"))


# --- links ---------------------------------------------------------------------------------------

class Links:
    """Rewrites paths for the features that move."""

    def __init__(self, root, features):
        self.root = root
        self.moves = {f.path: f.home for f in features if f.path != f.home}
        slugs = sorted({p.split("/")[-1] for p in self.moves}, key=len, reverse=True)
        names = "|".join(map(re.escape, slugs))
        end = r"(?![\w-]|\.\w)"
        self.mention = re.compile(r"(?<![\w./@:}>~=-])(/?(?:[\w.@-]+/)*)specs/(?:(?:%s)/)?(?:%s)%s"
                                  % ("|".join(STATES), names, end))
        tails = {"/".join(["specs"] + p.split("specs/")[-1].split("/")) for p in self.moves}
        self.stale = re.compile("(?:%s)%s" % ("|".join(re.escape(t) for p in tails for t in {p, quote(p)}), end))
        self.cites = re.compile("|".join(re.escape(t) for s in slugs for t in {s, quote(s)}).encode("utf-8"))

    def moved(self, path):
        parts = path.split("/")
        for n in range(len(parts), 0, -1):
            head = "/".join(parts[:n])
            if head in self.moves:
                return "/".join([self.moves[head]] + parts[n:])
        return path

    def link(self, target, file):
        """New target for a Markdown link in `file` (its path before the moves)."""
        if target.startswith("<"):
            return "<" + self.link(target[1:-1], file) + ">"
        if RE_SCHEME.match(target) or target.startswith(("#", "?", "//")) or "<" in target:
            return target
        path, tail = re.match(r"([^#?]*)(.*)", target, re.S).groups()
        plain = unquote(path)
        here, there = posixpath.dirname(file), posixpath.dirname(self.moved(file))
        rooted = plain.startswith("/")
        old = posixpath.normpath(plain.lstrip("/") if rooted else posixpath.join(here, plain))
        new = self.moved(old)
        if new == old if rooted else rel(new, there) == rel(old, here):
            return target
        result = "/" + new if rooted else rel(new, there)
        if plain.startswith("./") and not result.startswith("."):
            result = "./" + result
        result += "/" if plain.endswith("/") else ""
        return (quote(result, safe="/@+,;=!$&'~") if plain != path else result) + tail

    def bare(self, match, file):
        """New text for a bare `specs/<slug>` path, looked up from `file`'s folder towards the root."""
        prefix, text = match.group(1), match.group(0)
        here = posixpath.dirname(file)
        bases = ["" if prefix.startswith("/") else here]
        while bases[-1] and not prefix.startswith((".", "/")):
            bases.append(posixpath.dirname(bases[-1]))
        for base in bases:
            old = posixpath.normpath(posixpath.join(base, text.lstrip("/")))
            if old in self.moves:
                new = self.moves[old]
                if prefix.startswith("."):
                    return rel(new, posixpath.dirname(self.moved(file)))
                return prefix + "specs/" + "/".join(new.split("/")[-2:])
            if not old.startswith("..") and os.path.exists(join(self.root, old)):
                return text  # a real path that is not moving
        return text

    def rewrite_line(self, line, file):
        """(new line, [(old, new)])."""
        changes = []

        def keep(old, new):
            if new != old:
                changes.append((old, new))
            return new

        def plain(text):
            out, last = [], 0
            for url in RE_URL.finditer(text):
                out += [self.mention.sub(lambda m: keep(m.group(0), self.bare(m, file)), text[last:url.start()]),
                        url.group(0)]
                last = url.end()
            return "".join(out) + self.mention.sub(lambda m: keep(m.group(0), self.bare(m, file)), text[last:])

        out, last = [], 0
        for m in RE_LINK.finditer(line):
            out += [plain(line[last:m.start()]), m.group(1), keep(m.group(2), self.link(m.group(2), file))]
            last = m.end()
        new = "".join(out) + plain(line[last:])
        if any("specs/" + p.split("specs/")[-1] in line and "specs/" + h.split("specs/")[-1] in line
               for p, h in self.moves.items()):
            return line, []  # it names the old and the new place, so it tells of the move itself
        return new, changes


def listed_files(root, folders):
    """Tracked and untracked files, plus the spec folders even where git ignores them."""
    listed = git(root, "ls-files", "-co", "--exclude-standard", "-z")
    files = set()
    if listed.returncode == 0:
        files.update(p for p in listed.stdout.split("\0") if p)
    else:
        folders = ["."]
    for folder in folders:
        for current, dirs, names in os.walk(join(root, folder)):
            if current != root and is_repo(current):
                dirs[:] = []
                continue
            linked = [d for d in dirs if os.path.islink(os.path.join(current, d))]
            dirs[:] = [d for d in dirs if d not in SKIP_DIRS and not d.startswith(".")]
            files.update(os.path.relpath(os.path.join(current, n), root).replace(os.sep, "/")
                         for n in names + linked)
    return sorted(files)


class Plan:
    def __init__(self, root, features):
        self.root = root
        self.links = Links(root, features) if any(f.path != f.home for f in features) else None
        self.moves = self.links.moves if self.links else {}
        self.edits = {}      # file -> (old bytes, new bytes)
        self.changes = []    # "file:line  old -> new"
        self.leftovers = []  # "file:line  text"
        self.markdown = []   # Markdown files whose links the moves can touch
        if self.links:
            for path in listed_files(root, list(self.moves)):
                full = join(root, path)
                if "/skills/spec-driven/" in "/" + path:
                    continue  # an installed copy of this skill, whose examples name made-up specs
                if os.path.islink(full):
                    self.symlink(path, os.readlink(full))
                elif os.path.isfile(full) and os.path.getsize(full) <= MAX_BYTES:
                    self.file(path, read_bytes(full))

    def moved(self, path):
        return self.links.moved(path) if self.links else path

    def symlink(self, path, target):
        here = posixpath.dirname(path)
        if not os.path.isabs(target):
            old = posixpath.normpath(posixpath.join(here, target.replace(os.sep, "/")))
            if rel(self.moved(old), posixpath.dirname(self.moved(path))) != rel(old, here):
                self.leftovers.append("%s  symlink to %s" % (self.moved(path), target))

    def file(self, path, raw):
        moves = self.moved(path) != path
        if raw is None or not moves and not self.links.cites.search(raw):
            return
        text = decode(raw)
        if text is None:
            if b"\0" not in raw and self.links.stale.search(raw.decode("latin-1")):
                self.leftovers.append("%s  names a moved path, but it is not UTF-8" % self.moved(path))
            return
        markdown = path.lower().endswith(MARKDOWN)
        if markdown:
            self.markdown.append(path)
        out, number = [], 0
        for fenced, lines in by_fence(text) if markdown else [(True, text.splitlines(keepends=True))]:
            for line in lines:
                number += 1
                new, changes = (line, []) if fenced else self.links.rewrite_line(line, path)
                out.append(new)
                self.changes += ["%s:%d  %s -> %s" % (path, number, a, b) for a, b in changes]
                if self.is_leftover(new, path, moves):
                    self.leftovers.append("%s:%d  %s" % (self.moved(path), number, new.strip()[:110]))
        new = "".join(out)
        if new != text:
            self.edits[path] = (raw, new.encode("utf-8"))

    def is_leftover(self, line, path, moves):
        if self.links.stale.search(line):
            return True
        here = posixpath.dirname(path)
        return moves and any(os.path.exists(join(self.root, posixpath.join(here, m.group(0))))
                             for m in RE_CLIMB.finditer(RE_LINK.sub("", line)))

    def health(self, now):
        """{file: [(link, whether it resolves)]}, at the place each file is before or after the moves."""
        result = {}
        for path in self.markdown:
            place = self.moved(path) if now else path
            result[path] = []
            for m in RE_LINK.finditer(decode(read_bytes(join(self.root, place))) or ""):
                target = m.group(2).strip("<>")
                clean = unquote(re.split(r"[#?]", target)[0])
                local = clean and not RE_SCHEME.match(target) and not clean.startswith("/")
                full = os.path.join(join(self.root, posixpath.dirname(place)), clean)
                result[path].append((target, not local or os.path.exists(full)))
        return result

    def uncommitted(self):
        """Files this plan touches that already differ from the last commit, untracked ones included."""
        prefix = git(self.root, "rev-parse", "--show-prefix").stdout.strip()
        status = git(self.root, "status", "--porcelain", "-z", "--no-renames", "-uall").stdout
        paths = [entry[3:] for entry in status.split("\0") if entry]
        paths = [p[len(prefix):] for p in paths if p.startswith(prefix)]
        return sorted(p for p in paths if p in self.edits or self.moved(p) != p)


# --- moving --------------------------------------------------------------------------------------

def move(root, old, new):
    if git(root, "ls-files", "--", old).stdout.strip():
        for wait in (0.3, 1, None):
            result = git(root, "mv", "--", old, new)
            if result.returncode == 0:
                return
            if wait is None or "index.lock" not in result.stderr:
                raise OSError(result.stderr.strip())
            time.sleep(wait)
    os.rename(join(root, old), join(root, new))  # untracked, ignored, or no git here


def write(path, data):
    """Replace the file in one step, so that it is never left half written."""
    handle, temporary = tempfile.mkstemp(dir=os.path.dirname(path) or ".")
    try:
        with os.fdopen(handle, "wb") as fh:
            fh.write(data)
        shutil.copymode(path, temporary)
        os.replace(temporary, path)
    except BaseException:
        os.unlink(temporary)
        raise


def undo_move(root, old, new):
    if os.path.lexists(join(root, new)) and not os.path.lexists(join(root, old)):
        move(root, new, old)


def undo_write(path, data):
    if read_bytes(path) != data:
        write(path, data)


def apply(root, plan):
    for path in plan.edits:
        full = join(root, path)
        if not os.access(full, os.W_OK) or not os.access(os.path.dirname(full) or ".", os.W_OK):
            raise Failed("%s is not writable. Nothing was changed." % path)
    for new in plan.moves.values():
        if os.path.lexists(join(root, new)):
            raise Failed("%s already exists. Nothing was changed." % new)
    undo = []

    def stop(*_):
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        for old, new in plan.moves.items():
            parent = os.path.dirname(join(root, new))
            if not os.path.isdir(parent):
                os.mkdir(parent)
                undo.append((parent, os.rmdir, (parent,)))
            undo.append(("%s is still at %s" % (old, new), undo_move, (root, old, new)))
            move(root, old, new)
        for path, (old, new) in plan.edits.items():
            place = join(root, plan.moved(path))
            undo.append(("%s keeps its new links" % path, undo_write, (place, old)))
            write(place, new)
    except BaseException as error:
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        left = []
        for what, action, args in reversed(undo):
            try:
                action(*args)
            except Exception as problem:  # keep undoing the rest
                if action is not os.rmdir:
                    left.append("  %s (%s)" % (what, problem))
        state = "Everything was put back." if not left else "NOT put back:\n" + "\n".join(left)
        raise Failed("%s\n%s" % (str(error) or "interrupted", state))


# --- the command ---------------------------------------------------------------------------------

def show(title, lines, none=False):
    if lines or none:
        print("\n%s%s" % (title, " (%d):" % len(lines) if lines else ": none"))
    for line in lines:
        print("  " + line)


def select(root, args):
    """(features that have a place, unclear)."""
    features, unclear = discover(root)
    only = [named(features, unclear, name) for name in args.only]
    chosen = []
    for choice in args.place:
        name, _, folder = choice.rpartition("=")
        if not name or folder not in STATES:
            raise UsageError("--place takes SLUG=FOLDER, with FOLDER one of %s" % ", ".join(STATES))
        feature = named(features, unclear, name)
        if only and feature not in only:
            raise UsageError("--place %s: --only leaves that feature out" % choice)
        feature.target, feature.reason = folder, "chosen with --place"
        chosen.append(feature)
    if only:
        features, unclear = only, []
    for f in features:
        # approved work sits in in-progress from the start of Phase 5, before its first claim
        if f not in chosen and f.state == "in-progress" and f.reason == "approved, not started":
            f.target = f.state
    return features, unclear


def run(args):
    root = find_root(args.root)
    features, unclear = select(root, args)
    unknown = [(f.path, f.reason) for f in features if not f.target and f.state]
    unclear += [(f.path, f.reason) for f in features if not f.target and not f.state]
    features = sorted((f for f in features if f.target), key=lambda f: (STATES.index(f.target), f.path))
    plan = Plan(root, features)
    before = plan.health(now=False) if args.apply else {}
    dirty = plan.uncommitted()
    if args.apply and plan.moves:
        apply(root, plan)
        clean = [plan.moved(p) for p in plan.edits if p not in dirty]
        tracked = [p for p in git(root, "ls-files", "-z", "--", *clean).stdout.split("\0") if p] if clean else []
        if tracked:
            git(root, "add", "--", *tracked)

    show("Moved" if args.apply else "To move",
         ["%s -> %s  [%s]" % (f.path, f.home, f.reason) for f in features if f.path != f.home])
    show("Links fixed" if args.apply else "Links to fix", plan.changes)
    show("Left alone, not clear where they go", ["%s  [%s]" % u for u in sorted(unclear)])
    show("Already in a state folder, with a Status the script cannot read", ["%s  [%s]" % u for u in sorted(unknown)])
    show("Not rewritten, check by hand", plan.leftovers)
    show("Already had uncommitted changes" + (", which are not staged" if args.apply else ""),
         [plan.moved(p) if args.apply else p for p in dirty])
    if args.apply and plan.moves:
        after = plan.health(now=True)
        show("Links this move broke", ["%s  %s" % (plan.moved(p), new[0]) for p in before
                                       for old, new in zip(before[p], after[p]) if old[1] and not new[1]], none=True)
    placed = sum(f.path == f.home for f in features) + len(unknown)
    print("\n%d already in place." % placed if placed else "")
    if not plan.moves:
        print("Nothing to move.")
    elif args.apply:
        print("Done. The moves and the link fixes are staged, nothing was committed.")
    else:
        print("Preview only, nothing was changed. Run it again with --apply to do it.")


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--root", help="directory to work on (default: the current git repository)")
    parser.add_argument("--apply", action="store_true", help="do it; without this it only previews")
    parser.add_argument("--only", action="append", default=[], metavar="SLUG", help="limit it to this feature")
    parser.add_argument("--place", action="append", default=[], metavar="SLUG=FOLDER", help="choose the folder")
    try:
        run(parser.parse_args())
    except UsageError as error:
        print("error: %s" % error, file=sys.stderr)
        return 2
    except Failed as error:
        print("error: %s" % error, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
