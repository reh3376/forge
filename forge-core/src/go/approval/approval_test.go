package approval_test

import (
	"bytes"
	"encoding/json"
	"errors"
	"go/parser"
	"go/token"
	"maps"
	"os"
	"path/filepath"
	"slices"
	"strconv"
	"strings"
	"testing"

	"github.com/reh3376/forge/approval"
	"github.com/reh3376/forge/c14n"
	"github.com/reh3376/forge/trust"
)

type credential struct {
	ID        string `json:"id"`
	PublicKey string `json:"public_key"`
}

// vectors is testdata/vectors.json, written by `uv run python tests/approval_vectors.py`:
// signatures, chains, records and offered chains, each with the answer both verifiers give.
// Bytes are base64, which encoding/json decodes into a []byte.
type vectors struct {
	About       string `json:"about"`
	Authorities struct {
		Deployment  string       `json:"deployment"`
		Version     int          `json:"version"`
		RootKeys    []credential `json:"root_keys"`
		ReleaseKeys []credential `json:"release_keys"`
	} `json:"authorities"`
	Signatures []struct {
		Name      string            `json:"name"`
		Rule      string            `json:"rule"`
		Message   []byte            `json:"message"`
		Signature string            `json:"signature"`
		Role      string            `json:"role"`
		Counters  map[string]uint32 `json:"counters"`
		Expect    struct {
			Cause      *string `json:"cause"`
			Credential *string `json:"credential"`
			Counter    *uint32 `json:"counter"`
		} `json:"expect"`
	} `json:"signatures"`
	Chains []struct {
		Name      string   `json:"name"`
		Rule      string   `json:"rule"`
		Manifests [][]byte `json:"manifests"`
		Expect    struct {
			Cause     *string             `json:"cause"`
			Number    *int                `json:"number"`
			Digests   []string            `json:"digests"`
			Approved  map[string][]string `json:"approved"`
			Withdrawn []string            `json:"withdrawn"`
			Counters  map[string]uint32   `json:"counters"`
		} `json:"expect"`
	} `json:"chains"`
	Records []struct {
		Name    string `json:"name"`
		Rule    string `json:"rule"`
		Chain   string `json:"chain"`
		Record  []byte `json:"record"`
		Present struct {
			ContentHash string `json:"content_hash"`
			Schema      *struct {
				Version string `json:"version"`
				Hash    string `json:"hash"`
			} `json:"schema"`
			Binds         *string `json:"binds"`
			MainSeq       int64   `json:"main_seq"`
			RunLetThrough bool    `json:"run_let_through"`
		} `json:"present"`
		Expect struct {
			Cause  *string `json:"cause"`
			Counts bool    `json:"counts"`
		} `json:"expect"`
	} `json:"records"`
	Extends []struct {
		Name    string   `json:"name"`
		Kept    []string `json:"kept"`
		Offered []string `json:"offered"`
		Expect  struct {
			Cause *string `json:"cause"`
			Taken bool    `json:"taken"`
		} `json:"expect"`
	} `json:"extends"`
}

func loadVectors(tb testing.TB) (vectors, trust.Authorities) {
	tb.Helper()
	data, err := os.ReadFile(filepath.Join("testdata", "vectors.json"))
	if err != nil {
		tb.Fatalf("the vectors cannot be read: %v", err)
	}
	var v vectors
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&v); err != nil {
		tb.Fatalf("the vectors cannot be decoded: %v", err)
	}
	if len(v.Signatures) == 0 || len(v.Chains) == 0 || len(v.Records) == 0 || len(v.Extends) == 0 {
		tb.Fatal("a section of the vectors is empty")
	}
	lines := func(list []credential) map[string]string {
		out := map[string]string{}
		for _, c := range list {
			out[c.ID] = c.PublicKey
		}
		return out
	}
	a, err := trust.NewAuthorities(v.Authorities.Deployment, v.Authorities.Version,
		lines(v.Authorities.RootKeys), lines(v.Authorities.ReleaseKeys))
	if err != nil {
		tb.Fatalf("the vectors' authorities: %v", err)
	}
	return v, a
}

// causeOf is the cause a refusal names, or "" with ok false for an error that is no refusal.
func causeOf(err error) (string, bool) {
	var signature *trust.SignatureRefused
	var refused *approval.Refused
	switch {
	case errors.As(err, &signature):
		return signature.Cause, true
	case errors.As(err, &refused):
		return refused.Cause, true
	}
	return "", false
}

func TestSignatures(t *testing.T) {
	v, a := loadVectors(t)
	for _, row := range v.Signatures {
		t.Run(row.Name, func(t *testing.T) {
			counted, err := trust.Check(row.Signature, row.Message, a, row.Role, row.Counters)
			if row.Expect.Cause != nil {
				cause, ok := causeOf(err)
				if !ok || cause != *row.Expect.Cause {
					t.Fatalf("rule %s: got %+v, %v; want %s", row.Rule, counted, err, *row.Expect.Cause)
				}
				return
			}
			if row.Expect.Credential == nil || row.Expect.Counter == nil {
				t.Fatal("a row that counts names no credential or counter")
			}
			want := trust.Counted{Credential: *row.Expect.Credential, Counter: *row.Expect.Counter}
			if err != nil || counted != want {
				t.Fatalf("rule %s: got %+v, %v; want %+v", row.Rule, counted, err, want)
			}
		})
	}
}

// subjectOf reads a subject as the vectors key it: Python's json.dumps(subject, sort_keys=True).
func subjectOf(t *testing.T, key string) approval.Subject {
	t.Helper()
	var s struct {
		Kind      string  `json:"kind"`
		Framework *string `json:"framework"`
		ID        string  `json:"id"`
	}
	dec := json.NewDecoder(strings.NewReader(key))
	dec.DisallowUnknownFields()
	if err := dec.Decode(&s); err != nil {
		t.Fatalf("the subject %q: %v", key, err)
	}
	out := approval.Subject{Kind: s.Kind, ID: s.ID}
	if s.Framework != nil {
		out.Framework = *s.Framework
	}
	return out
}

// chains reads every chain of the vectors; the accepted ones by name, for the records.
func chains(t *testing.T, v vectors, a trust.Authorities) map[string]*approval.Chain {
	t.Helper()
	accepted := map[string]*approval.Chain{}
	for _, row := range v.Chains {
		if chain, err := approval.ReadChain(a, row.Manifests); err == nil {
			accepted[row.Name] = chain
		}
	}
	return accepted
}

func TestChains(t *testing.T) {
	v, a := loadVectors(t)
	for _, row := range v.Chains {
		t.Run(row.Name, func(t *testing.T) {
			chain, err := approval.ReadChain(a, row.Manifests)
			if row.Expect.Cause != nil {
				var refused *approval.ChainRefused
				if !errors.As(err, &refused) || refused.Cause != *row.Expect.Cause || row.Expect.Number == nil ||
					refused.Number != *row.Expect.Number {
					t.Fatalf("rule %s: got %v; want %s at manifest %v", row.Rule, err, *row.Expect.Cause, row.Expect.Number)
				}
				if chain != nil {
					t.Fatal("a refused chain was given back")
				}
				return
			}
			if err != nil {
				t.Fatalf("refused: %v", err)
			}
			if chain.Deployment() != a.Deployment {
				t.Errorf("deployment %q", chain.Deployment())
			}
			if !slices.Equal(chain.Digests(), row.Expect.Digests) {
				t.Errorf("digests %v; want %v", chain.Digests(), row.Expect.Digests)
			}
			want := map[approval.Subject][]string{}
			for key, hashes := range row.Expect.Approved {
				want[subjectOf(t, key)] = hashes
			}
			if got := chain.Approved(); !maps.EqualFunc(got, want, slices.Equal) {
				t.Errorf("approved %v; want %v", got, want)
			}
			var withdrawn []string
			for _, hashes := range chain.Withdrawn() {
				withdrawn = append(withdrawn, hashes...)
			}
			slices.Sort(withdrawn)
			if !slices.Equal(withdrawn, row.Expect.Withdrawn) {
				t.Errorf("withdrawn %v; want %v", withdrawn, row.Expect.Withdrawn)
			}
			if got := chain.Counters(); !maps.Equal(got, row.Expect.Counters) {
				t.Errorf("counters %v; want %v", got, row.Expect.Counters)
			}
		})
	}
}

func TestRecords(t *testing.T) {
	v, a := loadVectors(t)
	accepted := chains(t, v, a)
	for _, row := range v.Records {
		t.Run(row.Name, func(t *testing.T) {
			chain, ok := accepted[row.Chain]
			if !ok {
				t.Fatalf("the chain %q is not an accepted chain of the vectors", row.Chain)
			}
			present := approval.Present{
				ContentHash:   row.Present.ContentHash,
				MainSeq:       row.Present.MainSeq,
				RunLetThrough: row.Present.RunLetThrough,
			}
			if row.Present.Schema != nil {
				present.Schema = &approval.Schema{Version: row.Present.Schema.Version, Hash: row.Present.Schema.Hash}
			}
			if row.Present.Binds != nil {
				present.Binds = *row.Present.Binds
			}
			record, err := approval.Judge(row.Record, chain, present)
			if row.Expect.Cause != nil {
				cause, ok := causeOf(err)
				if !ok || cause != *row.Expect.Cause {
					t.Fatalf("rule %s: got %v; want %s", row.Rule, err, *row.Expect.Cause)
				}
				return
			}
			if !row.Expect.Counts {
				t.Fatal("a row names neither a cause nor that it counts")
			}
			if err != nil {
				t.Fatalf("rule %s: refused: %v", row.Rule, err)
			}
			doc, err := c14n.Read(row.Record)
			if err != nil || record.Hash != doc.Digest() {
				t.Fatalf("counted, but its hash %s is not the record's digest (%v)", record.Hash, err)
			}
		})
	}
}

func TestExtends(t *testing.T) {
	v, _ := loadVectors(t)
	for _, row := range v.Extends {
		t.Run(row.Name, func(t *testing.T) {
			err := approval.Extends(row.Kept, row.Offered)
			if row.Expect.Cause != nil {
				if cause, ok := causeOf(err); !ok || cause != *row.Expect.Cause {
					t.Fatalf("got %v; want %s", err, *row.Expect.Cause)
				}
				return
			}
			if !row.Expect.Taken || err != nil {
				t.Fatalf("got %v; want taken", err)
			}
		})
	}
}

// governedList is the entries of a governed list, read by the hash form then encoding/json.
func governedList(t *testing.T, id string) []string {
	t.Helper()
	data, err := os.ReadFile(filepath.Join("..", "..", "..", "contract", "lists", id+".list.json"))
	if err != nil {
		t.Fatalf("the list cannot be read: %v", err)
	}
	doc, err := c14n.Read(data)
	if err != nil {
		t.Fatalf("the hash form refuses the list: %v", err)
	}
	var list struct {
		List    string `json:"list"`
		Entries []struct {
			ID string `json:"id"`
		} `json:"entries"`
	}
	if err := json.Unmarshal(doc.Canonical(), &list); err != nil {
		t.Fatalf("the list cannot be decoded: %v", err)
	}
	if list.List != id {
		t.Fatalf("the file holds the list %q", list.List)
	}
	ids := make([]string, 0, len(list.Entries))
	for _, entry := range list.Entries {
		ids = append(ids, entry.ID)
	}
	return ids
}

func TestCausesAreTheGovernedList(t *testing.T) {
	if ids := governedList(t, "approval-refusals"); !slices.Equal(ids, approval.Causes) {
		t.Fatalf("the list holds %v; the package %v", ids, approval.Causes)
	}
	if len(approval.Causes) != 42 {
		t.Fatalf("%d causes; the definition names 42", len(approval.Causes))
	}
}

func TestMeaningsAreTheGovernedList(t *testing.T) {
	if ids := governedList(t, "approval-meanings"); !slices.Equal(ids, approval.Meanings) {
		t.Fatalf("the list holds %v; the package %v", ids, approval.Meanings)
	}
}

func TestEveryCauseHasAVector(t *testing.T) {
	v, _ := loadVectors(t)
	named := map[string]bool{}
	for _, row := range v.Signatures {
		if row.Expect.Cause != nil {
			named[*row.Expect.Cause] = true
		}
	}
	for _, row := range v.Chains {
		if row.Expect.Cause != nil {
			named[*row.Expect.Cause] = true
		}
	}
	for _, row := range v.Records {
		if row.Expect.Cause != nil {
			named[*row.Expect.Cause] = true
		}
	}
	for _, row := range v.Extends {
		if row.Expect.Cause != nil {
			named[*row.Expect.Cause] = true
		}
	}
	for _, cause := range approval.Causes {
		if !named[cause] {
			t.Errorf("no vector names %s", cause)
		}
	}
	for cause := range named {
		if !slices.Contains(approval.Causes, cause) {
			t.Errorf("a vector names %s, which is not a cause", cause)
		}
	}
}

// No rule reads a clock (§0, C-6, D-21 FR-1): neither verifier's source imports time.
func TestNoClock(t *testing.T) {
	files, err := filepath.Glob("*.go")
	if err != nil {
		t.Fatal(err)
	}
	files = append(slices.DeleteFunc(files, func(f string) bool { return strings.HasSuffix(f, "_test.go") }),
		filepath.Join("..", "trust", "fido.go"))
	if len(files) < 2 {
		t.Fatalf("only %v found", files)
	}
	for _, file := range files {
		parsed, err := parser.ParseFile(token.NewFileSet(), file, nil, parser.ImportsOnly)
		if err != nil {
			t.Fatalf("%s: %v", file, err)
		}
		for _, spec := range parsed.Imports {
			if path, _ := strconv.Unquote(spec.Path.Value); path == "time" {
				t.Errorf("%s imports time", file)
			}
		}
	}
}

// The constructor takes one key blob for one credential: §3.3 step 7 finds a signature's
// credential by its blob, and a map gives no order to choose between two.
func TestAuthoritiesRefuseOneKeyTwice(t *testing.T) {
	v, _ := loadVectors(t)
	line := v.Authorities.ReleaseKeys[0].PublicKey
	if _, err := trust.NewAuthorities("d", 1, nil, map[string]string{"a": line, "b": line}); err == nil {
		t.Error("one key enrolled under two release ids was taken")
	}
	if _, err := trust.NewAuthorities("d", 1, map[string]string{"a": line}, map[string]string{"b": line}); err == nil {
		t.Error("one key enrolled as root and as release was taken")
	}
	fields := strings.Fields(line)
	broken := fields[0] + " " + strings.TrimRight(fields[1], "=") + " x"
	if _, err := trust.NewAuthorities("d", 1, nil, map[string]string{"a": broken}); err == nil {
		t.Error("a key whose base64 lacks its padding was taken")
	}
}

// FuzzCheck checks what needs no oracle: Check never panics; every refusal is a
// *trust.SignatureRefused naming a cause of the list; a signature that counts names an
// enrolled credential of the role asked for.
func FuzzCheck(f *testing.F) {
	v, a := loadVectors(f)
	for _, row := range v.Signatures {
		last := int64(-1)
		for _, counter := range row.Counters {
			last = int64(counter)
		}
		f.Add(row.Signature, row.Message, row.Role == trust.KeyRoleRelease, last)
	}
	roles := map[string]string{}
	for _, c := range a.Credentials {
		roles[c.ID] = c.Role
	}
	f.Fuzz(func(t *testing.T, signature string, message []byte, release bool, last int64) {
		role := trust.KeyRoleRoot
		if release {
			role = trust.KeyRoleRelease
		}
		counters := map[string]uint32{}
		if last >= 0 {
			for id := range roles {
				counters[id] = uint32(last)
			}
		}
		counted, err := trust.Check(signature, message, a, role, counters)
		if err != nil {
			var refused *trust.SignatureRefused
			if !errors.As(err, &refused) || !slices.Contains(approval.Causes, refused.Cause) {
				t.Fatalf("not a refusal of the list: %#v", err)
			}
			return
		}
		if roles[counted.Credential] != role {
			t.Fatalf("counted as %q, which is not an enrolled %s key", counted.Credential, role)
		}
	})
}
