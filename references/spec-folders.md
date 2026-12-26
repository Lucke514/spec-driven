# Spec folders

Where a feature's folder lives, when it moves, and the `organize` command. Creating a feature needs only SKILL.md core rule 3. Load this before each move below, when it is not clear where a feature lives, and when the user asks to organize, sort, standardize or archive the specs a repo already has.

## The three folders

`Status` stays the source of truth. The folder shows it to someone browsing the repo.

| Folder | What it holds |
|---|---|
| `specs/backlog/<slug>/` | Work nobody has started: `draft`, `in-review`, `pending sign-off` or `approved`, with Phase 5 not entered |
| `specs/in-progress/<slug>/` | From Phase 5 until plain `implemented`: `approved` with work started, an amendment `in-review` on started work, and `implemented — rollout in progress …` or `implemented — T4 blocked …` |
| `specs/archive/<slug>/` | Finished or dropped: plain `implemented`, `superseded`, `abandoned` |

- **Blocked or deferred work does not move a feature.** The task's box records it. A plain `implemented` spec whose `tasks.md` holds a `- [>] Deferred` entry is archived, and Resuming work still lists it.
- **A Large parent** (`scope.md`, no `spec.md`) moves by its rows: `backlog` until a capability starts, `in-progress` while any row is open, `archive` once every row is `done` or `abandoned`. Each capability moves on its own.
- **Reserved names** — `backlog`, `in-progress` and `archive` are never slugs.
- A folder with nothing in it may be absent: git does not keep empty folders.
- In a monorepo, each package's `specs/` has its own three folders.

## Finding a feature

Look the slug up in the three folders, then directly under `specs/`. Every `specs/<slug>/` in this skill means the place the feature is in now. The slug is unique across all four places.

**A repo on the flat layout** has features directly under `specs/` and none of the three folders. Everything keeps working there: create new features flat too, skip the moves below, and offer the `organize` command once, in one line. Never reorganize the repo as a side effect of a feature. Once any of the three folders exists, or `specs/` has no feature yet, use the three folders.

## When a feature moves

The agent moves it, in the same commit as the Status change that causes the move, or in the first Phase 5 commit. It is a workflow edit and needs no approval of its own.

| Moment | To |
|---|---|
| Phase 1 creates the feature (Phase 0, for a Large parent) | `backlog` |
| Phase 5 is entered, before the baselines | `in-progress` |
| Status becomes plain `implemented`, `superseded` or `abandoned` | `archive` |
| An archived feature is reopened | `in-progress` if a task is ticked or claimed, else `backlog` |

Never move a folder by hand, because the links break. Edit the Status first, then run the script, which moves the folder, fixes the links and stages both. Everywhere in this file, `<skill>` is the directory holding this skill's `SKILL.md`:

```
python3 <skill>/scripts/organize.py --apply --only <slug>
python3 <skill>/scripts/organize.py --apply --only <slug> --place <slug>=in-progress   # entering Phase 5
```

Entering Phase 5 needs `--place`, because nothing in the artifacts says yet that work started. Your own Status edit is not staged by the script: `git add` the feature's folder before committing. Read what it prints, and fix each line under "Not rewritten" that is a live path. Without Python, use `git mv` and then fix every `specs/<slug>` path and relative link by hand.

- **A move is not a content edit.** Leave `Last updated` alone. A commit that only moves the folder or rewrites its links is never drift, a hand-edit or a bookkeeping miss, and does not invalidate a converged Phase 7 pass. To read past it, use `git log --follow -- <artifact>`.
- **On another branch the feature may sit in another folder.** Match features across branches by slug, never by path. After a merge, run the preview: features that existed only on the other branch can land flat, and one slug can end up in two folders. Then keep the folder its Status calls for and carry the other side's edits into it.

## The organize command

`/spec-driven organize`, or the same request in the user's own words. It puts the features already in the repo into the three folders. It is not a feature: no depth, no spec, no phases.

1. **Preview.** Run `python3 <skill>/scripts/organize.py` from the user's repo. It changes nothing. It reads every `specs/` in the repo, packages included (not dependency, build or dot folders, submodules or nested repositories), and prints what would move and why, each link it would fix, what it cannot place, and the mentions it will not rewrite.
2. **Prepare a proposal for what it cannot place.** Read each folder under "Left alone", and pick a place with its reason, or leave it where it is. Never edit a Status to make it fit; where one is not a value this skill knows, suggest the right one to the user.
3. **Ask once**, in one message, and wait for a yes. With no one answering, stop at the preview. Show:
   - the moves by folder, with any feature marked `implemented` that still has unticked tasks;
   - your proposals from step 2;
   - what you will fix by hand from "Not rewritten", such as CODEOWNERS;
   - the files that already had uncommitted changes;
   - other branches with specs, from the overlap scan's step 2 ([team-and-review.md](team-and-review.md)): those features stay where they are until each branch merges.
4. **Apply.** Run it with `--apply`, plus one `--place <slug>=<folder>` for each place the user chose. If it fails it puts everything back and says so.
5. **Check.** "Links this move broke" reads `none`, or you fix what it lists. Fix each "Not rewritten" line that is a live path. In CODEOWNERS and CI filters write `specs/*/<slug>/`, which survives the next move. Leave what records the past, such as a path at an old commit. Then run the preview again: it has nothing to move.
6. **Commit** where the user allows commits. The script staged its moves and link fixes, and left out files that already had uncommitted changes. Add your own fixes, check `git diff --staged`, and commit as `chore: organize specs into state folders`, or in the project's own format.
7. **Report** in a few lines: how many went to each folder, what stayed out and why, and anything left for the user.

Running it again is safe: it moves only what is out of place.
