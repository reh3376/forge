package c14n

import (
	"bytes"
	"crypto/sha256"
	"encoding/base64"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"slices"
	"strconv"
	"strings"
	"testing"
	"unicode/utf8"
)

// The vectors are written by Forge's Python reader (`uv run python
// forge-core/tests/c14n/test_vectors.py`): each input with the answer this reader must give.

type row struct {
	Rule       string  `json:"rule"`
	Name       string  `json:"name"`
	File       string  `json:"file"`
	Input      string  `json:"input"`
	InputParts []any   `json:"input_parts"`
	Canonical  *string `json:"canonical"`
	Digest     string  `json:"digest"`
	SpecHash   string  `json:"spec_hash"`
	Cause      string  `json:"cause"`
}

func (r row) bytes(t *testing.T) []byte {
	t.Helper()
	if r.InputParts == nil {
		data, err := base64.StdEncoding.DecodeString(r.Input)
		if err != nil {
			t.Fatalf("%s: input: %v", r.Name, err)
		}
		return data
	}
	head, _ := base64.StdEncoding.DecodeString(r.InputParts[0].(string))
	tail, _ := base64.StdEncoding.DecodeString(r.InputParts[3].(string))
	run := bytes.Repeat([]byte{byte(r.InputParts[1].(float64))}, int(r.InputParts[2].(float64)))
	return slices.Concat(head, run, tail)
}

type limitsHeld struct {
	Bytes             int    `json:"bytes"`
	Depth             int    `json:"depth"`
	IntegerDigits     int    `json:"integer_digits"`
	SignificantDigits int    `json:"significant_digits"`
	SmallestDecimal   string `json:"smallest_decimal"`
	DecimalsBelow     string `json:"decimals_below"`
}

func load(t *testing.T, name string, into any) {
	t.Helper()
	data, err := os.ReadFile(filepath.Join("testdata", name))
	if err != nil {
		t.Fatalf("%s cannot be read: %v", name, err)
	}
	if err := json.Unmarshal(data, into); err != nil {
		t.Fatalf("%s cannot be decoded: %v", name, err)
	}
}

func boundary(t *testing.T) []row {
	var file struct {
		Limits  limitsHeld `json:"limits"`
		Vectors []row      `json:"vectors"`
	}
	load(t, "vectors.json", &file)
	return file.Vectors
}

func generated(t *testing.T) []row {
	var file struct {
		Seed      int   `json:"seed"`
		Documents []row `json:"documents"`
	}
	load(t, "generated.json", &file)
	return file.Documents
}

// answer is what this reader gives, in a row's terms.
func answer(data []byte) row {
	doc, err := Read(data)
	return toRow(doc, err)
}

func toRow(doc *Document, err error) row {
	if err != nil {
		var refused *Refused
		if errors.As(err, &refused) {
			return row{Cause: refused.Cause}
		}
		return row{Cause: "error: " + err.Error()}
	}
	canonical := string(doc.Canonical())
	return row{Canonical: &canonical, Digest: doc.Digest(), SpecHash: doc.SpecHash()}
}

// differs says how the answer differs from the row, or "" when it does not.
func differs(want, got row) string {
	if want.Cause != "" || got.Cause != "" {
		if want.Cause != got.Cause {
			return fmt.Sprintf("cause %q; want %q", got.Cause, want.Cause)
		}
		return ""
	}
	if want.Canonical != nil && *want.Canonical != *got.Canonical {
		return fmt.Sprintf("canonical %q; want %q", *got.Canonical, *want.Canonical)
	}
	if want.Digest != got.Digest || want.SpecHash != got.SpecHash {
		return fmt.Sprintf("digest %s spec hash %s; want %s and %s", got.Digest, got.SpecHash, want.Digest, want.SpecHash)
	}
	return ""
}

func TestLimitsAreTheVectors(t *testing.T) {
	for _, name := range []string{"vectors.json", "chars.json", "generated.json"} {
		var file struct {
			Limits limitsHeld `json:"limits"`
		}
		load(t, name, &file)
		want := limitsHeld{MaxBytes, MaxDepth, MaxIntegerDigits, MaxSignificantDigits, "0.0001", "10000000000000000"}
		if file.Limits != want {
			t.Errorf("%s holds the limits %+v; this reader has %+v", name, file.Limits, want)
		}
	}
}

func TestBoundaryVectors(t *testing.T) {
	rows := boundary(t)
	if len(rows) < 150 {
		t.Fatalf("only %d boundary vectors", len(rows))
	}
	for _, r := range rows {
		data := r.bytes(t)
		if r.File != "" {
			held, err := os.ReadFile(filepath.Join("testdata", r.File))
			if err != nil || !bytes.Equal(held, data) {
				t.Errorf("%s: %s is not the row's input (%v)", r.Name, r.File, err)
			}
		}
		if problem := differs(r, answer(data)); problem != "" {
			t.Errorf("%s (%s): %s", r.Name, r.Rule, problem)
		}
	}
}

func TestGeneratedDocuments(t *testing.T) {
	rows := generated(t)
	accepted, refused := 0, 0
	for i, r := range rows {
		if problem := differs(r, answer(r.bytes(t))); problem != "" {
			t.Errorf("document %d: %s", i, problem)
		}
		if r.Cause == "" {
			accepted++
		} else {
			refused++
		}
	}
	if accepted != 500 || refused != 500 {
		t.Fatalf("%d accepted and %d refused; want 500 and 500", accepted, refused)
	}
}

// The blocks are made here from the rule chars.json states, as another repository makes them.
func block(index, size int) (raw, escaped []byte) {
	var r, e strings.Builder
	r.WriteString(`{"s":"`)
	e.WriteString(`{"s":"`)
	for code := index * size; code < (index+1)*size; code++ {
		if code >= 0xD800 && code <= 0xDFFF {
			continue
		}
		switch {
		case code < 0x20:
			fmt.Fprintf(&r, `\u%04X`, code)
		case code == '"':
			r.WriteString(`\"`)
		case code == '\\':
			r.WriteString(`\\`)
		default:
			r.WriteRune(rune(code))
		}
		if code <= 0xFFFF {
			fmt.Fprintf(&e, `\u%04X`, code)
		} else {
			fmt.Fprintf(&e, `\u%04X\u%04X`, 0xD800+(code-0x10000)>>10, 0xDC00+(code-0x10000)&0x3FF)
		}
	}
	r.WriteString(`"}`)
	e.WriteString(`"}`)
	return []byte(r.String()), []byte(e.String())
}

func sum(data []byte) string {
	digest := sha256.Sum256(data)
	return hex.EncodeToString(digest[:])
}

func TestEveryCharacterInBothSpellings(t *testing.T) {
	var file struct {
		BlockSize int     `json:"block_size"`
		Blocks    [][]any `json:"blocks"`
	}
	load(t, "chars.json", &file)
	if file.BlockSize != 4096 || len(file.Blocks) != 272 {
		t.Fatalf("block size %d, %d blocks; want 4096 and 272", file.BlockSize, len(file.Blocks))
	}
	for _, b := range file.Blocks {
		index := int(b[0].(float64))
		raw, escaped := block(index, file.BlockSize)
		if sum(raw) != b[1] || sum(escaped) != b[2] {
			t.Errorf("block %d: the inputs made here differ from the generator's", index)
			continue
		}
		for spelling, data := range map[string][]byte{"raw": raw, "escaped": escaped} {
			doc, err := Read(data)
			if err != nil {
				t.Errorf("block %d (U+%04X), %s: %v", index, index*file.BlockSize, spelling, err)
			} else if doc.Digest() != b[3] {
				t.Errorf("block %d (U+%04X), %s: canonical bytes differ", index, index*file.BlockSize, spelling)
			}
		}
	}
}

func TestCanonicalBytesReadAgainGiveThemselves(t *testing.T) {
	rows := append(boundary(t), generated(t)...)
	checked := 0
	for _, r := range rows {
		doc, err := Read(r.bytes(t))
		if err != nil || len(doc.Canonical()) > MaxBytes {
			continue
		}
		again, err := Read(doc.Canonical())
		if err != nil || !bytes.Equal(again.Canonical(), doc.Canonical()) {
			t.Errorf("%s: canonical bytes read again give %v", r.Name, err)
		}
		checked++
	}
	if checked < 500 {
		t.Fatalf("only %d documents checked", checked)
	}
}

// Leaving out a member is the operation the spec hash makes: for every accepted document,
// leaving out "integrity" gives the bytes whose digest is the spec hash; a member that is not
// there leaves the canonical bytes as they are.
func TestWithoutIsWhatTheSpecHashTakes(t *testing.T) {
	rows := append(boundary(t), generated(t)...)
	checked := 0
	for _, r := range rows {
		doc, err := Read(r.bytes(t))
		if err != nil {
			continue
		}
		if sum(doc.Without("integrity")) != doc.SpecHash() {
			t.Errorf("%s: without integrity is not the spec hash's bytes", r.Name)
		}
		if !bytes.Equal(doc.Without("not a member"), doc.Canonical()) {
			t.Errorf("%s: leaving out an absent member changed the bytes", r.Name)
		}
		checked++
	}
	doc, err := Read([]byte(`{"b":1,"signatures":["x"],"a":2}`))
	if err != nil || string(doc.Without("signatures")) != `{"a":2,"b":1}` {
		t.Fatalf("without signatures: %v", err)
	}
	if checked < 500 {
		t.Fatalf("only %d documents checked", checked)
	}
}

func TestCausesAreTheGovernedList(t *testing.T) {
	data, err := os.ReadFile(filepath.Join("..", "..", "..", "contract", "lists", "c14n-refusals.list.json"))
	if err != nil {
		t.Fatalf("the list cannot be read: %v", err)
	}
	var list struct {
		List    string `json:"list"`
		Entries []struct {
			ID string `json:"id"`
		} `json:"entries"`
	}
	if err := json.Unmarshal(data, &list); err != nil {
		t.Fatalf("the list cannot be decoded: %v", err)
	}
	var ids []string
	for _, entry := range list.Entries {
		ids = append(ids, entry.ID)
	}
	if list.List != "c14n-refusals" || !slices.Equal(ids, Causes) {
		t.Fatalf("the list %q holds %v; the package %v", list.List, ids, Causes)
	}
}

func TestThePackageKnowsNoMethodName(t *testing.T) {
	files, err := filepath.Glob("*.go")
	if err != nil || len(files) == 0 {
		t.Fatalf("no source files: %v", err)
	}
	for _, file := range files {
		if strings.HasSuffix(file, "_test.go") {
			continue
		}
		source, err := os.ReadFile(file)
		if err != nil {
			t.Fatal(err)
		}
		if bytes.Contains(source, []byte("hash_method")) {
			t.Errorf("%s reads a hash method: it takes bytes and gives bytes and a digest", file)
		}
	}
}

// A reader broken in one way must change at least one boundary vector's answer. Where a break
// is in how bytes are written, it is modelled as a change to the canonical bytes; where it is
// a limit, the reader is run with that limit moved. The breaks in how a text is read (a key
// twice, a byte-order mark, NaN, a lone surrogate) are held by the Python break tests, which
// run the real reader with one part replaced; this package has no seam for that.
var unicodeEscape = regexp.MustCompile(`\\u([0-9a-f]{4})`)

var writerBreaks = map[string]func(string) string{
	"U+007F left as it is": func(s string) string { return strings.ReplaceAll(s, `\u007f`, "\x7f") },
	"hex in upper case": func(s string) string {
		return unicodeEscape.ReplaceAllStringFunc(s, func(m string) string { return `\u` + strings.ToUpper(m[2:]) })
	},
	"the solidus escaped":       func(s string) string { return strings.ReplaceAll(s, "/", `\/`) },
	"white space after a comma": func(s string) string { return strings.ReplaceAll(s, ",", ", ") },
	"a whole decimal written without its point": func(s string) string {
		return regexp.MustCompile(`([0-9])\.0([,}\]])`).ReplaceAllString(s, "$1$2")
	},
	"non-ASCII written as UTF-8 (MDEMG's form)": func(s string) string {
		return unicodeEscape.ReplaceAllStringFunc(s, func(m string) string {
			code, _ := strconv.ParseUint(m[2:], 16, 32)
			if code < 0x80 || (code >= 0xD800 && code <= 0xDFFF) {
				return m
			}
			return string(rune(code))
		})
	},
}

var limitBreaks = map[string]limits{
	"the nesting limit one too low":            {MaxBytes, MaxDepth - 1, MaxIntegerDigits, MaxSignificantDigits},
	"the size limit one too low":               {MaxBytes - 1, MaxDepth, MaxIntegerDigits, MaxSignificantDigits},
	"the integer limit one too high":           {MaxBytes, MaxDepth, MaxIntegerDigits + 1, MaxSignificantDigits},
	"the significant-digit limit one too high": {MaxBytes, MaxDepth, MaxIntegerDigits, MaxSignificantDigits + 1},
}

func TestABrokenReaderIsCaughtByTheVectors(t *testing.T) {
	rows := boundary(t)
	for name, change := range writerBreaks {
		caught := false
		for _, r := range rows {
			got := answer(r.bytes(t))
			if got.Canonical != nil {
				broken := change(*got.Canonical)
				got.Canonical, got.Digest = &broken, sum([]byte(broken))
			}
			caught = caught || differs(r, got) != ""
		}
		if !caught {
			t.Errorf("no vector caught: %s", name)
		}
	}
	for name, lim := range limitBreaks {
		caught := false
		for _, r := range rows {
			caught = caught || differs(r, toRow(read(r.bytes(t), lim))) != ""
		}
		if !caught {
			t.Errorf("no vector caught: %s", name)
		}
	}
}

// FuzzRead holds what needs no other reader's answer: no input makes it panic; a refusal is a
// cause of the list; accepted bytes are canonical (ASCII, no character below U+0020 or space
// outside what the form writes), their digest is theirs, and read again they give themselves.
func FuzzRead(f *testing.F) {
	var file struct {
		Vectors []row `json:"vectors"`
	}
	data, err := os.ReadFile(filepath.Join("testdata", "vectors.json"))
	if err == nil && json.Unmarshal(data, &file) == nil {
		for _, r := range file.Vectors {
			if r.InputParts == nil {
				input, _ := base64.StdEncoding.DecodeString(r.Input)
				f.Add(input)
			}
		}
	}
	f.Fuzz(func(t *testing.T, input []byte) {
		doc, err := Read(input)
		if err != nil {
			var refused *Refused
			if !errors.As(err, &refused) || !slices.Contains(Causes[:15], refused.Cause) {
				t.Fatalf("refused with %v, not a reading cause of the list", err)
			}
			return
		}
		canonical := doc.Canonical()
		for _, c := range canonical {
			if c < 0x20 || c > 0x7E {
				t.Fatalf("canonical bytes hold %#x", c)
			}
		}
		if !utf8.Valid(canonical) || doc.Digest() != sum(canonical) {
			t.Fatalf("the digest is not the canonical bytes'")
		}
		if len(canonical) <= MaxBytes {
			again, err := Read(canonical)
			if err != nil || !bytes.Equal(again.Canonical(), canonical) {
				t.Fatalf("canonical bytes read again: %v", err)
			}
		}
	})
}
