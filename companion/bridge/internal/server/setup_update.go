package server

import (
	"context"
	"encoding/json"
	"errors"
	"log/slog"
	"net/http"
	"time"

	v1 "github.com/the40n8/simsight-companion/companion/bridge/gen/simsight/v1"
	"github.com/the40n8/simsight-companion/companion/bridge/internal/hub"
	"github.com/the40n8/simsight-companion/companion/bridge/internal/pairing"
	"github.com/the40n8/simsight-companion/companion/bridge/internal/update"
)

// The "SimSight version" part of the setup page: check for a newer
// release, download it, install it (now with the game closed, or when the
// game quits), and save the game so the player can quit it.
//
// Without JavaScript each button is a plain form post: the server does the
// work, then sends the browser back to /setup?update=1#update, where the
// result is shown inside that part, next to the buttons. With JavaScript
// (setupScript) the page posts the same form itself, shows the progress
// next to the button, and puts that part back with the result, focused.

// pageFetch is the header setupScript sends: answer with the update part
// of the page instead of a redirect.
const pageFetch = "X-SimSight-Page"

// GameFunc sends a command to the game and waits for its answer.
type GameFunc func(ctx context.Context, cmd *v1.ToGame) *v1.CommandOutcome

type updateView struct {
	Shown       bool
	Version     string
	Released    bool   // this build is a release, so it can be updated
	Latest      string // the latest release, once checked
	Newer       bool
	Ready       string // a downloaded update waiting to be installed
	LastProblem string // the end of a failed installer run
	Channel     string // update.Stable or update.Testing
	CanSave     bool   // the game is running and can be asked to save
	Note        string // what the last update action did, shown once
	NoteBad     bool
}

func (s *Setup) updateData() updateView {
	u := s.Updates
	if u == nil {
		return updateView{}
	}
	v := updateView{Shown: true, Version: u.Version, Released: u.Released(), Ready: u.Ready(),
		Channel: u.ChannelName(), CanSave: s.links != nil && s.Game != nil}
	s.mu.Lock()
	v.Latest = s.latest
	s.mu.Unlock()
	v.Newer = update.Newer(u.Version, v.Latest)
	if v.Ready != "" {
		v.LastProblem = u.LastLog()
	}
	return v
}

func (s *Setup) note(text string, bad bool) {
	s.mu.Lock()
	s.updateNote, s.updateBad = text, bad
	s.mu.Unlock()
}

// takeNote is the last update note, once.
func (s *Setup) takeNote() (string, bool) {
	s.mu.Lock()
	defer s.mu.Unlock()
	text, bad := s.updateNote, s.updateBad
	s.updateNote, s.updateBad = "", false
	return text, bad
}

// Updated records that this start is the first one of a newly installed
// version: the page says so once.
func (s *Setup) Updated(tag string) {
	s.mu.Lock()
	s.justUpdated = tag
	s.mu.Unlock()
}

// updateDone answers an update action: the update part with its note for
// the page's own post (setupScript), else back to that part of the page.
func (s *Setup) updateDone(w http.ResponseWriter, r *http.Request, cfg *pairing.Config) {
	if r.Header.Get(pageFetch) == "" {
		http.Redirect(w, r, "/setup?update=1#update", http.StatusSeeOther)
		return
	}
	d := s.data(cfg)
	d.Update.Note, d.Update.NoteBad = s.takeNote()
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	if err := setupTmpl.ExecuteTemplate(w, "update", d); err != nil {
		slog.Warn("setup page", "err", err)
	}
}

// progress is how far a download is, for setupScript (GET /setup?progress=1).
func (s *Setup) progress(w http.ResponseWriter) {
	var p struct {
		Busy  bool  `json:"busy"`
		Done  int64 `json:"done"`
		Total int64 `json:"total"`
	}
	if s.Updates != nil {
		p.Done, p.Total, p.Busy = s.Updates.Progress()
	}
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(p)
}

// installedWhenQuit is what happens next with an update downloaded while
// the game runs.
func installedWhenQuit(tag string) string {
	return "SimSight " + tag + " is downloaded. Installed when you quit the game; the next start uses it."
}

// updateAction runs "update-check", "update-get" or "update-install", then
// shows that part of the page again with what happened.
func (s *Setup) updateAction(w http.ResponseWriter, r *http.Request, cfg *pairing.Config, action string) {
	u := s.Updates
	if u == nil {
		http.NotFound(w, r)
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 15*time.Minute)
	defer cancel()
	defer s.updateDone(w, r, cfg)

	install := func() {
		if s.links != nil {
			s.note(installedWhenQuit(u.Ready()), false)
			return
		}
		tag := u.Ready()
		if err := u.Install(ctx, false); err != nil {
			slog.Warn("update install failed", "err", err)
			s.note("The update was not installed: "+err.Error(), true)
			return
		}
		slog.Info("update installed", "tag", tag)
		s.note("SimSight "+tag+" is installed. Start the game to use it.", false)
	}

	switch action {
	case "update-install":
		if u.Ready() == "" {
			s.note("No update is downloaded.", true)
			return
		}
		install()
		return
	}
	rel, err := u.Check(ctx)
	if errors.Is(err, update.ErrNoRelease) {
		s.note("No SimSight release is published yet: nothing to update.", false)
		return
	}
	if err != nil {
		s.note("Could not check for updates: "+err.Error()+". Check the internet connection and try again.", true)
		return
	}
	s.mu.Lock()
	s.latest = rel.Tag
	s.mu.Unlock()
	if !update.Newer(u.Version, rel.Tag) {
		if u.Released() {
			s.note("SimSight is up to date ("+u.Version+").", false)
		} else {
			s.note("The latest release is "+rel.Tag+". This SimSight was built from the source code, so it is not updated from here.", false)
		}
		return
	}
	if action == "update-check" {
		s.note("SimSight "+rel.Tag+" is available.", false)
		return
	}
	if u.Ready() != rel.Tag {
		if err := u.Download(ctx, rel); err != nil {
			slog.Warn("update download failed", "err", err)
			s.note("The update was not downloaded: "+err.Error()+".", true)
			return
		}
	}
	install()
}

// How long the page waits for the game to save (asking every Setup.saveEvery).
const saveLimit = 3 * time.Minute

// saveAction asks the game to save in its current slot (SaveAndQuitRequest)
// and waits for the save to finish. The mod does not quit the game: the
// player does, once it is saved.
func (s *Setup) saveAction(w http.ResponseWriter, r *http.Request, cfg *pairing.Config) {
	if s.Game == nil || s.links == nil {
		http.NotFound(w, r)
		return
	}
	defer s.updateDone(w, r, cfg)
	ctx, cancel := context.WithTimeout(r.Context(), saveLimit)
	defer cancel()
	every := s.saveEvery
	if every == 0 {
		every = time.Second
	}
	cmd := &v1.ToGame{Command: &v1.ToGame_SaveAndQuit{SaveAndQuit: &v1.SaveAndQuitRequest{}}}
	var out *v1.CommandOutcome
	for {
		cctx, ccancel := context.WithTimeout(ctx, hub.CommandTimeout)
		out = s.Game(cctx, cmd)
		ccancel()
		if out.GetOk() || out.GetReason() != "saving" {
			break
		}
		select {
		case <-ctx.Done():
			s.note("The game is still saving. Wait until it has finished before you quit.", true)
			return
		case <-time.After(every):
		}
	}
	slog.Info("save from the setup page", "ok", out.GetOk(), "reason", out.GetReason())
	if out.GetOk() {
		text := "Saved. You can quit the game now."
		if s.Updates != nil && s.Updates.Ready() != "" {
			tag := s.Updates.Ready()
			text += " SimSight " + tag + " is installed as the game closes; the next start uses it."
		}
		s.note(text, false)
		return
	}
	s.note(saveProblem(out.GetReason()), true)
}

// saveProblem says why the game was not saved, and what to do.
func saveProblem(reason string) string {
	switch reason {
	case "not_in_game":
		return "No household is loaded, so there is nothing to save. You can quit the game now."
	case "save_locked":
		return "The game cannot save right now, for example while Sims travel. Try again in a moment, or save from the game menu."
	case "never_saved":
		return "This game has no save yet. Save it once from the game menu, with a name, then quit."
	case "not_connected", "timeout", "unknown_command":
		return "The game did not answer. Save from the game menu instead, then quit."
	}
	return "The game was not saved. Do not quit yet: save from the game menu and check it worked."
}

// channelAction saves which versions are offered (stable or testing).
func (s *Setup) channelAction(w http.ResponseWriter, r *http.Request, cfg *pairing.Config) {
	u := s.Updates
	if u == nil {
		http.NotFound(w, r)
		return
	}
	defer s.updateDone(w, r, cfg)
	channel := update.Channel(r.PostForm.Get("channel"))
	stored := channel
	if stored == update.Stable {
		stored = "" // the default is not written
	}
	cfg.UpdateChannel = stored
	if err := cfg.Save(s.dir); err != nil {
		s.note("Not saved: "+err.Error(), true)
		return
	}
	u.SetChannel(channel)
	s.mu.Lock()
	s.latest = ""
	s.mu.Unlock()
	if channel == update.Testing {
		s.note("Saved: testing versions are offered too. Check for updates to see the newest.", false)
	} else {
		s.note("Saved: only stable releases are offered. A testing version already installed stays until the next stable release.", false)
	}
}
