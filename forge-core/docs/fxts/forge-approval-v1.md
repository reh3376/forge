# A signed approval: the record, the manifest and the security-key signature (`forge-approval/1`)

**Status:** the definition of `docs/decisions/approval-signing.md` §14 (D-20 as amended and signed by the owner on 2026-12-09), part 1 of its build (FB-485). It is written so that a verifier can be built from it alone, in any language. Where this text and the vectors disagree, the vectors decide and the text is corrected.

**What it covers.** Three forms and one function:

- an **approval record** (`forge-approval/1`): what was approved, bound to its content, its schema, its binding and its run;
- a **release manifest** (`forge-manifest/1`): one approval act, signed once, naming the manifest before it;
- a **security-key signature**: an SSHSIG made by a FIDO2 credential through OpenSSH, checked strictly;
- the **verdict**: whether a record counts, or the one cause it does not.

**What it does not cover.** Where records and manifests are kept, which command writes them, and the anchor's own rules (D-23, `forge_core.trust.anchor`): those are part 2 and D-23. A verifier is given what it needs from the pinned anchor (§2) and the bytes of the chain and the record. No rule here reads a clock (C-6, D-21 FR-1).

**Conventions.** Every JSON document here is read by `sha256-c14n-v1` (`forge-core/docs/fxts/sha256-c14n-v1.md`), so it is refused before anything else if that form refuses it. "Digest" is that form's digest: SHA-256 of the canonical bytes, in lower-case hex. "Hex64" is a string of exactly 64 characters `0-9a-f`. A string's length in characters is its number of Unicode code points (scalar values), not of bytes or UTF-16 units. "Name" is a string matching `^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$`. Byte layouts use OpenSSH's notation: `string` is a big-endian `uint32` length followed by that many bytes; `byte` is one byte; `uint32` is four bytes, big-endian.

## 1. Refusals

Every refusal is exactly one cause of the governed list `approval-refusals` (`forge-core/contract/lists/approval-refusals.list.json`). The procedures below are run in the order written; the first step that fails names the cause, and nothing after it runs. Implementations may report more detail (a field, an offset); only the cause is held equal across languages.

## 2. What a verifier is given from the anchor

From the deployment's pinned anchor (D-23 T-7; in Forge, `forge_core.trust.anchor.Anchor`):

- `deployment`, a name;
- `version`, an integer of at least 1;
- `root_keys` and `release_keys`: each a credential with an `id` (a name) and a `public_key`, the OpenSSH public key line `<type> <base64> [comment]` of a FIDO2 credential.

A credential's **key blob** is the decoding of the second field of its `public_key`, which is standard base64 in its one spelling. Its **role** is `root` or `release` by the list it is in. One key blob is enrolled once: under one id, in one role. An enrolled Ed25519 key is the canonical encoding of a point of large order, as an authenticator makes it; that is checked where a key is enrolled (D-23, FB-488), not here, and a verifier must not be given authorities that break it: Go's and Python's libraries both accept the identity point and a non-canonical encoding of it, against which any signature can be made. Approval acts are signed by `release` keys (D-20 SG-1); `root` keys sign only authorities files, which part 1 does not check.

## 3. The security-key signature

### 3.1 The encodings

A signature is kept as a string: the standard base64 (RFC 4648 §4, with padding, no white space) of an **SSHSIG blob** (OpenSSH `PROTOCOL.sshsig`, version 1):

```
byte[6]  "SSHSIG"
uint32   version            (1)
string   publickey          (a key blob, below)
string   namespace
string   reserved
string   hash_algorithm
string   signature          (a signature blob, below)
```

A **key blob** is one of (OpenSSH `PROTOCOL.u2f`):

```
string   "sk-ssh-ed25519@openssh.com"
string   key                (32 bytes)
string   application
```

```
string   "sk-ecdsa-sha2-nistp256@openssh.com"
string   "nistp256"
string   point              (65 bytes: 0x04 || X || Y)
string   application
```

A **signature blob** is, for the key type above it:

```
string   "sk-ssh-ed25519@openssh.com"
string   signature          (64 bytes)
byte     flags
uint32   counter
```

```
string   "sk-ecdsa-sha2-nistp256@openssh.com"
string   ecdsa_signature    (mpint r || mpint s, and nothing else)
byte     flags
uint32   counter
```

An `mpint` is RFC 4251's: a `string` holding a two's-complement big-endian integer with no unneeded leading byte. Here `r` and `s` are each at least 1 and below the order `n` of P-256, so each is written with a leading `0x00` exactly when its first byte would otherwise be `0x80` or more.

### 3.2 What is signed

Given the message `m` (for a manifest, its signed bytes, §5.2), the **signed data** is:

```
byte[6]  "SSHSIG"
string   "forge-approval"
string   ""
string   "sha512"
string   SHA-512(m)          (64 bytes)
```

The authenticator signs the 69 bytes

```
SHA-256(application) || flags || counter (uint32) || SHA-256(signed data)
```

with Ed25519 directly, or with ECDSA over P-256 and SHA-256.

### 3.3 The check

A signature `s` over a message `m`, by a key of role `R`, given the authorities of §2 and the last counter `L` this credential gave earlier in the chain (or none), counts when every step passes:

1. `s` is the standard base64 of some bytes and is exactly what encoding those bytes gives (a non-zero padding bit, a missing pad or a character outside the alphabet fails). → `signature-malformed`
2. The bytes begin with `SSHSIG` and then a `uint32`. → `signature-malformed`
3. The version is 1. → `sshsig-version`
4. Five `string`s follow, and nothing after them. → `signature-malformed`
5. The publickey begins with a `string`, its type (→ `signature-malformed`), and the type is `sk-ssh-ed25519@openssh.com` or `sk-ecdsa-sha2-nistp256@openssh.com`. Another type that begins with `sk-` → `key-type-not-allowed`; any other type → `not-a-security-key`.
6. The rest of the publickey is the layout of §3.1 for its type, with nothing after it: a 32-byte key; or `nistp256` and a 65-byte point that begins with `0x04`; then the application. → `signature-malformed`
7. The publickey, byte for byte, is the key blob of a credential of §2. → `key-not-enrolled`
8. That credential's role is `R`. → `key-wrong-role`
9. The application is `ssh:forge-` followed by the deployment's name. → `wrong-application`
10. The namespace is `forge-approval`. → `wrong-namespace`
11. The reserved string is empty. → `reserved-not-empty`
12. The hash algorithm is `sha512`. → `hash-not-sha512`
13. The signature blob is the layout of §3.1 for the key's type, with nothing after it: its type `string` equals the key's type; a 64-byte signature, or an `ecdsa_signature` holding two strict `mpint`s, each at least 1 and below `n`, and nothing else; then a flags byte and a `uint32` counter. → `signature-malformed`
14. The flags byte has bit 0 (user present, `0x01`) set. → `no-user-presence`
15. It has bit 2 (user verified, `0x04`) set. → `no-user-verification`
16. It has bit 3 (backup eligible, `0x08`) and bit 4 (backup state, `0x10`) clear. → `backed-up-credential`
17. It has no other bit set, so the byte is exactly `0x05`. → `flag-not-allowed`
18. For ECDSA, `s` is at most `n / 2` (rounded down). → `high-s`
19. The signature verifies over the 69 bytes of §3.2 with the enrolled key. For Ed25519: S, read little-endian, is below the group order `L`, and the encoding of `[S]B - [k]A` is `R` byte for byte, where `k` is SHA-512 of `R || A || the 69 bytes`, read little-endian, modulo `L`. This is RFC 8032 §5.1.7's check without the factor 8, as Go's `crypto/ed25519`, OpenSSL and OpenSSH make it; a verifier that multiplies by 8 counts signatures they refuse, and the vectors hold two. For ECDSA: P-256 with SHA-256 over the 69 bytes, the point on the curve. → `signature-invalid`
20. If `L` is given and either the counter or `L` is not zero, the counter is greater than `L` (WebAuthn §7.2's rule). → `counter-not-risen`

A signature that counts gives its credential's `id` and its counter.

**Why the flags byte is held exactly.** OpenSSH's own `ssh-keygen -Y verify` accepts a signature with no touch, with the backup flags set, and an ECDSA signature with a high `s` (run on OpenSSH 10.2p1, 2026-12-09). Steps 14 to 18 are Forge's rules (D-20 SG-9), and a verifier must make them itself. A credential on a security key, used with its PIN, sets exactly user present and user verified.

## 4. The approval record (`forge-approval/1`)

A record is a JSON object with exactly these members; every one is present, and `null` only where it says so.

| Member | Value |
|---|---|
| `form` | `"forge-approval/1"` |
| `authority` | a name: the deployment whose keys approve it |
| `subject` | an object with exactly `kind`, `framework`, `id`: `kind` is `spec`, `list`, `schema` or `gap`; `framework` is a name for `spec` and `schema`, and `null` for `list` and `gap`; `id` is a string of 1 to 256 characters |
| `binds` | a name (the owner of the folder the subject lives in), or `null` where the subject has none |
| `content` | an object with exactly `hash`, a hex64, and `method`, `"sha256-c14n-v1"` |
| `schema` | an object with exactly `version`, a string of 1 to 64 characters, and `hash`, a hex64; or `null` |
| `run` | an object with exactly `runner` (a name), `version` (a string of 1 to 64 characters), `outcome` (`PASS`, `INCOMPLETE` or `FAIL`), `verdicts` (a hex64: the digest of the run's verdicts with their kinds) and `not_run` (a list of objects with exactly `check` and `gap`, each a string of 1 to 256 characters); or `null` where the subject has no framework run |
| `seq` | an integer of at least 1 |
| `scope` | `"repository"`, or `"hub:"` followed by a name |
| `signer` | an object with exactly `id` (a name), `name` (a string of 1 to 256 characters, the signer's printed name) and `role` (a name) |
| `meaning` | an entry of the governed list `approval-meanings` |

A record holds no time and no expiry. Its **hash** is its digest. A record carries no signature: it counts through the manifest that lists its hash (D-20 §14 AC-3).

## 5. The release manifest (`forge-manifest/1`)

### 5.1 The form

A manifest is a JSON object with exactly these members:

| Member | Value |
|---|---|
| `form` | `"forge-manifest/1"` |
| `deployment` | a name |
| `authorities_version` | an integer of at least 1 |
| `number` | an integer of at least 1 |
| `previous` | `null` when `number` is 1; otherwise a hex64 |
| `approved` | a list of objects with exactly `subject` (as in §4) and `records` (a list of 1 or more hex64) |
| `withdrawn` | a list of the same objects |
| `signatures` | a list of 0 to 16 strings; what each string holds is checked at §5.3 step 13, not here |

### 5.2 Its signed bytes and its digest

A manifest's **signed bytes** are its canonical bytes under `sha256-c14n-v1` with its top-level member `signatures` left out: what each signature covers. Its **digest** is the digest of the whole manifest, its signatures included: what the next manifest names as `previous`, and what a party keeps (§5.4). So the chain binds every signature, and with them each credential's counters: a signature taken off an accepted manifest changes its digest (D-20 §14, choice 4 as amended by the owner on 2026-12-10).

### 5.3 A chain

A chain is the manifests of one deployment in order, from number 1. Reading it keeps, for each subject, the record hashes approved and those withdrawn, the digest of each manifest, and each credential's last counter. Manifest `k` of the chain is accepted when every step passes:

1. Its bytes are read by `sha256-c14n-v1`. → `manifest-unreadable`
2. It is the form of §5.1. → `manifest-malformed`
3. Its `deployment` is the anchor's. → `other-deployment`
4. Its `authorities_version` is the anchor's `version`. → `other-authorities-version`
5. Its `number` is `k`. → `number-not-next`
6. Its `previous` is `null` for `k` = 1, and otherwise the digest of manifest `k - 1`. → `previous-not-last`
7. `approved` and `withdrawn` are not both empty. → `empty-act`
8. No subject appears twice in `approved`, and none twice in `withdrawn`. → `subject-twice`
9. Taking every record hash of `approved` and then of `withdrawn`, in the order written: none appears twice in this manifest. → `record-twice`
10. No record hash of `approved` was approved before in the chain, for any subject. → `record-already-listed`
11. Each record hash of `withdrawn` was approved before in the chain for that subject, and not withdrawn since. → `withdrawal-not-approved`
12. `signatures` is not empty. → `unsigned`
13. Each signature, in the order written, is checked by §3.3 over the manifest's signed bytes, by a `release` key, with that credential's last counter in the chain: the first that does not count names its cause, and nothing after it is checked. A signature that counts by a credential that already counted in this manifest is refused at once. → the cause §3.3 names, or `key-twice`

When manifest `k` is accepted, its approvals and withdrawals are added to the chain, its digest is kept, and each signing credential's counter becomes its last. When one is refused, the chain is refused with that cause and the number of that manifest, and nothing in it counts: a verifier never judges a record against part of a chain.

### 5.4 One chain against another (D-20 law 3)

A party that has accepted a chain keeps its digests. A chain offered later is taken only if it extends the one kept:

1. It holds at least as many manifests as the kept one. → `below-accepted`
2. At every place the kept one holds, its digest is the kept digest. → `fork`

Two different manifests in one place are both refused by this rule: the one kept does not extend the other, and the other is not taken.

## 6. The verdict on a record

A record `r` counts, against an accepted chain and what is true of its subject now, when every step passes. What is true now is given by the reader of the repository or the hub (part 2): the subject's content hash, its schema version and hash (or `null`), its binding (or `null`), the highest `seq` of a record for it on `main` (0 if none), and whether the gate lets the record's run through today (D-19 AE-11, AE-12).

1. `r` is read by `sha256-c14n-v1`. → `record-unreadable`
2. It is the form of §4. → `record-malformed`
3. Its `authority` is the chain's deployment. → `other-authority`
4. The chain approved its hash for its subject. → `not-listed`
5. The chain has not withdrawn it. → `withdrawn`
6. Its `content.hash` is the subject's content hash now. → `content-changed`
7. Its `schema` is the subject's schema now (both `null`, or the same version and hash). → `schema-changed`
8. Its `binds` is the subject's binding now. → `binding-changed`
9. Its `seq` is at least the highest on `main`. → `seq-below-main`
10. Its `run` is `null`, or its outcome is not `FAIL` and the gate lets it through. → `run-not-let-through`

## 7. What is pinned, and what may change

- **Never changes under these names:** the layouts of §3.1, the signed data of §3.2, the namespace `forge-approval`, the members and meanings of §4 and §5, the signed bytes and digest of §5.2, the order of every procedure, and the meaning of each cause. A cause is never added to these procedures; a stricter rule is a new form (`forge-approval/2`, `forge-manifest/2`).
- **May change by an amendment the owner signs:** the key types admitted (step 5), and the cap of 16 signatures.
- **Comes later, beside these:** the scheme `webauthn` for deployment approvals (D-20 SG-12), and authorities files and key rotation (D-20 SG-2, SG-3), which need a new form of the anchor (FB-486).

## 8. How it differs from OpenSSH's verifier

`ssh-keygen -Y verify` checks the SSHSIG layout, the namespace and the signature, and accepts the rest. A signature that counts here also verifies there; the converse does not hold. In particular OpenSSH accepts: a flags byte without user presence or with backup flags; an ECDSA `s` above `n / 2`; a `sha256` inner hash; a non-empty reserved string; any application; and it never compares a counter.

## 9. The vectors

`forge-core/src/go/approval/testdata/vectors.json` holds signatures, chains, records and offered chains, each with the answer it must give: a cause, or what counts. Python writes it with a test signer that makes signatures as an authenticator does, deterministically (Ed25519, and ECDSA by RFC 6979); Python and Go read it and must give the same answers; and every signature that counts is also checked with OpenSSH's `ssh-keygen -Y verify` where it is installed. A reader in another repository pins this definition, that folder and the two governed lists at a merged commit of Forge.
