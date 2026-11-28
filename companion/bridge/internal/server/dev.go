package server

import (
	"context"
	"crypto/subtle"
	"encoding/json"
	"io"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"time"

	v1 "github.com/the40n8/simsight-companion/companion/bridge/gen/simsight/v1"
	"github.com/the40n8/simsight-companion/companion/bridge/internal/hub"
)

// DevFile is the file in the bridge's data folder that turns the
// development console on. It holds the token a caller must send. Without
// it, /dev/run does not exist, and the mod refuses dev commands too.
const DevFile = "dev-console"

// devTimeout bounds one dev command: a console command or Python snippet
// runs on the game's tick, which can be slow while a lot loads.
const devTimeout = 30 * time.Second

// maxDevBody bounds what a caller can send (a script, not a file upload).
const maxDevBody = 256 << 10

// DevToken reads the development token from dataDir, "" when dev mode is off.
func DevToken(dataDir string) string {
	b, err := os.ReadFile(filepath.Join(dataDir, DevFile))
	if err != nil {
		return ""
	}
	return strings.TrimSpace(string(b))
}

// DevHandler serves POST /dev/run: {"console": "..."} or {"python": "..."}
// and answers {"ok": bool, "reason": "...", "output": "..."}.
//
// Development only. It answers 404 unless the request comes from this Mac
// (never the tunnel, never the Wi-Fi) and carries the token from the
// dev-console file, read on every request so deleting the file turns it off
// at once.
func DevHandler(h *hub.Hub, dataDir string) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		token := DevToken(dataDir)
		got := strings.TrimPrefix(r.Header.Get("Authorization"), "Bearer ")
		if token == "" || !localOnly(r) || subtle.ConstantTimeCompare([]byte(got), []byte(token)) != 1 {
			http.NotFound(w, r)
			return
		}
		if r.Method != http.MethodPost {
			http.Error(w, "POST only", http.StatusMethodNotAllowed)
			return
		}
		var req struct {
			Console string `json:"console"`
			Python  string `json:"python"`
		}
		body, err := io.ReadAll(io.LimitReader(r.Body, maxDevBody))
		if err != nil || json.Unmarshal(body, &req) != nil || (req.Console == "") == (req.Python == "") {
			http.Error(w, `send {"console": "..."} or {"python": "..."}`, http.StatusBadRequest)
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), devTimeout)
		defer cancel()
		res := callDev(ctx, h, &v1.DevRequest{Console: req.Console, Python: req.Python})
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]any{
			"ok":     res.GetOutcome().GetOk(),
			"reason": res.GetOutcome().GetReason(),
			"output": res.GetOutput(),
		})
	}
}

// callDev waits up to devTimeout (longer than the phone's command timeout).
func callDev(ctx context.Context, h *hub.Hub, req *v1.DevRequest) *v1.CommandResult {
	return h.CallTimeout(ctx, &v1.ToGame{Command: &v1.ToGame_Dev{Dev: req}}, devTimeout)
}
