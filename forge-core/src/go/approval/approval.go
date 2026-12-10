// Package approval reads and judges a signed approval: the record, the manifest, the chain and
// the verdict (D-20 §14; forge-core/docs/fxts/forge-approval-v1.md §4 to §6), as
// forge_core.approvals in Python.
//
// A record (forge-approval/1) says what was approved, bound to its content, schema, binding
// and run. A manifest (forge-manifest/1) is one approval act: the record hashes it approves
// and withdraws, the digest of the manifest before it, and the signatures of the act. A chain
// is the manifests of one deployment from number 1; ReadChain accepts it whole or refuses it
// at its first bad manifest. Judge says whether a record counts against an accepted chain and
// what is true of its subject now, or names the one cause it does not.
//
// Every document is read by sha256-c14n-v1 first (package c14n); every refusal is one cause
// of the governed list approval-refusals, and both languages are held to the vectors under
// testdata/. Nothing here reads a clock or a file: the caller gives the bytes and the present.
package approval

import (
	"bytes"
	"encoding/json"
	"fmt"
	"maps"
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"

	"github.com/reh3376/forge/c14n"
	"github.com/reh3376/forge/trust"
)

// The forms this package reads, and the most signatures one manifest carries (§5.1).
const (
	RecordForm    = "forge-approval/1"
	ManifestForm  = "forge-manifest/1"
	ContentMethod = "sha256-c14n-v1"
	MaxSignatures = 16
)

// Meanings are the meanings a record may carry: the governed list approval-meanings, in its
// order (D-20 SG-10 as §14 AC-5 has it).
var Meanings = []string{"released", "authored", "reviewed", "approved"}

// Causes are the entries of the governed list approval-refusals, in the order the definition
// names them: the signature (§3.3), the manifest (§5.3), the offered chain (§5.4), the record
// (§6).
var Causes = []string{
	"signature-malformed",
	"sshsig-version",
	"key-type-not-allowed",
	"not-a-security-key",
	"key-not-enrolled",
	"key-wrong-role",
	"wrong-application",
	"wrong-namespace",
	"reserved-not-empty",
	"hash-not-sha512",
	"no-user-presence",
	"no-user-verification",
	"backed-up-credential",
	"flag-not-allowed",
	"high-s",
	"signature-invalid",
	"counter-not-risen",
	"manifest-unreadable",
	"manifest-malformed",
	"other-deployment",
	"other-authorities-version",
	"number-not-next",
	"previous-not-last",
	"empty-act",
	"subject-twice",
	"record-twice",
	"record-already-listed",
	"withdrawal-not-approved",
	"unsigned",
	"key-twice",
	"below-accepted",
	"fork",
	"record-unreadable",
	"record-malformed",
	"other-authority",
	"not-listed",
	"withdrawn",
	"content-changed",
	"schema-changed",
	"binding-changed",
	"seq-below-main",
	"run-not-let-through",
}

var (
	kinds    = []string{"spec", "list", "schema", "gap"}
	outcomes = []string{"PASS", "INCOMPLETE", "FAIL"}
)

// Refused is what does not count: one cause of approval-refusals, and a detail for a person.
// Only the cause is held equal across languages (§1).
type Refused struct {
	Cause  string
	Detail string
}

func (r *Refused) Error() string {
	if r.Detail == "" {
		return r.Cause
	}
	return r.Cause + ": " + r.Detail
}

func refuse(cause, format string, args ...any) *Refused {
	return &Refused{Cause: cause, Detail: fmt.Sprintf(format, args...)}
}

// ChainRefused is a chain refused at one manifest: its cause, and that manifest's number
// (§5.3). Nothing in a refused chain counts.
type ChainRefused struct {
	Cause  string
	Number int
	Detail string
}

func (r *ChainRefused) Error() string {
	text := fmt.Sprintf("%s at manifest %d", r.Cause, r.Number)
	if r.Detail != "" {
		text += ": " + r.Detail
	}
	return text
}

// malformed is a value that does not follow its form; the reader turns it into the form's
// cause.
type malformed struct{ what string }

func (m *malformed) Error() string { return m.what }

func bad(format string, args ...any) error { return &malformed{fmt.Sprintf(format, args...)} }

// valueOf decodes a document the hash form accepted into a value tree, from its canonical
// bytes: objects as map[string]any, arrays as []any, numbers as json.Number with their
// canonical text. The form has refused a key written twice, so the tree holds every member.
// Canonical bytes are JSON by the form's definition (ASCII, at most 32 deep, every number an
// integer or a plain decimal); bytes encoding/json does not read would be a fault in package
// c14n, not a document's, so that panics rather than naming a cause the document did not earn.
func valueOf(doc *c14n.Document) map[string]any {
	dec := json.NewDecoder(bytes.NewReader(doc.Canonical()))
	dec.UseNumber()
	var value map[string]any
	if err := dec.Decode(&value); err != nil {
		panic("approval: package c14n gave canonical bytes that are not JSON: " + err.Error())
	}
	return value
}

// exactly is an object with exactly these members, each present (null included).
func exactly(value any, keys ...string) (map[string]any, error) {
	found, ok := value.(map[string]any)
	if !ok || len(found) != len(keys) {
		return nil, bad("an object with exactly %s", strings.Join(keys, ", "))
	}
	for _, key := range keys {
		if _, ok := found[key]; !ok {
			return nil, bad("an object with exactly %s", strings.Join(keys, ", "))
		}
	}
	return found, nil
}

// isName reports whether s matches ^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$.
func isName(s string) bool {
	if len(s) < 1 || len(s) > 63 {
		return false
	}
	for i := 0; i < len(s); i++ {
		switch c := s[i]; {
		case c >= 'a' && c <= 'z', c >= '0' && c <= '9':
		case c == '-' && i > 0 && i < len(s)-1:
		default:
			return false
		}
	}
	return true
}

func isHex64(s string) bool {
	if len(s) != 64 {
		return false
	}
	for i := 0; i < len(s); i++ {
		if c := s[i]; !(c >= '0' && c <= '9' || c >= 'a' && c <= 'f') {
			return false
		}
	}
	return true
}

func name(value any) (string, error) {
	if s, ok := value.(string); ok && isName(s) {
		return s, nil
	}
	return "", bad("a name")
}

func hex64(value any) (string, error) {
	if s, ok := value.(string); ok && isHex64(s) {
		return s, nil
	}
	return "", bad("64 lower-case hex digits")
}

// text is a string of 1 to most characters (code points, as the definition counts them).
func text(value any, most int) (string, error) {
	if s, ok := value.(string); ok {
		if n := utf8.RuneCountInString(s); n >= 1 && n <= most {
			return s, nil
		}
	}
	return "", bad("a string of 1 to %d characters", most)
}

// integer is a JSON integer of at least least: a number written without a fraction. A
// decimal such as 1.0 and a boolean are not integers.
func integer(value any, least int64) (int64, error) {
	if n, ok := value.(json.Number); ok {
		if v, err := strconv.ParseInt(string(n), 10, 64); err == nil && v >= least {
			return v, nil
		}
	}
	return 0, bad("an integer of at least %d", least)
}

// oneOf is a string that is one of allowed.
func oneOf(value any, allowed []string) bool {
	s, ok := value.(string)
	return ok && slices.Contains(allowed, s)
}

func hexes(value any) ([]string, error) {
	items, ok := value.([]any)
	if !ok || len(items) == 0 {
		return nil, bad("a list of 1 or more hashes")
	}
	out := make([]string, 0, len(items))
	for _, item := range items {
		h, err := hex64(item)
		if err != nil {
			return nil, err
		}
		out = append(out, h)
	}
	return out, nil
}

// Subject is what an approval is of: a spec, a governed list, a schema version or an
// accepted gap. Framework is a name for a spec and a schema, and empty for a list and a gap,
// whose framework is null: a name is never empty, so the two cannot be confused.
type Subject struct {
	Kind      string
	Framework string
	ID        string
}

func subject(value any) (Subject, error) {
	found, err := exactly(value, "kind", "framework", "id")
	if err != nil {
		return Subject{}, err
	}
	if !oneOf(found["kind"], kinds) {
		return Subject{}, bad("a subject's kind")
	}
	s := Subject{Kind: found["kind"].(string)}
	if s.Kind == "spec" || s.Kind == "schema" {
		if s.Framework, err = name(found["framework"]); err != nil {
			return Subject{}, err
		}
	} else if found["framework"] != nil {
		return Subject{}, bad("a list or a gap names no framework")
	}
	if s.ID, err = text(found["id"], 256); err != nil {
		return Subject{}, err
	}
	return s, nil
}

// Schema is a schema version and its hash.
type Schema struct {
	Version string
	Hash    string
}

// NotRun is a check a run did not run, and the accepted gap that let it through.
type NotRun struct {
	Check string
	Gap   string
}

// Run is the framework run a record carries.
type Run struct {
	Runner   string
	Version  string
	Outcome  string
	Verdicts string
	NotRun   []NotRun
}

// Signer is who a record names as its signer.
type Signer struct {
	ID   string
	Name string
	Role string
}

// Record is a record as §4 has it, with its hash (its digest under the hash form). Binds is
// empty where the record's binds is null; Schema and Run are nil where they are null.
type Record struct {
	Hash        string
	Authority   string
	Subject     Subject
	Binds       string
	ContentHash string
	Schema      *Schema
	Run         *Run
	Seq         int64
	Scope       string
	Signer      Signer
	Meaning     string
}

func record(value any, digest string) (*Record, error) {
	found, err := exactly(value, "form", "authority", "subject", "binds", "content", "schema", "run", "seq", "scope", "signer", "meaning")
	if err != nil {
		return nil, err
	}
	if found["form"] != RecordForm {
		return nil, bad("the form")
	}
	r := &Record{Hash: digest}
	if r.Authority, err = name(found["authority"]); err != nil {
		return nil, err
	}
	if r.Subject, err = subject(found["subject"]); err != nil {
		return nil, err
	}
	if found["binds"] != nil {
		if r.Binds, err = name(found["binds"]); err != nil {
			return nil, err
		}
	}
	content, err := exactly(found["content"], "hash", "method")
	if err != nil {
		return nil, err
	}
	if content["method"] != ContentMethod {
		return nil, bad("the content's method")
	}
	if r.ContentHash, err = hex64(content["hash"]); err != nil {
		return nil, err
	}
	if found["schema"] != nil {
		given, err := exactly(found["schema"], "version", "hash")
		if err != nil {
			return nil, err
		}
		r.Schema = &Schema{}
		if r.Schema.Version, err = text(given["version"], 64); err != nil {
			return nil, err
		}
		if r.Schema.Hash, err = hex64(given["hash"]); err != nil {
			return nil, err
		}
	}
	if found["run"] != nil {
		if r.Run, err = run(found["run"]); err != nil {
			return nil, err
		}
	}
	if r.Seq, err = integer(found["seq"], 1); err != nil {
		return nil, err
	}
	scope, _ := found["scope"].(string)
	if scope != "repository" && !(strings.HasPrefix(scope, "hub:") && isName(scope[len("hub:"):])) {
		return nil, bad("the scope")
	}
	r.Scope = scope
	signer, err := exactly(found["signer"], "id", "name", "role")
	if err != nil {
		return nil, err
	}
	if r.Signer.ID, err = name(signer["id"]); err != nil {
		return nil, err
	}
	if r.Signer.Name, err = text(signer["name"], 256); err != nil {
		return nil, err
	}
	if r.Signer.Role, err = name(signer["role"]); err != nil {
		return nil, err
	}
	if !oneOf(found["meaning"], Meanings) {
		return nil, bad("the meaning")
	}
	r.Meaning = found["meaning"].(string)
	return r, nil
}

func run(value any) (*Run, error) {
	given, err := exactly(value, "runner", "version", "outcome", "verdicts", "not_run")
	if err != nil {
		return nil, err
	}
	out := &Run{}
	if out.Runner, err = name(given["runner"]); err != nil {
		return nil, err
	}
	if out.Version, err = text(given["version"], 64); err != nil {
		return nil, err
	}
	if !oneOf(given["outcome"], outcomes) {
		return nil, bad("a run's outcome")
	}
	out.Outcome = given["outcome"].(string)
	if out.Verdicts, err = hex64(given["verdicts"]); err != nil {
		return nil, err
	}
	items, ok := given["not_run"].([]any)
	if !ok {
		return nil, bad("a run's checks not run")
	}
	out.NotRun = make([]NotRun, 0, len(items))
	for _, item := range items {
		pair, err := exactly(item, "check", "gap")
		if err != nil {
			return nil, err
		}
		var n NotRun
		if n.Check, err = text(pair["check"], 256); err != nil {
			return nil, err
		}
		if n.Gap, err = text(pair["gap"], 256); err != nil {
			return nil, err
		}
		out.NotRun = append(out.NotRun, n)
	}
	return out, nil
}

// ReadRecord reads a record (§6 steps 1 and 2), or refuses it with record-unreadable or
// record-malformed, as a *Refused.
func ReadRecord(data []byte) (*Record, error) {
	r, refused := readRecord(data)
	if refused != nil {
		return nil, refused
	}
	return r, nil
}

func readRecord(data []byte) (*Record, *Refused) {
	doc, err := c14n.Read(data)
	if err != nil {
		return nil, refuse("record-unreadable", "%v", err)
	}
	r, err := record(valueOf(doc), doc.Digest())
	if err != nil {
		return nil, refuse("record-malformed", "%v", err)
	}
	return r, nil
}

// Entry is one subject of a manifest's approved or withdrawn, and its record hashes.
type Entry struct {
	Subject Subject
	Records []string
}

// Manifest is a manifest as §5.1 has it, with its signed bytes and its digest (§5.2).
// Previous is empty for manifest 1, whose previous is null.
type Manifest struct {
	Deployment         string
	AuthoritiesVersion int64
	Number             int64
	Previous           string
	Approved           []Entry
	Withdrawn          []Entry
	Signatures         []string
	Signed             []byte
	Digest             string
}

func entries(value any) ([]Entry, error) {
	items, ok := value.([]any)
	if !ok {
		return nil, bad("a list of subjects and their records")
	}
	out := make([]Entry, 0, len(items))
	for _, item := range items {
		found, err := exactly(item, "subject", "records")
		if err != nil {
			return nil, err
		}
		var e Entry
		if e.Subject, err = subject(found["subject"]); err != nil {
			return nil, err
		}
		if e.Records, err = hexes(found["records"]); err != nil {
			return nil, err
		}
		out = append(out, e)
	}
	return out, nil
}

func manifest(value any) (*Manifest, error) {
	found, err := exactly(value, "form", "deployment", "authorities_version", "number", "previous", "approved", "withdrawn", "signatures")
	if err != nil {
		return nil, err
	}
	if found["form"] != ManifestForm {
		return nil, bad("the form")
	}
	m := &Manifest{}
	if m.Number, err = integer(found["number"], 1); err != nil {
		return nil, err
	}
	if m.Number == 1 {
		if found["previous"] != nil {
			return nil, bad("manifest 1 names no previous")
		}
	} else if m.Previous, err = hex64(found["previous"]); err != nil {
		return nil, err
	}
	signatures, ok := found["signatures"].([]any)
	if !ok || len(signatures) > MaxSignatures {
		return nil, bad("a list of at most %d signatures", MaxSignatures)
	}
	for _, item := range signatures {
		s, ok := item.(string)
		if !ok {
			return nil, bad("each signature a string")
		}
		m.Signatures = append(m.Signatures, s)
	}
	if m.Deployment, err = name(found["deployment"]); err != nil {
		return nil, err
	}
	if m.AuthoritiesVersion, err = integer(found["authorities_version"], 1); err != nil {
		return nil, err
	}
	if m.Approved, err = entries(found["approved"]); err != nil {
		return nil, err
	}
	if m.Withdrawn, err = entries(found["withdrawn"]); err != nil {
		return nil, err
	}
	return m, nil
}

// ReadManifest reads a manifest (§5.3 steps 1 and 2) with its signed bytes and digest, or
// refuses it with manifest-unreadable or manifest-malformed, as a *Refused.
func ReadManifest(data []byte) (*Manifest, error) {
	m, refused := readManifest(data)
	if refused != nil {
		return nil, refused
	}
	return m, nil
}

func readManifest(data []byte) (*Manifest, *Refused) {
	doc, err := c14n.Read(data)
	if err != nil {
		return nil, refuse("manifest-unreadable", "%v", err)
	}
	m, err := manifest(valueOf(doc))
	if err != nil {
		return nil, refuse("manifest-malformed", "%v", err)
	}
	m.Signed = doc.Without("signatures")
	// The digest covers the whole manifest, its signatures with it, so the chain binds every
	// credential's counter (approval-signing.md §14, choice 4 as amended 2026-12-10).
	m.Digest = doc.Digest()
	return m, nil
}

// Chain is an accepted chain (§5.3): each manifest's digest, the record hashes approved and
// withdrawn for each subject, and each credential's last counter. Only ReadChain makes one.
type Chain struct {
	deployment string
	digests    []string
	approved   map[Subject]map[string]bool
	withdrawn  map[Subject]map[string]bool
	counters   map[string]uint32
}

// Deployment is the deployment whose chain this is.
func (c *Chain) Deployment() string { return c.deployment }

// Digests are the manifests' digests, in their order: what a party keeps (§5.4).
func (c *Chain) Digests() []string { return slices.Clone(c.digests) }

// Approved is, for each subject, the record hashes the chain approved, sorted.
func (c *Chain) Approved() map[Subject][]string { return sortedSets(c.approved) }

// Withdrawn is, for each subject, the record hashes the chain withdrew, sorted.
func (c *Chain) Withdrawn() map[Subject][]string { return sortedSets(c.withdrawn) }

// Counters is each signing credential's last counter.
func (c *Chain) Counters() map[string]uint32 { return maps.Clone(c.counters) }

func sortedSets(sets map[Subject]map[string]bool) map[Subject][]string {
	out := make(map[Subject][]string, len(sets))
	for s, hashes := range sets {
		out[s] = slices.Sorted(maps.Keys(hashes))
	}
	return out
}

// ReadChain reads the chain of these manifests in order from number 1, given the authorities
// of the pinned anchor, or refuses it at the first manifest that is refused, as a
// *ChainRefused with that manifest's number (§5.3).
func ReadChain(a trust.Authorities, manifests [][]byte) (*Chain, error) {
	c := &Chain{
		deployment: a.Deployment,
		digests:    []string{},
		approved:   map[Subject]map[string]bool{},
		withdrawn:  map[Subject]map[string]bool{},
		counters:   map[string]uint32{},
	}
	for i, data := range manifests {
		number := i + 1
		m, refused := readManifest(data)
		if refused == nil {
			refused = c.accept(m, number, a)
		}
		if refused != nil {
			return nil, &ChainRefused{Cause: refused.Cause, Number: number, Detail: refused.Detail}
		}
		c.digests = append(c.digests, m.Digest)
	}
	return c, nil
}

// accept takes manifest number into the chain (§5.3 steps 3 to 13), changing the chain only
// when every step passes.
func (c *Chain) accept(m *Manifest, number int, a trust.Authorities) *Refused {
	if m.Deployment != a.Deployment { // 3
		return refuse("other-deployment", "%s", m.Deployment)
	}
	if m.AuthoritiesVersion != int64(a.Version) { // 4
		return refuse("other-authorities-version", "%d", m.AuthoritiesVersion)
	}
	if m.Number != int64(number) { // 5
		return refuse("number-not-next", "%d, not %d", m.Number, number)
	}
	last := "" // manifest 1's previous is null, which Previous holds as empty
	if len(c.digests) > 0 {
		last = c.digests[len(c.digests)-1]
	}
	if m.Previous != last { // 6
		return refuse("previous-not-last", "")
	}
	if len(m.Approved) == 0 && len(m.Withdrawn) == 0 { // 7
		return refuse("empty-act", "")
	}
	for _, list := range [][]Entry{m.Approved, m.Withdrawn} { // 8
		subjects := map[Subject]bool{}
		for _, e := range list {
			if subjects[e.Subject] {
				return refuse("subject-twice", "%v", e.Subject)
			}
			subjects[e.Subject] = true
		}
	}
	seen := map[string]bool{} // 9
	for _, e := range slices.Concat(m.Approved, m.Withdrawn) {
		for _, h := range e.Records {
			if seen[h] {
				return refuse("record-twice", "%s", h)
			}
			seen[h] = true
		}
	}
	ever := map[string]bool{} // 10
	for _, hashes := range c.approved {
		for h := range hashes {
			ever[h] = true
		}
	}
	for _, e := range m.Approved {
		for _, h := range e.Records {
			if ever[h] {
				return refuse("record-already-listed", "%s", h)
			}
		}
	}
	for _, e := range m.Withdrawn { // 11
		for _, h := range e.Records {
			if !c.approved[e.Subject][h] || c.withdrawn[e.Subject][h] {
				return refuse("withdrawal-not-approved", "%s", h)
			}
		}
	}
	if len(m.Signatures) == 0 { // 12
		return refuse("unsigned", "")
	}
	signed := map[string]uint32{} // 13
	for _, signature := range m.Signatures {
		counted, err := trust.Check(signature, m.Signed, a, trust.KeyRoleRelease, c.counters)
		if err != nil {
			// Check refuses only with a *trust.SignatureRefused (FuzzCheck holds it to that).
			refused := err.(*trust.SignatureRefused)
			return &Refused{Cause: refused.Cause, Detail: refused.Detail}
		}
		if _, twice := signed[counted.Credential]; twice {
			return refuse("key-twice", "%s", counted.Credential)
		}
		signed[counted.Credential] = counted.Counter
	}
	add := func(sets map[Subject]map[string]bool, list []Entry) {
		for _, e := range list {
			if sets[e.Subject] == nil {
				sets[e.Subject] = map[string]bool{}
			}
			for _, h := range e.Records {
				sets[e.Subject][h] = true
			}
		}
	}
	add(c.approved, m.Approved)
	add(c.withdrawn, m.Withdrawn)
	maps.Copy(c.counters, signed)
	return nil
}

// Extends says whether an offered chain, by its digests, extends the one kept (§5.4), or
// refuses it with below-accepted or fork, as a *Refused.
func Extends(kept, offered []string) error {
	if len(offered) < len(kept) { // 1
		return refuse("below-accepted", "%d manifests, %d kept", len(offered), len(kept))
	}
	for place, mine := range kept { // 2
		if offered[place] != mine {
			return refuse("fork", "manifest %d", place+1)
		}
	}
	return nil
}

// Present is what is true of a record's subject now (§6), as the reader of the repository or
// the hub finds it: the content hash, the schema (nil for none), the binding (empty for
// none), the highest seq of a record for it on main (0 if none), and whether the gate lets
// the record's run through today.
type Present struct {
	ContentHash   string
	Schema        *Schema
	Binds         string
	MainSeq       int64
	RunLetThrough bool
}

func sameSchema(a, b *Schema) bool {
	if a == nil || b == nil {
		return a == nil && b == nil
	}
	return *a == *b
}

// Judge says whether the record in data counts against an accepted chain and the present,
// giving the record, or refuses it with the first of §6's ten steps that fails, as a
// *Refused.
func Judge(data []byte, chain *Chain, present Present) (*Record, error) {
	r, refused := readRecord(data) // 1, 2
	if refused != nil {
		return nil, refused
	}
	if r.Authority != chain.deployment { // 3
		return nil, refuse("other-authority", "%s", r.Authority)
	}
	if !chain.approved[r.Subject][r.Hash] { // 4
		return nil, refuse("not-listed", "%s", r.Hash)
	}
	if chain.withdrawn[r.Subject][r.Hash] { // 5
		return nil, refuse("withdrawn", "%s", r.Hash)
	}
	if r.ContentHash != present.ContentHash { // 6
		return nil, refuse("content-changed", "")
	}
	if !sameSchema(r.Schema, present.Schema) { // 7
		return nil, refuse("schema-changed", "")
	}
	if r.Binds != present.Binds { // 8
		return nil, refuse("binding-changed", "")
	}
	if r.Seq < present.MainSeq { // 9
		return nil, refuse("seq-below-main", "%d below %d", r.Seq, present.MainSeq)
	}
	if r.Run != nil && (r.Run.Outcome == "FAIL" || !present.RunLetThrough) { // 10
		return nil, refuse("run-not-let-through", "%s", r.Run.Outcome)
	}
	return r, nil
}
