package placeholder

import (
	"strings"
	"testing"

	v1 "github.com/the40n8/simsight-companion/companion/bridge/gen/simsight/v1"
)

func TestClean(t *testing.T) {
	cases := map[string]string{
		"DEBUG":                             "",
		"** DEBUG **":                       "",
		"dirtMoundGENdirt placeholder name": "",
		" Debug. ":                          "",
		"***LOC 0x1A2B3C4D***":              "",
		"Puddle":                            "Puddle",
		"Career: None":                      "Career: None",
		"Debugging Skill":                   "Debugging Skill",
		"DEBUG. Mop":                        "Mop",
		"Mop. DEBUG":                        "Mop",
		"Name: DEBUG, 3 options":            "Name, 3 options",
		"Clean up DEBUG":                    "Clean up",
		"Debug Fill Needs":                  "Fill Needs",
	}
	for in, want := range cases {
		if got := Clean(in); got != want {
			t.Errorf("Clean(%q) = %q, want %q", in, got, want)
		}
		if strings.Contains(strings.ToLower(Clean(in)), "debug ") || strings.EqualFold(Clean(in), "debug") {
			t.Errorf("Clean(%q) still says debug", in)
		}
	}
}

func TestMessage(t *testing.T) {
	r := &v1.CommandResult{
		Id:      "DEBUG", // identifiers are left alone
		Outcome: &v1.CommandOutcome{Reason: "x"},
		Output:  "DEBUG", // the dev console shows the raw answer
		Targets: []*v1.Target{{Name: "DEBUG. Mop"}},
	}
	Message(r)
	if r.GetId() != "DEBUG" || r.GetOutput() != "DEBUG" || r.GetTargets()[0].GetName() != "Mop" {
		t.Errorf("got id=%q output=%q target=%q", r.GetId(), r.GetOutput(), r.GetTargets()[0].GetName())
	}
}
