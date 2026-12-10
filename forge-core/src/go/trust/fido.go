package trust

// The FIDO core: a security-key signature, checked strictly (D-20 SG-9, as §14 AC-6 makes it
// precise; forge-core/docs/fxts/forge-approval-v1.md §3), as forge_core.trust.fido in Python.
//
// A signature is an SSHSIG (OpenSSH PROTOCOL.sshsig, version 1) made by a FIDO2 credential
// through OpenSSH (PROTOCOL.u2f): sk-ssh-ed25519@openssh.com or
// sk-ecdsa-sha2-nistp256@openssh.com. Check runs the twenty steps of §3.3 in their order and
// names the first that fails, by one cause of the governed list approval-refusals; both
// languages are held to the vectors under forge-core/src/go/approval/testdata.
//
// OpenSSH's own verifier accepts a signature made without a touch, with the backup flags set,
// or with a high ECDSA s; those refusals are Forge's, made here. Nothing here reads a clock or
// a file: the authorities come from the pinned anchor, and the last counter from the chain.

import (
	"bytes"
	"crypto/ecdsa"
	"crypto/ed25519"
	"crypto/elliptic"
	"crypto/sha256"
	"crypto/sha512"
	"encoding/base64"
	"encoding/binary"
	"fmt"
	"maps"
	"math/big"
	"slices"
	"strings"
)

// The two roles a credential holds (§2): release keys sign approval acts (D-20 SG-1); root
// keys sign only authorities files.
const (
	KeyRoleRoot    = "root"
	KeyRoleRelease = "release"
)

// What every approval signature uses (§3.2), and the key types it admits (§3.3 step 5).
const (
	approvalNamespace = "forge-approval"
	approvalHash      = "sha512"
	keyTypeEd25519    = "sk-ssh-ed25519@openssh.com"
	keyTypeECDSA      = "sk-ecdsa-sha2-nistp256@openssh.com"
)

// The flags byte (§3.3 steps 14 to 17): the one byte a signature may carry is user present
// and user verified.
const (
	flagUserPresent  = 0x01
	flagUserVerified = 0x04
	flagsBackup      = 0x08 | 0x10
	flagsAllowed     = flagUserPresent | flagUserVerified
)

// p256Order is the order n of P-256; an ECDSA s above half of it is refused (§3.3 step 18).
var (
	p256Order     = elliptic.P256().Params().N
	p256HalfOrder = new(big.Int).Rsh(p256Order, 1)
)

// SignatureRefused is a signature that does not count: one cause of approval-refusals, and a
// detail for a person. Only the cause is held equal across languages (§1). The name differs
// from Python's Refused because this package's Refused is a certificate's refusal.
type SignatureRefused struct {
	Cause  string
	Detail string
}

func (r *SignatureRefused) Error() string {
	if r.Detail == "" {
		return r.Cause
	}
	return r.Cause + ": " + r.Detail
}

func signatureRefused(cause, format string, args ...any) *SignatureRefused {
	return &SignatureRefused{Cause: cause, Detail: fmt.Sprintf(format, args...)}
}

// Credential is a credential the anchor enrols: its id, its role and its key blob (§2).
type Credential struct {
	ID   string
	Role string
	Blob []byte
}

// Authorities is what a verifier is given from the pinned anchor (§2).
type Authorities struct {
	Deployment  string
	Version     int
	Credentials []Credential
}

// NewAuthorities builds the authorities from each role's credentials, an id to its OpenSSH
// public key line "<type> <base64> [comment]". The credentials are kept root first, then
// release, each in the order of their ids, so the result does not depend on a map's order.
// A key line whose second field is not standard base64 in its one spelling is refused, and so
// is one key blob enrolled twice, in one role or in two: §3.3 step 7 finds a signature's
// credential by its key blob, so a blob must name one credential.
func NewAuthorities(deployment string, version int, root, release map[string]string) (Authorities, error) {
	a := Authorities{Deployment: deployment, Version: version}
	seen := map[string]string{}
	for _, role := range []struct {
		name  string
		lines map[string]string
	}{{KeyRoleRoot, root}, {KeyRoleRelease, release}} {
		for _, id := range slices.Sorted(maps.Keys(role.lines)) {
			blob, err := keyBlob(role.lines[id])
			if err != nil {
				return Authorities{}, fmt.Errorf("authorities: %s key %s: %w", role.name, id, err)
			}
			if first, twice := seen[string(blob)]; twice {
				return Authorities{}, fmt.Errorf("authorities: one key is enrolled as %s and as %s", first, id)
			}
			seen[string(blob)] = id
			a.Credentials = append(a.Credentials, Credential{ID: id, Role: role.name, Blob: blob})
		}
	}
	return a, nil
}

// keyBlob is the key blob of an OpenSSH public key line, "<type> <base64> [comment]": the
// standard base64 decoding of its second field, in its one spelling.
func keyBlob(publicKey string) ([]byte, error) {
	fields := strings.Fields(publicKey)
	if len(fields) < 2 {
		return nil, fmt.Errorf("an OpenSSH public key line is a type and a key")
	}
	blob, ok := strictBase64(fields[1])
	if !ok {
		return nil, fmt.Errorf("the key is not standard base64 in its one spelling")
	}
	return blob, nil
}

// application is what every credential of this deployment signs for (§3.3 step 9).
func (a Authorities) application() []byte { return []byte("ssh:forge-" + a.Deployment) }

// Counted is a signature that counts: whose it is, and the counter it gave.
type Counted struct {
	Credential string
	Counter    uint32
}

// strictBase64 decodes standard base64 with padding and accepts only the one spelling that
// encoding the bytes gives: Strict refuses a non-zero padding bit, and the comparison refuses
// the line breaks Go's decoder skips.
func strictBase64(text string) ([]byte, bool) {
	raw, err := base64.StdEncoding.Strict().DecodeString(text)
	if err != nil || base64.StdEncoding.EncodeToString(raw) != text {
		return nil, false
	}
	return raw, true
}

// sshReader reads bytes in OpenSSH's layout: a string is a uint32 length and that many
// bytes. Once a read runs past the end, every later read fails too.
type sshReader struct {
	data []byte
	at   int
	bad  bool
}

func (r *sshReader) take(n uint64) []byte {
	if r.bad || n > uint64(len(r.data)-r.at) {
		r.bad = true
		return nil
	}
	part := r.data[r.at : r.at+int(n)]
	r.at += int(n)
	return part
}

func (r *sshReader) uint32() uint32 {
	b := r.take(4)
	if b == nil {
		return 0
	}
	return binary.BigEndian.Uint32(b)
}

func (r *sshReader) byte() byte {
	b := r.take(1)
	if b == nil {
		return 0
	}
	return b[0]
}

func (r *sshReader) string() []byte {
	n := r.uint32()
	if r.bad {
		return nil
	}
	return r.take(uint64(n))
}

// ok reports that every read fitted; done that, and that nothing is left over.
func (r *sshReader) ok() bool   { return !r.bad }
func (r *sshReader) done() bool { return !r.bad && r.at == len(r.data) }

// appendString appends data as an OpenSSH string; every string written here is a few bytes.
func appendString(out, data []byte) []byte {
	return append(binary.BigEndian.AppendUint32(out, uint32(len(data))), data...)
}

// signedData is what an SSHSIG signs for message (§3.2).
func signedData(message []byte) []byte {
	digest := sha512.Sum512(message)
	out := []byte("SSHSIG")
	for _, part := range [][]byte{[]byte(approvalNamespace), nil, []byte(approvalHash), digest[:]} {
		out = appendString(out, part)
	}
	return out
}

// authenticated is the 69 bytes the authenticator signs (§3.2).
func authenticated(application []byte, flags byte, counter uint32, data []byte) []byte {
	app, signed := sha256.Sum256(application), sha256.Sum256(data)
	out := make([]byte, 0, 69)
	out = append(out, app[:]...)
	out = append(out, flags)
	out = binary.BigEndian.AppendUint32(out, counter)
	return append(out, signed[:]...)
}

// mpint reads a strict RFC 4251 mpint that is at least 1 and below the order of P-256: no
// sign bit, no leading zero it does not need.
func mpint(data []byte) (*big.Int, bool) {
	if len(data) == 0 || data[0]&0x80 != 0 {
		return nil, false
	}
	if data[0] == 0 && (len(data) == 1 || data[1]&0x80 == 0) {
		return nil, false
	}
	value := new(big.Int).SetBytes(data)
	if value.Sign() < 1 || value.Cmp(p256Order) >= 0 {
		return nil, false
	}
	return value, true
}

// Check says whether signature counts over message by a key of role, or refuses it with the
// first of §3.3's twenty steps that fails, as a *SignatureRefused. counters holds each
// credential's last counter earlier in the chain; a credential not in it has signed nothing
// before.
func Check(signature string, message []byte, a Authorities, role string, counters map[string]uint32) (Counted, error) {
	const malformed = "signature-malformed"
	raw, ok := strictBase64(signature) // 1
	if !ok {
		return Counted{}, signatureRefused(malformed, "not standard base64 in its one spelling")
	}
	outer := &sshReader{data: raw}
	magic := outer.take(6) // 2
	version := outer.uint32()
	if !outer.ok() || string(magic) != "SSHSIG" {
		return Counted{}, signatureRefused(malformed, "not an SSHSIG")
	}
	if version != 1 { // 3
		return Counted{}, signatureRefused("sshsig-version", "version %d", version)
	}
	public, namespace, reserved := outer.string(), outer.string(), outer.string() // 4, read left to right
	hashAlgorithm, inner := outer.string(), outer.string()
	if !outer.done() {
		return Counted{}, signatureRefused(malformed, "the SSHSIG's five strings")
	}

	key := &sshReader{data: public}
	keyType := string(key.string()) // 5
	if !key.ok() {
		return Counted{}, signatureRefused(malformed, "the public key's type")
	}
	if keyType != keyTypeEd25519 && keyType != keyTypeECDSA {
		cause := "not-a-security-key"
		if strings.HasPrefix(keyType, "sk-") {
			cause = "key-type-not-allowed"
		}
		return Counted{}, signatureRefused(cause, "%q", keyType)
	}
	var point []byte // 6
	if keyType == keyTypeEd25519 {
		if point = key.string(); len(point) != ed25519.PublicKeySize {
			key.bad = true
		}
	} else {
		if string(key.string()) != "nistp256" {
			key.bad = true
		}
		if point = key.string(); len(point) != 65 || point[0] != 0x04 {
			key.bad = true
		}
	}
	application := key.string()
	if !key.done() {
		return Counted{}, signatureRefused(malformed, "the public key's layout")
	}

	var enrolled *Credential // 7
	for i := range a.Credentials {
		if bytes.Equal(a.Credentials[i].Blob, public) {
			enrolled = &a.Credentials[i]
			break
		}
	}
	if enrolled == nil {
		return Counted{}, signatureRefused("key-not-enrolled", "")
	}
	if enrolled.Role != role { // 8
		return Counted{}, signatureRefused("key-wrong-role", "%s is a %s key", enrolled.ID, enrolled.Role)
	}
	if !bytes.Equal(application, a.application()) { // 9
		return Counted{}, signatureRefused("wrong-application", "%q", application)
	}
	if string(namespace) != approvalNamespace { // 10
		return Counted{}, signatureRefused("wrong-namespace", "%q", namespace)
	}
	if len(reserved) != 0 { // 11
		return Counted{}, signatureRefused("reserved-not-empty", "")
	}
	if string(hashAlgorithm) != approvalHash { // 12
		return Counted{}, signatureRefused("hash-not-sha512", "%q", hashAlgorithm)
	}

	blob := &sshReader{data: inner} // 13
	if string(blob.string()) != keyType {
		blob.bad = true
	}
	body := blob.string()
	var r, s *big.Int
	if blob.ok() {
		if keyType == keyTypeEd25519 {
			if len(body) != ed25519.SignatureSize {
				blob.bad = true
			}
		} else {
			pair := &sshReader{data: body}
			rText, sText := pair.string(), pair.string()
			var rOK, sOK bool
			r, rOK = mpint(rText)
			s, sOK = mpint(sText)
			if !pair.done() || !rOK || !sOK {
				blob.bad = true
			}
		}
	}
	flags := blob.byte()
	counter := blob.uint32()
	if !blob.done() {
		return Counted{}, signatureRefused(malformed, "the signature's layout")
	}

	if flags&flagUserPresent == 0 { // 14
		return Counted{}, signatureRefused("no-user-presence", "flags 0x%02x", flags)
	}
	if flags&flagUserVerified == 0 { // 15
		return Counted{}, signatureRefused("no-user-verification", "flags 0x%02x", flags)
	}
	if flags&flagsBackup != 0 { // 16
		return Counted{}, signatureRefused("backed-up-credential", "flags 0x%02x", flags)
	}
	if flags != flagsAllowed { // 17
		return Counted{}, signatureRefused("flag-not-allowed", "flags 0x%02x", flags)
	}
	if keyType == keyTypeECDSA && s.Cmp(p256HalfOrder) > 0 { // 18
		return Counted{}, signatureRefused("high-s", "")
	}

	signed := authenticated(application, flags, counter, signedData(message)) // 19
	if !verifies(keyType, point, body, r, s, signed) {
		return Counted{}, signatureRefused("signature-invalid", "")
	}

	if last, given := counters[enrolled.ID]; given && (counter != 0 || last != 0) && counter <= last { // 20
		return Counted{}, signatureRefused("counter-not-risen", "%d after %d", counter, last)
	}
	return Counted{Credential: enrolled.ID, Counter: counter}, nil
}

// verifies is §3.3 step 19: Ed25519 as RFC 8032 verifies it, which Go's ed25519.Verify does
// with S below the group order; or ECDSA over P-256 with SHA-256, the point read as SEC 1's
// uncompressed form and refused when it is not on the curve.
func verifies(keyType string, point, body []byte, r, s *big.Int, signed []byte) bool {
	if keyType == keyTypeEd25519 {
		return ed25519.Verify(ed25519.PublicKey(point), signed, body)
	}
	pub, err := ecdsa.ParseUncompressedPublicKey(elliptic.P256(), point)
	if err != nil {
		return false
	}
	digest := sha256.Sum256(signed)
	return ecdsa.Verify(pub, digest[:], r, s)
}
