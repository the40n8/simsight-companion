package server

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	v1 "github.com/the40n8/simsight-companion/companion/bridge/gen/simsight/v1"

	"github.com/the40n8/simsight-companion/companion/bridge/internal/pairing"
	"github.com/the40n8/simsight-companion/companion/bridge/internal/update"
)

func TestSetupChecksForUpdates(t *testing.T) {
	gh := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"tag_name":"v2026.12.01","assets":[]}`))
	}))
	defer gh.Close()
	s, dir := newTestSetup(t)
	s.links = func() (string, string) { return "", "starting" } // the game is running
	s.Updates = update.New("v2026.11.25", dir)
	s.Updates.API = gh.URL

	get := func() string {
		req := httptest.NewRequest(http.MethodGet, "http://127.0.0.1:47800/setup?update=1", nil)
		req.RemoteAddr = "127.0.0.1:50000"
		w := httptest.NewRecorder()
		s.ServeHTTP(w, req)
		return w.Body.String()
	}
	if page := get(); !strings.Contains(page, "Installed: SimSight v2026.11.25") || !strings.Contains(page, "Check for updates") {
		t.Fatal("the page should show the version and the check button")
	}
	if w := setupPost(t, s, url.Values{"csrf": {s.csrf}, "action": {"update-check"}}, ""); w.Code != http.StatusSeeOther {
		t.Fatalf("check: %d", w.Code)
	}
	page := get()
	for _, want := range []string{`role="status"`, "SimSight v2026.12.01 is available.", "Download SimSight v2026.12.01", "installed when you quit the game"} {
		if !strings.Contains(page, want) {
			t.Errorf("page lacks %q", want)
		}
	}
	// Without a matching zip, downloading says so instead of failing silently.
	setupPost(t, s, url.Values{"csrf": {s.csrf}, "action": {"update-get"}}, "")
	if page := get(); !strings.Contains(page, `role="alert"`) || !strings.Contains(page, "was not downloaded") {
		t.Error("a failed download should be reported")
	}
	// Other sites cannot start a download.
	if w := setupPost(t, s, url.Values{"csrf": {s.csrf}, "action": {"update-get"}}, "https://evil.example"); w.Code != http.StatusForbidden {
		t.Errorf("cross-site update: %d", w.Code)
	}
}

func TestSetupChoosesTheUpdateChannel(t *testing.T) {
	s, dir := newTestSetup(t)
	s.Updates = update.New("v2026.11.25", dir)
	get := func() string {
		req := httptest.NewRequest(http.MethodGet, "http://127.0.0.1:47800/setup?update=1", nil)
		req.RemoteAddr = "127.0.0.1:50000"
		w := httptest.NewRecorder()
		s.ServeHTTP(w, req)
		return w.Body.String()
	}
	if page := get(); !strings.Contains(page, `id="channel-stable" name="channel" value="stable" aria-describedby="hint-stable" checked`) {
		t.Fatal("stable should be chosen by default")
	}
	setupPost(t, s, url.Values{"csrf": {s.csrf}, "action": {"update-channel"}, "channel": {"testing"}}, "")
	if s.Updates.ChannelName() != update.Testing {
		t.Fatal("the updater should use the testing channel")
	}
	cfg, err := pairing.Load(dir)
	if err != nil || cfg.UpdateChannel != "testing" {
		t.Fatalf("saved channel: %v %q", err, cfg.UpdateChannel)
	}
	if page := get(); !strings.Contains(page, `value="testing" aria-describedby="hint-testing" checked`) || !strings.Contains(page, "testing versions are offered") {
		t.Error("the page should show the testing channel chosen")
	}
	setupPost(t, s, url.Values{"csrf": {s.csrf}, "action": {"update-channel"}, "channel": {"anything"}}, "")
	if cfg, _ := pairing.Load(dir); cfg.UpdateChannel != "" || s.Updates.ChannelName() != update.Stable {
		t.Error("an unknown channel saves the default, stable")
	}
}

func getSetup(t *testing.T, s *Setup, target string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequest(http.MethodGet, "http://127.0.0.1:47800"+target, nil)
	req.RemoteAddr = "127.0.0.1:50000"
	w := httptest.NewRecorder()
	s.ServeHTTP(w, req)
	return w
}

// pagePost is the page's own post (setupScript): the answer is the update
// part of the page, not a redirect.
func pagePost(t *testing.T, s *Setup, form url.Values, origin string) *httptest.ResponseRecorder {
	t.Helper()
	req := httptest.NewRequest(http.MethodPost, "http://127.0.0.1:47800/setup", strings.NewReader(form.Encode()))
	req.RemoteAddr = "127.0.0.1:50000"
	req.Header.Set("Content-Type", "application/x-www-form-urlencoded")
	req.Header.Set("Origin", origin)
	req.Header.Set(pageFetch, "1")
	w := httptest.NewRecorder()
	s.ServeHTTP(w, req)
	return w
}

const here = "http://127.0.0.1:47800"

func TestUpdateButtonSaysWhatItDoes(t *testing.T) {
	gh := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"tag_name":"v2026.12.01","assets":[]}`))
	}))
	defer gh.Close()
	s, dir := newTestSetup(t)
	s.links = func() (string, string) { return "", "starting" }
	s.Updates = update.New("v2026.11.25", dir)
	s.Updates.API = gh.URL

	// No JavaScript: the redirect lands on the update part, and the result
	// is inside it, not at the top of the page.
	w := setupPost(t, s, url.Values{"csrf": {s.csrf}, "action": {"update-check"}}, "")
	if loc := w.Header().Get("Location"); w.Code != http.StatusSeeOther || loc != "/setup?update=1#update" {
		t.Fatalf("check: %d %q", w.Code, loc)
	}
	res := getSetup(t, s, "/setup?update=1")
	page := res.Body.String()
	part := strings.Index(page, `<div id="update-part">`)
	note := strings.Index(page, `id="update-result" tabindex="-1" role="status"`)
	if part < 0 || note < part || !strings.Contains(page[note:], "SimSight v2026.12.01 is available.") {
		t.Fatal("the result should be inside the update part, focusable")
	}
	// The download button: its busy label and the status line next to it.
	for _, want := range []string{
		`data-busy="Downloading SimSight v2026.12.01…"`,
		`<progress hidden aria-label="Download"></progress>`,
		`<p class="progress" role="status" data-status></p>`,
		"<script>" + setupScript + "</script>",
	} {
		if !strings.Contains(page, want) {
			t.Errorf("page lacks %q", want)
		}
	}
	csp := res.Header().Get("Content-Security-Policy")
	if !strings.Contains(csp, "script-src '"+setupScriptHash+"'") || !strings.Contains(csp, "connect-src 'self'") {
		t.Errorf("the script is not allowed: %q", csp)
	}

	// The page's own post gets the update part back, with the result.
	w = pagePost(t, s, url.Values{"csrf": {s.csrf}, "action": {"update-get"}}, here)
	frag := w.Body.String()
	if w.Code != http.StatusOK || !strings.HasPrefix(frag, `<div id="update-part">`) || strings.Contains(frag, "<html") {
		t.Fatalf("page post: %d %s", w.Code, frag)
	}
	if !strings.Contains(frag, `id="update-result" tabindex="-1" role="alert"`) || !strings.Contains(frag, "was not downloaded") {
		t.Error("a failed download should come back as an alert in the update part")
	}
	if strings.Contains(getSetup(t, s, "/setup?update=1").Body.String(), "was not downloaded") {
		t.Error("the note is shown once")
	}
	// Other sites cannot use the page's post either.
	if w := pagePost(t, s, url.Values{"csrf": {s.csrf}, "action": {"update-get"}}, "https://evil.example"); w.Code != http.StatusForbidden {
		t.Errorf("cross-site page post: %d", w.Code)
	}
}

func TestUpdateProgress(t *testing.T) {
	release := make(chan struct{})
	half := make(chan struct{})
	mux := http.NewServeMux()
	var gh *httptest.Server
	mux.HandleFunc("/repos/"+update.Repo+"/releases/latest", func(w http.ResponseWriter, r *http.Request) {
		_ = json.NewEncoder(w).Encode(map[string]any{"tag_name": "v2026.12.01", "assets": []map[string]string{
			{"name": update.Asset(), "browser_download_url": gh.URL + "/zip"},
			{"name": "SHA256SUMS", "browser_download_url": gh.URL + "/sums"},
		}})
	})
	mux.HandleFunc("/sums", func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(strings.Repeat("0", 64) + "  " + update.Asset() + "\n"))
	})
	mux.HandleFunc("/zip", func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Length", "2000")
		_, _ = w.Write(make([]byte, 1000))
		w.(http.Flusher).Flush()
		close(half)
		<-release
		_, _ = w.Write(make([]byte, 1000))
	})
	gh = httptest.NewServer(mux)
	defer gh.Close()
	s, dir := newTestSetup(t)
	s.Updates = update.New("v2026.11.25", dir)
	s.Updates.API = gh.URL

	type progress struct {
		Busy        bool
		Done, Total int64
	}
	read := func() progress {
		w := getSetup(t, s, "/setup?progress=1")
		var p progress
		if err := json.Unmarshal(w.Body.Bytes(), &p); err != nil || w.Header().Get("Content-Type") != "application/json" {
			t.Fatalf("progress: %v %q", err, w.Body)
		}
		return p
	}
	if p := read(); p.Busy {
		t.Fatal("no download yet")
	}
	done := make(chan string)
	go func() {
		done <- pagePost(t, s, url.Values{"csrf": {s.csrf}, "action": {"update-get"}}, here).Body.String()
	}()
	<-half
	deadline := time.Now().Add(5 * time.Second)
	for p := read(); !p.Busy || p.Done != 1000 || p.Total != 2000; p = read() {
		if time.Now().After(deadline) {
			t.Fatalf("progress during the download: %+v", p)
		}
		time.Sleep(10 * time.Millisecond)
	}
	close(release)
	if body := <-done; !strings.Contains(body, "fingerprint") {
		t.Errorf("zeros do not match the fingerprint: %s", body)
	}
	if p := read(); p.Busy {
		t.Error("the download is over")
	}
}

// readyUpdate stages a downloaded update, as Download leaves it.
func readyUpdate(t *testing.T, dir, tag string) {
	t.Helper()
	folder := filepath.Join(dir, "update")
	installer := filepath.Join(folder, tag, "install.sh")
	if err := os.MkdirAll(filepath.Dir(installer), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(installer, []byte("#!/bin/zsh\n"), 0o600); err != nil {
		t.Fatal(err)
	}
	b, _ := json.Marshal(map[string]string{"tag": tag, "installer": installer})
	if err := os.WriteFile(filepath.Join(folder, "ready.json"), b, 0o600); err != nil {
		t.Fatal(err)
	}
}

func TestSaveTheGameBeforeQuitting(t *testing.T) {
	s, dir := newTestSetup(t)
	s.links = func() (string, string) { return "", "starting" } // the game is running
	s.Updates = update.New("v2026.11.25", dir)
	s.saveEvery = time.Millisecond
	readyUpdate(t, dir, "v2026.12.01")
	var sent []*v1.ToGame
	answers := []*v1.CommandOutcome{{Reason: "saving"}, {Reason: "saving"}, {Ok: true}}
	s.Game = func(ctx context.Context, cmd *v1.ToGame) *v1.CommandOutcome {
		sent = append(sent, cmd)
		out := answers[0]
		answers = answers[1:]
		return out
	}
	page := getSetup(t, s, "/setup").Body.String()
	for _, want := range []string{
		"SimSight v2026.12.01 is downloaded. Installed when you quit the game; the next start uses it.",
		`value="save-game"`, `data-busy="Saving the game…"`, "Save the game now",
	} {
		if !strings.Contains(page, want) {
			t.Errorf("page lacks %q", want)
		}
	}
	frag := pagePost(t, s, url.Values{"csrf": {s.csrf}, "action": {"save-game"}}, here).Body.String()
	if len(sent) != 3 || sent[0].GetSaveAndQuit() == nil {
		t.Fatalf("the game should be asked to save until it has: %v", sent)
	}
	if !strings.Contains(frag, `role="status"`) || !strings.Contains(frag, "Saved. You can quit the game now. SimSight v2026.12.01 is installed as the game closes") {
		t.Errorf("save result: %s", frag)
	}

	// The game cannot save: an alert that says what to do, at the anchor.
	s.Game = func(context.Context, *v1.ToGame) *v1.CommandOutcome { return &v1.CommandOutcome{Reason: "save_locked"} }
	if w := setupPost(t, s, url.Values{"csrf": {s.csrf}, "action": {"save-game"}}, ""); w.Header().Get("Location") != "/setup?update=1#update" {
		t.Fatalf("save redirect: %q", w.Header().Get("Location"))
	}
	if page := getSetup(t, s, "/setup?update=1").Body.String(); !strings.Contains(page, `role="alert"`) || !strings.Contains(page, "cannot save right now") {
		t.Error("a refused save should be an alert")
	}

	// With the game closed there is nothing to save.
	s.links = nil
	if strings.Contains(getSetup(t, s, "/setup").Body.String(), "save-game") {
		t.Error("no save button with the game closed")
	}
	if w := setupPost(t, s, url.Values{"csrf": {s.csrf}, "action": {"save-game"}}, ""); w.Code != http.StatusNotFound {
		t.Errorf("save with the game closed: %d", w.Code)
	}
}

func TestSaysUpdatedOnce(t *testing.T) {
	s, dir := newTestSetup(t)
	s.Updates = update.New("v2026.12.01", dir)
	s.Updated("v2026.12.01")
	if page := getSetup(t, s, "/setup").Body.String(); !strings.Contains(page, `<p role="status" class="note saved">SimSight updated to v2026.12.01.</p>`) {
		t.Error("the first page after an update should say so")
	}
	if strings.Contains(getSetup(t, s, "/setup").Body.String(), "SimSight updated to") {
		t.Error("said once")
	}
}
