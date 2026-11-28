package server

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	v1 "github.com/the40n8/simsight-companion/companion/bridge/gen/simsight/v1"
	"github.com/the40n8/simsight-companion/companion/bridge/internal/hub"
)

// devGame answers every dev command with what it was asked.
func devGame(t *testing.T) *hub.Hub {
	t.Helper()
	var h *hub.Hub
	h = hub.New(func(cmd *v1.ToGame) error {
		d := cmd.GetDev()
		go h.Resolve(&v1.CommandResult{
			Id:      cmd.GetId(),
			Outcome: &v1.CommandOutcome{Ok: true},
			Output:  "ran " + d.GetConsole() + d.GetPython(),
		})
		return nil
	})
	h.SetConnected(true)
	return h
}

func devRequest(body, token string, tweak func(*http.Request)) *http.Request {
	r := httptest.NewRequest(http.MethodPost, "http://127.0.0.1:47800/dev/run", strings.NewReader(body))
	r.RemoteAddr = "127.0.0.1:50000"
	if token != "" {
		r.Header.Set("Authorization", "Bearer "+token)
	}
	if tweak != nil {
		tweak(r)
	}
	return r
}

func TestDevRun(t *testing.T) {
	dir := t.TempDir()
	h := devGame(t)
	handler := DevHandler(h, dir)
	run := func(r *http.Request) *httptest.ResponseRecorder {
		w := httptest.NewRecorder()
		handler(w, r)
		return w
	}

	// No dev-console file: the endpoint does not exist.
	if w := run(devRequest(`{"console":"x"}`, "", nil)); w.Code != http.StatusNotFound {
		t.Fatalf("dev off: got %d, want 404", w.Code)
	}
	if err := os.WriteFile(filepath.Join(dir, DevFile), []byte("s3cret\n"), 0o600); err != nil {
		t.Fatal(err)
	}

	refused := map[string]*http.Request{
		"no token":    devRequest(`{"console":"x"}`, "", nil),
		"wrong token": devRequest(`{"console":"x"}`, "nope", nil),
		"tunnel": devRequest(`{"console":"x"}`, "s3cret", func(r *http.Request) {
			r.Header.Set("Cf-Connecting-Ip", "203.0.113.9")
		}),
		"wi-fi": devRequest(`{"console":"x"}`, "s3cret", func(r *http.Request) {
			r.RemoteAddr = "192.168.1.20:50000"
		}),
		"other host name": devRequest(`{"console":"x"}`, "s3cret", func(r *http.Request) {
			r.Host = "sims.example.org"
		}),
	}
	for name, r := range refused {
		if w := run(r); w.Code != http.StatusNotFound {
			t.Errorf("%s: got %d, want 404", name, w.Code)
		}
	}

	if w := run(devRequest(`{"console":"a","python":"b"}`, "s3cret", nil)); w.Code != http.StatusBadRequest {
		t.Errorf("both fields: got %d, want 400", w.Code)
	}

	w := run(devRequest(`{"python":"1+1"}`, "s3cret", nil))
	if w.Code != http.StatusOK {
		t.Fatalf("allowed: got %d: %s", w.Code, w.Body)
	}
	var got struct {
		OK     bool   `json:"ok"`
		Output string `json:"output"`
	}
	if err := json.Unmarshal(w.Body.Bytes(), &got); err != nil {
		t.Fatal(err)
	}
	if !got.OK || got.Output != "ran 1+1" {
		t.Errorf("answer = %+v", got)
	}

	// Deleting the file turns it off at once.
	if err := os.Remove(filepath.Join(dir, DevFile)); err != nil {
		t.Fatal(err)
	}
	if w := run(devRequest(`{"console":"x"}`, "s3cret", nil)); w.Code != http.StatusNotFound {
		t.Errorf("after removal: got %d, want 404", w.Code)
	}
}
