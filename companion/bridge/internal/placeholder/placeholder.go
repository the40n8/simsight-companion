// Package placeholder keeps EA's placeholder text off the phone.
//
// Objects nobody buys (puddles, ash piles...) have the literal word "DEBUG"
// as their catalog name; the phone showed and spoke it (2026-11-28). The mod
// already removes it (Scripts/simsight_placeholder.py, same rules); this is
// the last guard, on every message the bridge passes to the phone.
package placeholder

import (
	"regexp"
	"strings"

	"google.golang.org/protobuf/proto"
	"google.golang.org/protobuf/reflect/protoreflect"
)

var (
	// Never display or announce these words (the maintainer, 2026-11-28).
	words = regexp.MustCompile(`(?i)\b(?:debug|placeholder)\b`)
	// A whole text, or one part of it, that is only a placeholder.
	whole = regexp.MustCompile(`(?i)^(?:debug|placeholder|todo|missing\s*string)$|placeholder\s+name$|^\*{2,}.*\*{2,}$|^0x[0-9a-f]{6,16}$`)
	// Parts of a line: "DEBUG. Mop", "Name: DEBUG, 3 options".
	separator = regexp.MustCompile(`\s*[.,;:\n|]\s+|\s*\n\s*|\s+-\s+`)
	spaces    = regexp.MustCompile(`[ \t]{2,}`)
)

// IsPlaceholder reports whether the whole text is a placeholder (or empty).
func IsPlaceholder(text string) bool {
	s := strings.TrimSpace(strings.Trim(strings.TrimSpace(text), ".:,;-"))
	return s == "" || whole.MatchString(s)
}

// Clean returns text without placeholder parts or words; "" when nothing
// real is left.
func Clean(text string) string {
	if strings.TrimSpace(text) == "" || IsPlaceholder(text) {
		return ""
	}
	parts := separator.Split(text, -1)
	seps := separator.FindAllString(text, -1)
	dirty := words.MatchString(text)
	for _, p := range parts {
		if strings.TrimSpace(p) != "" && IsPlaceholder(p) {
			dirty = true
		}
	}
	if !dirty {
		return text
	}
	var b strings.Builder
	for i, p := range parts {
		p = strings.Trim(spaces.ReplaceAllString(words.ReplaceAllString(p, ""), " "), " -:")
		if p == "" || IsPlaceholder(p) {
			continue
		}
		if b.Len() > 0 {
			b.WriteString(seps[i-1])
		}
		b.WriteString(p)
	}
	return strings.Trim(b.String(), " ,;:-|")
}

// skip: fields that hold identifiers, not text for people, and the dev
// console's output (a developer must see the game's raw answer).
func skip(name string) bool {
	n := strings.ToLower(name)
	if n == "output" {
		return true
	}
	for _, suffix := range []string{"id", "ids", "key", "keys", "url", "token", "icon"} {
		if strings.HasSuffix(n, suffix) {
			return true
		}
	}
	return false
}

// Message cleans every text field of m, recursively, in place.
func Message(m proto.Message) {
	if m == nil {
		return
	}
	clean(m.ProtoReflect())
}

func clean(m protoreflect.Message) {
	if !m.IsValid() {
		return
	}
	m.Range(func(fd protoreflect.FieldDescriptor, v protoreflect.Value) bool {
		switch {
		case fd.IsList():
			list := v.List()
			for i := 0; i < list.Len(); i++ {
				switch fd.Kind() {
				case protoreflect.MessageKind, protoreflect.GroupKind:
					clean(list.Get(i).Message())
				case protoreflect.StringKind:
					if !skip(string(fd.Name())) {
						list.Set(i, protoreflect.ValueOfString(Clean(list.Get(i).String())))
					}
				}
			}
		case fd.IsMap():
			mp := v.Map()
			mp.Range(func(k protoreflect.MapKey, mv protoreflect.Value) bool {
				switch fd.MapValue().Kind() {
				case protoreflect.MessageKind, protoreflect.GroupKind:
					clean(mv.Message())
				case protoreflect.StringKind:
					if !skip(string(fd.Name())) {
						mp.Set(k, protoreflect.ValueOfString(Clean(mv.String())))
					}
				}
				return true
			})
		case fd.Kind() == protoreflect.MessageKind || fd.Kind() == protoreflect.GroupKind:
			clean(v.Message())
		case fd.Kind() == protoreflect.StringKind && !skip(string(fd.Name())):
			if c := Clean(v.String()); c != v.String() {
				m.Set(fd, protoreflect.ValueOfString(c))
			}
		}
		return true
	})
}
