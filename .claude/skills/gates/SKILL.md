---
name: gates
description: "Show the two gates of forge's workflow and every +keyword the owner can answer a gate with: what each runs, what it costs, and how to chain them. Use for /gates, 'what are my options', 'gate keywords', or whenever a gate is reached."
argument-hint: "[+keyword+keyword … | go]"
---

# The gates

Forge front-loads every decision (`CLAUDE.md`, standing rules). The owner is the gate: at two points the agent stops, says what it is about to do, recommends checks, **prints the table below**, and waits. The owner answers with keywords. This file is the one place the keywords are defined; a gate message, `/gates` and `CLAUDE.md` all take them from here.

When this skill is invoked with no keyword, print the two tables and the chaining rule, and say which gate (if any) is open right now. When it is invoked with keywords, treat them as the owner's answer to the open gate.

## The two gates

| Gate | When the agent stops | What it says |
|---|---|---|
| **Gate 1: before building** | before starting any backlog item or any change that is not purely mechanical | what is about to be built, the size it judges it to be, and the checks it recommends |
| **Gate 2: before pushing** | when everything is ready to push to `reh3376_dev01` and nothing has been pushed | what is ready, the checks it recommends, and why |

**A gate reopens.** If a design question appears while building that the record did not settle, the agent stops and opens gate 1 again. It does not decide it alone and carry on.

**Size, said in one line at gate 1:** *mechanical* (a rename, a move with no change of behaviour, a documents-only change): no design step is recommended, and the reason is given. *Small* (a fix with a clear local cause): `+standard`. *A decision* (a new capability; a contract, schema or spec kind; the write path, the transport, time or security): `+design`.

## The brief at gate 1 (the owner, 2026-12-02)

Before a design, or a question about one, reaches the owner, one page answers seven tests. The owner can stop the item there. The tests come from `docs/decisions/objective-and-order-of-work.md` §8, where each has the case it was learned from.

| # | Test | Passes when |
|---|---|---|
| 1 | **Place** | it names the step of the line it serves (`docs/ROADMAP.md` §4), or says "off the line" with the owner's placement in their words |
| 2 | **Contract first** | each state the design handles cites the clause that lets it exist (the proto, a spec version, a governed list, a signed record). Where the contract is not enforced, the check goes where the value enters; there is no fallback. A code that crosses the wire comes from a governed list |
| 3 | **Origin** | it says where the fault first arises, under which signed clause, and who prevents it there. Handling it downstream has a stated reason. The signed records and established practice were read first |
| 4 | **Objective** | it names the clause and the point of the primary objective it makes true. No mark is dropped on the way to a figure. Nothing fixes who or what a participant is |
| 5 | **Cost in numbers** | it gives the cost in normal running, in a fault and at a hundred times the size, and what bounds its growth; measured where a run can settle it, and never a guess given as a number |
| 6 | **Alternatives** | at least two, one at another layer or reusing what exists, each rejected with a reason |
| 7 | **Smallest honest form** | it meets the owner's sentence and the line's step and nothing more. Its proofs cover only states the system can reach, and each can fail for the reason it claims |

An item that arises inside another gets its own gate 1, not the current item's momentum. The adversarial review (`+attack`) is recommended where `CLAUDE.md` puts `interrogate`: the plant write path, interlocks, time checks and the link. The pick-up point of `docs/WHERE-WE-ARE.md` says what was done last and what comes next, and no more.

## Keywords at gate 1 (design)

| Keyword | Runs | Cost |
|---|---|---|
| `go` | build now, with no design step. For mechanical work; for anything else the agent says what is being skipped | none |
| `+standard` | `+problem +ground +cases`: the standard design pass, with no extra agents. The usual answer for work that is not mechanical | low |
| `+problem` | pstack `in-your-own-words`: the goal and the problem restated; the owner confirms or corrects | low |
| `+ground` | pstack `how` and `why`: what exists today and why it is shaped so, with the signed records that bear on it | low |
| `+sharpen` | pstack `sharpen`: what a top professional would do that was not asked for, and what other than the agent or the owner would show the result is right | low |
| `+shape` | pstack `architect`: two different shapes, and the one where each piece of state has one owner | medium |
| `+arena` | pstack `arena`: several candidates in parallel, the strongest parts merged | high (several agents) |
| `+swarm` | pstack `swarm`: parallel workers, each on its own slice or racing on one brief, one report. For coverage: an audit of many areas against one yardstick | high (several agents) |
| `+cases` | Forge's own list, below: the design taken through each case, with what each changed | low |
| `+attack` | pstack `interrogate`: adversaries try to break the design; only findings a run proves survive | high (several agents) |
| `+laws` | the "always", "never" and "exactly once" statements named, and their proofs planned (pstack `create-formal-verification-skill` when built) | low |
| `+chart` | a state chart of the design (pstack `statechart` when a TLA+ model exists; otherwise drawn from the record) | low |
| `+design` | `+problem +ground +sharpen +shape +cases +attack +laws`, in that order, ending in a record under `docs/decisions/` | high |

## Keywords at gate 2 (ship)

| Keyword | Runs | Cost |
|---|---|---|
| `go` | push now, with nothing added | none |
| `+blast` | pstack `blast-radius`: what the change breaks elsewhere, with the one fact it is safe because of proven by running code | medium |
| `+verify` | pstack `maintain-formal-verification-skill`: the formal proofs brought back in line with the code | medium |
| `+attack` | pstack `interrogate` on the finished change | high (several agents) |
| `+prove` | pstack `principle-prove-it-works`, as a script: the check on the real artifact is written down, rerun at the gate and its output shown; a check worth keeping becomes a test | low |
| `+ship` | `+blast +verify +prove` | medium |

**What gate 2 always says, whatever the answer** (working principle 1): what was run on the real thing and what it showed, or plainly that it was not proved and why. `go` never means "push without proving"; `+prove` adds the script and its output.

## At either gate

| Reply | Meaning |
|---|---|
| `go` | proceed with nothing added (it is the first row of each gate's table) |
| `+a+b` or `+a +b` | run both; spaces do not matter and neither does the order typed |
| `+a go` | run it, then proceed without asking again if it found nothing |
| anything else | the agent says it does not know the keyword and prints the tables; it never guesses |

**Order.** Keywords run in the order of the tables, whatever order they were typed in. `+design` stops for the owner after `+problem` and again at the record's questions, which are asked one at a time. A question goes to the owner only when it is theirs: a change to something they decided or signed, the scope, the order of work, a name. The agent settles design mechanics, writes them in the record as choices made, and the owner reads them before signing. Each question is one decision, in plant terms with an example, asked as a dialog with a recommended option and room for the owner's own words (the owner, 2026-11-23 and 2026-11-28; `CLAUDE.md`, standing rules).

**What ran is written down.** The commit message carries one line, for example `Checks: blast (no risk confirmed), verify (in sync)`, or `Checks: none (documents only; the owner said go)`.

## The cases of `+cases`

The design is taken through each of these, and the record shows what each changed. A case that does not apply is said to not apply, with the reason.

1. **Scale:** a hundred times the data, the tags, the users, the modules.
2. **Change while in use:** a setting, a grant, a spec or a schema changes under something that is running.
3. **A hub cut off:** from the level above, from a module, from its databases; and what happens when it returns.
4. **No person is acting:** a script, a sequence, a scheduled job, another module.
5. **Failure and recovery:** a crash halfway, a retry, a restart, a second run of the same step.
6. **Renaming and migration:** a name, a path, an id or a format that others have stored.
7. **Before it is complete:** how the system behaves while only part of this exists, with no bypass path.
8. **The wrong thing made impossible:** which invalid states the shape still allows to be written.
9. **What it pins:** what becomes hard to change later, and what bounds that.
10. **How it is known to hold:** which statements are laws, and what proves each.

## How the agent runs a pstack skill

pstack is installed per user, not in the repository. Most of its skills are typed by the owner; the agent cannot start them. For a keyword, the agent reads the skill's own instructions from the installed plugin (`~/.claude/plugins/cache/cursor-plugins/pstack/<version>/skills/<name>/SKILL.md`, the newest version present) and follows them. If the plugin or the skill is not there, the agent says so and does not improvise a substitute.

**Forge's rules win over any pstack text** (`CLAUDE.md`, "Skills from the pstack plugin"). In particular a gate is exactly the "question shown to a person" that pstack tells an agent to avoid: here it is required. A subagent started for a keyword is told to install nothing, to touch no running service, to push nothing, and to test against the signed records.
