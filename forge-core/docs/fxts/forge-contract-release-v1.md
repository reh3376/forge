# A contract release: the document, its frozen copies and the rule a release is held by

**Status:** the definition of `docs/decisions/repository-structure.md` §12 (D-17 amendment 3, signed by the owner on 2026-12-02) and of the agreement at Register (D-15 Q-2, Q-3, Q-13, T-3, T-4 as amended; A-24 item 5; FB-164's first part). It is written so that a reader can be built from it alone, in any language. The Python reader is `forge_core.releases.hold`; the hub and the module SDK both use it. Where this text and the tests disagree (`forge-core/tests/releases/`), the tests decide and the text is corrected.

**What it covers.** One governed document per release, the frozen copies of what it names, the hash of a proto file, the rule by which a hub or a module holds a release, the agreement on one release at Register, and the checks made where a release is made: that it only gains on the one before it, and that what it says it carries is so.

**What it does not cover.** Optional features and limits on the wire (Q-3's other half: not carried until something stands behind them, the owner, 2026-12-12); a coded value outside the agreed release refused where it enters (FB-428); one catalogue of every refusal (FB-270); forge-core distributing releases to hubs (D-17 §11). A hub holds only the releases its image carries.

**Conventions.** Every JSON document here is read by `sha256-c14n-v1` (`forge-core/docs/fxts/sha256-c14n-v1.md`). "Digest" is that form's digest: SHA-256 of the canonical bytes, in lower-case hex. "Hex64" is a string of exactly 64 characters `0-9a-f`. "Semver" is a string that is, whole and in ASCII, three numbers joined by `.`, each `0` or a digit `1-9` followed by digits: `1.0.0`, never `01.0.0`, `1.0`, `1.0.0-rc1` or `1.0.0` with a line feed after it. A semver's major is its first number; semver order compares the three numbers in turn.

## 1. Where a release lies

```
forge-core/contract/releases/
  schema/                         the format: releases.schema.json, its registry and versions
  <release>/release.json          the release document
  <release>/proto/<path>          a frozen copy of each proto file it names
  <release>/lists/<list>.list.json  a frozen copy of each governed list it names
```

Every folder under `releases/` other than `schema` is a release folder. A release folder holds exactly the document and the copies it names: nothing else (`forge_core.fxts.locations`, kinds `contract-release`, `frozen-proto`, `frozen-list`). A symbolic link has no place in it: a release folder that is a link, or a link anywhere inside one, to a file or to a folder, keeps it from being held (`symbolic-link`), since the bytes a link reaches are not the bytes the release names. A releases folder that does not exist, is a file or cannot be read holds nothing, and says why; nothing is raised at a Register.

## 2. The document

Written in the format of the governed schema `releases` (`forge-core/contract/releases/schema/`), version 0.1.0:

| Field | What it is |
|---|---|
| `spec_version` | the version of the format, `0.1.0` |
| `release` | the release's name: semver, equal to its folder's name |
| `package` | the proto package every file declares: `forge.v<major>`, the release's major |
| `description` | what the release carries and why it was cut |
| `files.proto` | every proto file of the package: `path` under the include root (`forge/v1/<file>.proto`, the path its imports name) and `hash` (§3) |
| `files.lists` | every governed list whose values cross the wire: `list` and its `spec_hash` |
| `carries` | each coded field (`forge.v1.<Message>.<field>`), the list among `files.lists` that governs its values, and the `member` of that list's entries whose value the field carries (`id`, or another member every entry has as a string, such as a cause's `reaction`); the field carries exactly the values of that member across the list's entries |
| `integrity` | the block every governed document carries; the release's identity is its `spec_hash`, and its hash is the owner's to approve |

No path, list or field is named twice, and every list in `files.lists` is carried by at least one field: a list no field carries does not cross the wire.

Every name in the document (the release, the package, a path, a list, a field, a member, a hash) is matched against its form as a **whole string**: `forge/v1/enums.proto` followed by a line feed is not a path. The schema's patterns end in `(?![\s\S])`, not `$`, because `$` lets a final line feed through; the reader matches each name whole as well, and so does the closed set of governed files.

## 3. A proto file's hash

A proto file is **in form** when its bytes are strict UTF-8, do not begin with a byte-order mark, hold no carriage return, and end in exactly one line feed. A file not in form has no hash.

The hash of a file in form is the digest of the JSON document `{"path": <path>, "text": <text>}`, where `path` is its path under the include root and `text` is its bytes decoded as UTF-8, with no newline translation.

Reading the text with newline translation would give a copy with carriage returns the hash of the original in one language and not in another; requiring the form makes the bytes and the text one thing.

## 4. When a release is held

A hub, and a module's SDK, **hold** a release only when every one of these is true, checked in this order; the first that fails names the release folder's fault:

0. The release folder and everything in it can be read (`folder-unreadable`), and none of it is a symbolic link (`symbolic-link`).
1. `release.json` reads strictly (`document-unreadable`), is in the format its `spec_version` names and names nothing twice (`document-malformed`), and verifies (`hash-mismatch`).
2. Its name is semver (`name-not-semver`), its folder's name (`name-not-folder`), and its major is its package's (`major-not-package`).
3. It is approved: `hash_state` is `approved` and `approved_by` holds at least one letter or digit (`not-approved`).
4. No other folder gives the same name (`name-twice`: neither is held).
5. Every proto file it names has a frozen copy (`proto-missing`), in form (`proto-not-in-form`), with the named hash (`proto-hash-differs`), whose text declares the release's package and nothing else, under `forge/v<major>/` (`proto-package-differs`). This is a reading of the text; the package each file has as the compiler reads it is checked where the release is made (§6), before the owner approves it.
6. Every list it names has a frozen copy (`list-missing`) that reads, is in its format and verifies (`list-unusable`), has the named spec hash (`list-hash-differs`), and is approved (`list-not-approved`).
7. Its folder holds no file it does not name (`unnamed-file`).
8. Every entry of each list a coded field carries has the carried member, as a string (`carried-member-missing`).

The faults are a closed set in the reader. They are shown on status (`/v1/info`, `forge adapter admission`) and never cross the wire. When a hub holds no release at all, the detail of a refusal at steps 1 and 2 of §5 says so, and why: the folder's own reason or each folder's fault.

**What is kept.** Reading every release at every Register costs about 2.2 ms per release (2.4 ms at 1 release, 21.5 ms at 10, 221 ms at 100, measured 2026-12-13), on the hub's event loop and in the module's SDK alike. A releases source (`ReleaseSource`) therefore keeps its last holding, keyed by one look at every file the holding rests on (each file's path, kind, size, modification and change times and inode, the schema folders included), and reads the folder again only when that look differs. The look reads no byte and costs about 0.1 ms per release (0.16 ms at 1, 0.95 ms at 10, 10.7 ms at 100); a whole Register through the hub's servicer, the module's presentation included, took 0.63, 2.3 and 21 ms. A folder it cannot look at is read whole every time. `hold` itself keeps nothing: the tests of this section read the folder every time.

**What the reader does not check.** Whether a release is an addition to the one before it, and whether each field it carries is a string field of its proto, are properties of making a release (§6). The reader, at run time in a hub or a module, makes no part of those checks, not even the lists' half: a half-check at run time would suggest more than it proves. It holds a release to the very frozen bytes those checks saw, by their approved hashes, so no byte they did not see can be held.

## 5. The agreement at Register

A module offers the releases of its major it holds, newest first, each as `ContractRelease{name, hash}`: at most `MAX_OFFERED` (1,024, `forge_core.agreement`), one constant both sides use. It bounds the size of one Register, not how many releases exist: a module that holds more offers the newest 1,024, and a hub reads no more than 1,024 (`agreement-incomplete` past it). At about 50 bytes a release, the offer stays under 64 KB. With them it presents its kind (in the form of a list id: lower case, digits and hyphens, at most one dot), its instance id (a name of `forge_core.trust.ids`, the whole string) and the recorded hashes of its FACTS spec and its module spec. The hub's one decision of admission (`forge_hub.admission.decide`, at every door that admits) reads these before it decodes the manifest:

1. All are present and in form, or `agreement-incomplete`.
2. Some offered release is held by the hub by name and hash, compared as exact strings, or `release-not-held`. The **agreed** release is the highest, in semver order, that both hold.
3. The manifest decodes under the agreed release, or `manifest-unreadable`.
4. The steps of FB-256, with three more in their places: after the FACTS spec is approved, its presented hash is among the approved hashes the hub's source gives for it (`facts-spec-hash-differs`); after the module spec is approved, likewise (`module-spec-hash-differs`), and the presented kind is a value the agreed release carries for `forge.v1.RegisterRequest.kind` (its frozen `participant-kinds`) and the module spec's (`kind-differs`, whose detail says which). Which kinds there are is data of the agreed release: no code names one, so a new kind of participant is a new entry of the list, a release that carries it, and a module spec that states it.

A refusal of `agreement-incomplete` keeps the instance id whenever the id itself was in form; the hub's record of refusals is kept by module and instance, bounded on the pair (`KEPT_MODULES`), and an admitted module's own health counts only its own instance's refusals.

The answer carries the agreed release on acceptance, the cause and its reaction on an admission refusal (the cause also in the `x-forge-refusal-cause` trailer), and on every answer the releases the hub holds. The module reads the reaction once, where it reads the answer: one of the list's reactions (`stop`, `register`) is obeyed; none told, the link's own table for the cause; any other value, the module stops and waits for an operator, failing closed, and its status shows the reaction as told and the one acted on. An agreement is made at each Register: the module's last one is gone when it registers again, and a new one is set only on acceptance.

## 6. Where a release is made: it only gains, and it carries what it says

Three properties are proved where a release is made, in one place, `forge_core.release_authoring`, which CI runs over every release (`forge-core/tests/releases/test_only_gains.py`), the governance gate runs over every release folder (`forge governance check`), and `forge governance approve` runs on a release before it writes the owner's approval (`problems_of`: its package, what it carries, and that it is an addition to the release of its major before it). They compile the frozen proto files with the locked `grpc_tools.protoc`, which only the development install carries; where it is not installed the gate reports the checks as not run, with the reason, never as passed, and the approval is refused with the reason.

- **Its package** (`package_problems`): every file compiled from the release's proto folder is of the release's package, as the compiler reads it. A file is the release's by where it lies, never by the package it declares, so a file of another package is compared like every other and is itself a problem.

- **An addition** (`not_an_addition`, over each two releases of one major next to each other in semver order, the proto and the lists together): every file, message, field, oneof, enum, enum value, service and method of the older release is present in the newer one with every attribute equal (number, name, type and type name, label, presence, oneof membership, JSON name, options, a method's input and output types and streaming, the file it is in and its package); every proto file and every list the older names is named; every value of each list is kept with its meaning (every member of the entry but its description, a cause's reaction included); every coded field it carries is carried by the same list and member. Only new elements may appear.
- **What it carries** (`carried_field_problems`, over each release): every carried `field` names a message and a field of the release's proto, and that field is a single string field; every list in `files.lists` is carried by at least one field.

The working tree's proto files and wire lists are the newest release's, byte for hash, so a change to either lands with a release in the same pull request (`test_working_tree.py`).

## 7. How a release is cut

`forge governance contract-release <name> [--carries <field>=<list>:<member> ...]` reads what the release folder holds, compares it with what the working tree makes, and writes the difference: a second run changes nothing. It copies every proto file of the package and every list a coded field carries, names their hashes in `release.json` and leaves it awaiting review. It works out the whole release first and reads it with the one reader in a folder of its own (a frozen list that awaits the owner read a second time as if approved, so that nothing it masks is found only later): a cut that would not be held writes nothing. After the owner approves a list it names, a run refreshes that list's frozen copy (the approval is in the list's integrity block, which its spec hash leaves out). An approved release is never changed: a change is the next release, and on an approved release a frozen list is refreshed only from a working copy that is approved and has the very spec hash the release names; otherwise its copy is left and the run says it waits. The owner approves with `forge governance approve forge-core/contract/releases/<name>/release.json --by <owner>`, which refuses while any frozen copy would keep it from being held, while the checks of §6 find a problem or cannot run, and, for every document, when `--by` holds no letter or digit (the readers would not count it). `forge governance validate-spec` validates a release document against the releases schema.
