# spec-driven

An [Agent Skill](https://agentskills.io) for **spec-driven development (SDD)**: the agent writes and gets approval on a spec, a plan, and a task breakdown — as files in your repo — before writing any code, then verifies the finished code against the spec.

## Workflow

```
specify → clarify → plan → tasks → implement → document → verify
```

The planning phases produce artifacts under `specs/<state>/<feature-slug>/` in your project:

| Artifact | Contents |
|---|---|
| `spec.md` | What & why — testable requirements (R#), edge cases (E#), non-goals, decisions, success criteria (SC#) |
| `plan.md` | How — components (C#) mapped to requirements, build order, risks |
| `tasks.md` | Single-session tasks (T#) with acceptance criteria and a verify command |

The agent asks its clarifying questions, then stops once for your review of the whole proposal (spec, plan, tasks together) and again before implementing any gaps verification finds, and requirements, edge cases, components, and tasks are cross-referenced by ID so the final verification pass is mechanical: every requirement and edge case gets a verdict (met / partially met / not met / spec drift / superseded / deferred).

Two things ship with every feature, enforced as pass/fail gates:

- **Clean code** — no dead code, debug leftovers, commented-out blocks, duplication, or magic values survive a task; the project's lint/format/type/test commands are recorded in the plan and must show no new failures against their recorded baseline before any task is marked done.
- **Documentation in the repo** — a `docs/<feature>.md` page plus README/CHANGELOG updates, verified against actual behavior like any other requirement.

The structural checks are a script, not prose the agent re-reads: `scripts/validate.py` (Python 3.8+, no dependencies) checks a feature's artifacts before every presentation — header and Status, leftover `[NEEDS CLARIFICATION]` markers, unique ids, and that every requirement maps to a component and to a task whose **Verify** names its evidence. Run it yourself with `python3 scripts/validate.py specs/<state>/<slug>`; it prints `file:line: error|warning: message` and exits 1 on any error.

Depth adapts to the work — trivial changes skip SDD entirely; small features collapse to a single file; large requests are split into one spec per capability.

## Install

From [skills.sh](https://skills.sh):

```bash
npx skills add Lucke514/spec-driven
```

Or manually — clone into your agent's skills directory:

```bash
git clone https://github.com/Lucke514/spec-driven ~/.claude/skills/spec-driven
```

## Usage

Just ask for a feature and mention the workflow ("let's do this spec-first"), or invoke it directly:

```
/spec-driven add user authentication with email + password
```

### Organize the specs you already have

Features live in three folders, and the agent moves them as they advance:

```
specs/
├── backlog/       # not started: being specified, or approved and waiting
├── in-progress/   # being built, until merged and verified
└── archive/       # implemented, superseded or abandoned
```

If your repo has specs directly under `specs/`, one prompt puts them in place:

```
/spec-driven organize
```

It reads each spec's Status, shows what it will move, and asks before moving anything. Moves use `git mv` and the links to what moves are fixed in your Markdown files; other mentions of the old path are listed. Folders it cannot classify are listed and left alone. Monorepos with several `specs/` folders work, and running it twice is safe. Needs Python 3.8+. Until you run it, the skill keeps working with your current layout.

To see the plan yourself, without the agent: `python3 .claude/skills/spec-driven/scripts/organize.py`.

## Layout

```
SKILL.md                     # the workflow and its rules
assets/                      # templates: spec, plan, tasks, feature docs
references/                  # loaded on demand: specs, sign-off, implement, verification, lifecycle, spec folders, …
scripts/validate.py          # deterministic checks for spec.md / plan.md / tasks.md
scripts/organize.py          # moves features between the state folders and fixes the links
tests/validator/             # validator fixtures; run.sh checks them
tests/organize/              # tests for organize.py
tests/budget.py              # words loaded per depth path; fails over budget
```

## Changelog

See [CHANGELOG.md](CHANGELOG.md).

## License

[MIT](LICENSE)
