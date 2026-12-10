// Package c14n reads and writes sha256-c14n-v1, the form every hash in Forge is taken over
// (forge-core/docs/fxts/sha256-c14n-v1.md).
//
// Read takes bytes and gives either a Document, whose canonical bytes, digest and spec hash
// are those Forge's Python reader gives, or a *Refused naming one cause of the governed list
// c14n-refusals: the one the definition's §3.4 names, which a reader that reads the text once
// from left to right names in any language. Both readers are held to the same vectors
// (testdata/), which decide where the definition's text and a program disagree.
//
// Like Forge's Python reader, it uses no JSON library, no floating point and no recursion: a
// number keeps the text it was written in, a decimal's canonical form is a rule on that text,
// and containers are read and written with a stack of their own. It knows nothing of what a
// document holds: whether a recorded hash is the right one is a verifier's question.
package c14n

import (
	"bytes"
	"crypto/sha256"
	"encoding/hex"
	"slices"
	"strconv"
	"strings"
	"unicode/utf8"
)

// The limits of the definition's §2.
const (
	MaxBytes             = 262144
	MaxDepth             = 32
	MaxIntegerDigits     = 15
	MaxSignificantDigits = 15
)

// Causes are the entries of the governed list c14n-refusals, in its order: the fifteen a
// reader gives, then the four a verifier gives, which this package never gives.
var Causes = []string{
	"document-too-large",
	"byte-order-mark",
	"not-utf8",
	"not-json",
	"top-level-not-object",
	"too-deep",
	"lone-surrogate",
	"key-not-ascii",
	"duplicate-key",
	"non-number",
	"number-has-exponent",
	"negative-zero",
	"integer-too-long",
	"decimal-too-long",
	"number-out-of-range",
	"integrity-not-object",
	"hash-method-missing",
	"hash-method-unknown",
	"spec-hash-malformed",
}

// Refused is a document the form does not read: one cause, and the byte offset of its place
// (§3.4); 0 for a cause found before parsing, the first byte that is not UTF-8 for not-utf8.
type Refused struct {
	Cause  string
	Offset int
}

func (r *Refused) Error() string {
	return r.Cause + " at byte " + strconv.Itoa(r.Offset)
}

// Document is a document as the form read it.
type Document struct {
	tree      *node
	canonical []byte
	digest    string
	specHash  string
}

// Canonical gives the canonical bytes (§4): no white space, keys in byte order, ASCII only.
func (d *Document) Canonical() []byte { return slices.Clone(d.canonical) }

// Digest gives the SHA-256 of the canonical bytes, in lower-case hex (§5).
func (d *Document) Digest() string { return d.digest }

// SpecHash gives the digest of the document with its top-level member "integrity" left out,
// whatever its value (§6).
func (d *Document) SpecHash() string { return d.specHash }

// Without gives the canonical bytes of the document with its top-level member name left
// out, whatever its value: what SpecHash takes for "integrity" (§6), and a signed manifest
// for its "signatures" (forge-approval-v1.md §5.2).
func (d *Document) Without(name string) []byte { return write(without(d.tree, name)) }

func without(tree *node, name string) *node {
	kept := &node{kind: object}
	for _, m := range tree.members {
		if m.key != name {
			kept.members = append(kept.members, m)
		}
	}
	return kept
}

// Read reads a document, or refuses it with the one cause §3.4 names.
func Read(data []byte) (*Document, error) {
	return read(data, defaults)
}

// limits are §2's, as one value, so a test can hold a reader with one limit moved to the
// vectors and see it caught.
type limits struct {
	bytes, depth, integerDigits, significantDigits int
}

var defaults = limits{MaxBytes, MaxDepth, MaxIntegerDigits, MaxSignificantDigits}

func read(data []byte, lim limits) (*Document, error) {
	if len(data) > lim.bytes {
		return nil, &Refused{"document-too-large", 0}
	}
	if bytes.HasPrefix(data, []byte("\xef\xbb\xbf")) {
		return nil, &Refused{"byte-order-mark", 0}
	}
	for at := 0; at < len(data); {
		r, size := utf8.DecodeRune(data[at:])
		if r == utf8.RuneError && size <= 1 {
			return nil, &Refused{"not-utf8", at}
		}
		at += size
	}
	p := &parser{text: data, lim: lim}
	tree, err := p.document()
	if err != nil {
		return nil, err
	}
	canonical := write(tree)
	digest := sha256.Sum256(canonical)
	spec := sha256.Sum256(write(without(tree, "integrity")))
	return &Document{tree, canonical, hex.EncodeToString(digest[:]), hex.EncodeToString(spec[:])}, nil
}

type kind uint8

const (
	object kind = iota
	array
	text
	integer
	decimal
	literal
)

// node is one value as read. A string, a number and a literal keep their canonical text.
type node struct {
	kind    kind
	text    string
	members []member
	items   []*node
}

type member struct {
	key   string
	value *node
}

type parser struct {
	text []byte
	at   int
	lim  limits
}

func (p *parser) refuse(cause string, at int) error { return &Refused{cause, at} }

func (p *parser) skipWhite() {
	for p.at < len(p.text) {
		switch p.text[p.at] {
		case ' ', '\t', '\n', '\r':
			p.at++
		default:
			return
		}
	}
}

func (p *parser) document() (*node, error) {
	p.skipWhite()
	if p.at >= len(p.text) {
		return nil, p.refuse("not-json", p.at)
	}
	if p.text[p.at] != '{' {
		return nil, p.refuse("top-level-not-object", p.at)
	}
	tree, err := p.value()
	if err != nil {
		return nil, err
	}
	p.skipWhite()
	if p.at != len(p.text) {
		return nil, p.refuse("not-json", p.at)
	}
	return tree, nil
}

// frame is a container being read: its node, the keys it holds, the key whose value is due.
type frame struct {
	n    *node
	keys map[string]struct{}
	key  string
}

// value reads the value that starts here, containers included, with a stack of frames.
func (p *parser) value() (*node, error) {
	var frames []*frame
	for {
		p.skipWhite()
		if p.at >= len(p.text) {
			return nil, p.refuse("not-json", p.at)
		}
		var done *node
		if c := p.text[p.at]; c == '{' || c == '[' {
			if len(frames) >= p.lim.depth {
				return nil, p.refuse("too-deep", p.at)
			}
			p.at++
			f := &frame{n: &node{kind: array}}
			closing := byte(']')
			if c == '{' {
				f.n.kind, f.keys, closing = object, map[string]struct{}{}, '}'
			}
			frames = append(frames, f)
			p.skipWhite()
			if p.at < len(p.text) && p.text[p.at] == closing {
				p.at++
				frames = frames[:len(frames)-1]
				done = f.n
			} else {
				if f.n.kind == object {
					if err := p.key(f); err != nil {
						return nil, err
					}
				}
				continue
			}
		} else {
			var err error
			if done, err = p.scalar(); err != nil {
				return nil, err
			}
		}
		for {
			if len(frames) == 0 {
				return done, nil
			}
			f := frames[len(frames)-1]
			if f.n.kind == array {
				f.n.items = append(f.n.items, done)
			} else {
				f.n.members = append(f.n.members, member{f.key, done})
			}
			p.skipWhite()
			if p.at >= len(p.text) {
				return nil, p.refuse("not-json", p.at)
			}
			closing := byte(']')
			if f.n.kind == object {
				closing = '}'
			}
			c := p.text[p.at]
			if c == ',' {
				p.at++
				if f.n.kind == object {
					if err := p.key(f); err != nil {
						return nil, err
					}
				}
				break
			}
			if c != closing {
				return nil, p.refuse("not-json", p.at)
			}
			p.at++
			frames = frames[:len(frames)-1]
			done = f.n
		}
	}
}

func (p *parser) key(f *frame) error {
	p.skipWhite()
	if p.at >= len(p.text) || p.text[p.at] != '"' {
		return p.refuse("not-json", p.at)
	}
	place := p.at
	name, err := p.string()
	if err != nil {
		return err
	}
	for i := 0; i < len(name); i++ {
		if name[i] >= 0x80 {
			return p.refuse("key-not-ascii", place)
		}
	}
	if _, seen := f.keys[name]; seen {
		return p.refuse("duplicate-key", place)
	}
	f.keys[name] = struct{}{}
	f.key = name
	p.skipWhite()
	if p.at >= len(p.text) || p.text[p.at] != ':' {
		return p.refuse("not-json", p.at)
	}
	p.at++
	return nil
}

var short = map[byte]byte{'"': '"', '\\': '\\', '/': '/', 'b': '\b', 'f': '\f', 'n': '\n', 'r': '\r', 't': '\t'}

// string reads the string whose opening quote is here, unescaped.
func (p *parser) string() (string, error) {
	var out strings.Builder
	p.at++
	for {
		start := p.at
		for p.at < len(p.text) {
			c := p.text[p.at]
			if c == '"' || c == '\\' || c < 0x20 {
				break
			}
			p.at++
		}
		out.Write(p.text[start:p.at])
		if p.at >= len(p.text) {
			return "", p.refuse("not-json", p.at)
		}
		switch p.text[p.at] {
		case '"':
			p.at++
			return out.String(), nil
		case '\\':
		default: // a raw character below U+0020
			return "", p.refuse("not-json", p.at)
		}
		place := p.at
		if p.at+1 >= len(p.text) {
			return "", p.refuse("not-json", p.at)
		}
		letter := p.text[p.at+1]
		if c, ok := short[letter]; ok {
			out.WriteByte(c)
			p.at += 2
			continue
		}
		code, ok := -1, false
		if letter == 'u' {
			code, ok = p.hex4(p.at + 2)
		}
		if !ok {
			return "", p.refuse("not-json", p.at)
		}
		p.at += 6
		if code >= 0xDC00 && code <= 0xDFFF {
			return "", p.refuse("lone-surrogate", place)
		}
		if code >= 0xD800 && code <= 0xDBFF {
			low, found := -1, false
			if bytes.HasPrefix(p.text[p.at:], []byte(`\u`)) {
				low, found = p.hex4(p.at + 2)
			}
			if !found || low < 0xDC00 || low > 0xDFFF {
				return "", p.refuse("lone-surrogate", place)
			}
			code = 0x10000 + (code-0xD800)<<10 + (low - 0xDC00)
			p.at += 6
		}
		out.WriteRune(rune(code))
	}
}

func (p *parser) hex4(start int) (int, bool) {
	if start+4 > len(p.text) {
		return 0, false
	}
	code := 0
	for _, c := range p.text[start : start+4] {
		switch {
		case c >= '0' && c <= '9':
			code = code<<4 | int(c-'0')
		case c >= 'a' && c <= 'f':
			code = code<<4 | int(c-'a'+10)
		case c >= 'A' && c <= 'F':
			code = code<<4 | int(c-'A'+10)
		default:
			return 0, false
		}
	}
	return code, true
}

func (p *parser) scalar() (*node, error) {
	rest := p.text[p.at:]
	if rest[0] == '"' {
		s, err := p.string()
		if err != nil {
			return nil, err
		}
		return &node{kind: text, text: s}, nil
	}
	for _, word := range []string{"true", "false", "null"} {
		if bytes.HasPrefix(rest, []byte(word)) {
			p.at += len(word)
			return &node{kind: literal, text: word}, nil
		}
	}
	for _, word := range []string{"NaN", "Infinity", "-Infinity"} {
		if bytes.HasPrefix(rest, []byte(word)) {
			return nil, p.refuse("non-number", p.at)
		}
	}
	if c := rest[0]; c == '-' || (c >= '0' && c <= '9') {
		return p.number()
	}
	return nil, p.refuse("not-json", p.at)
}

func (p *parser) digits(at int) int {
	for at < len(p.text) && p.text[at] >= '0' && p.text[at] <= '9' {
		at++
	}
	return at
}

// number reads the number that starts here, checked in §3.4's order for one number.
func (p *parser) number() (*node, error) {
	start := p.at
	negative := p.text[start] == '-'
	at := start
	if negative {
		at++
	}
	switch {
	case at < len(p.text) && p.text[at] == '0':
		at++
	case at < len(p.text) && p.text[at] >= '1' && p.text[at] <= '9':
		at = p.digits(at + 1)
	default:
		return nil, p.refuse("not-json", at)
	}
	whole := string(p.text[start+boolInt(negative) : at])
	fraction, hasFraction := "", false
	if at < len(p.text) && p.text[at] == '.' {
		end := p.digits(at + 1)
		if end == at+1 {
			return nil, p.refuse("not-json", end)
		}
		fraction, hasFraction = string(p.text[at+1:end]), true
		at = end
	}
	exponent := false
	if at < len(p.text) && (p.text[at] == 'e' || p.text[at] == 'E') {
		at++
		if at < len(p.text) && (p.text[at] == '+' || p.text[at] == '-') {
			at++
		}
		end := p.digits(at)
		if end == at {
			return nil, p.refuse("not-json", end)
		}
		at, exponent = end, true
	}
	p.at = at
	if exponent {
		return nil, p.refuse("number-has-exponent", start)
	}
	all := whole + fraction
	if negative && strings.Trim(all, "0") == "" {
		return nil, p.refuse("negative-zero", start)
	}
	if !hasFraction {
		if len(whole) > p.lim.integerDigits {
			return nil, p.refuse("integer-too-long", start)
		}
		return &node{kind: integer, text: string(p.text[start:at])}, nil
	}
	significant := strings.Trim(all, "0")
	if len(significant) > p.lim.significantDigits {
		return nil, p.refuse("decimal-too-long", start)
	}
	tooLarge := len(whole) > 16                                     // 10^16 or more
	tooSmall := whole == "0" && strings.HasPrefix(fraction, "0000") // below 0.0001
	if significant != "" && (tooLarge || tooSmall) {
		return nil, p.refuse("number-out-of-range", start)
	}
	trimmed := strings.TrimRight(fraction, "0")
	if trimmed == "" {
		trimmed = "0"
	}
	sign := ""
	if negative {
		sign = "-"
	}
	return &node{kind: decimal, text: sign + whole + "." + trimmed}, nil
}

func boolInt(b bool) int {
	if b {
		return 1
	}
	return 0
}

// write gives a tree's canonical bytes (§4), with a stack of its own.
func write(tree *node) []byte {
	var out bytes.Buffer
	type piece struct {
		raw string
		n   *node
	}
	pending := []piece{{n: tree}}
	for len(pending) > 0 {
		item := pending[len(pending)-1]
		pending = pending[:len(pending)-1]
		if item.n == nil {
			out.WriteString(item.raw)
			continue
		}
		var parts []piece
		switch n := item.n; n.kind {
		case object:
			members := slices.Clone(n.members)
			slices.SortFunc(members, func(a, b member) int { return strings.Compare(a.key, b.key) })
			parts = append(parts, piece{raw: "{"})
			for i, m := range members {
				if i > 0 {
					parts = append(parts, piece{raw: ","})
				}
				parts = append(parts, piece{raw: `"` + escape(m.key) + `":`}, piece{n: m.value})
			}
			parts = append(parts, piece{raw: "}"})
		case array:
			parts = append(parts, piece{raw: "["})
			for i, child := range n.items {
				if i > 0 {
					parts = append(parts, piece{raw: ","})
				}
				parts = append(parts, piece{n: child})
			}
			parts = append(parts, piece{raw: "]"})
		case text:
			out.WriteString(`"` + escape(n.text) + `"`)
		default: // integer, decimal and literal keep their canonical text
			out.WriteString(n.text)
		}
		slices.Reverse(parts)
		pending = append(pending, parts...)
	}
	return out.Bytes()
}

const hexDigits = "0123456789abcdef"

// escape writes a string's characters as §4.1 says, without the quotes.
func escape(s string) string {
	var out strings.Builder
	for _, r := range s {
		switch {
		case r == '"':
			out.WriteString(`\"`)
		case r == '\\':
			out.WriteString(`\\`)
		case r == '\b':
			out.WriteString(`\b`)
		case r == '\t':
			out.WriteString(`\t`)
		case r == '\n':
			out.WriteString(`\n`)
		case r == '\f':
			out.WriteString(`\f`)
		case r == '\r':
			out.WriteString(`\r`)
		case r >= 0x20 && r <= 0x7E:
			out.WriteRune(r)
		case r <= 0xFFFF:
			writeU(&out, int(r))
		default:
			code := int(r) - 0x10000
			writeU(&out, 0xD800+code>>10)
			writeU(&out, 0xDC00+code&0x3FF)
		}
	}
	return out.String()
}

func writeU(out *strings.Builder, code int) {
	out.WriteString(`\u`)
	out.WriteByte(hexDigits[code>>12&0xF])
	out.WriteByte(hexDigits[code>>8&0xF])
	out.WriteByte(hexDigits[code>>4&0xF])
	out.WriteByte(hexDigits[code&0xF])
}
