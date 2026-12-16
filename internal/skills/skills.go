// Package skills installs Berth's embedded, version-matched agent guidance.
package skills

import (
	"crypto/sha256"
	"embed"
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"strings"
)

//go:embed bundle/*/SKILL.md
var files embed.FS

type Skill struct {
	Name        string `json:"name"`
	Description string `json:"description"`
	Path        string `json:"path"`
	State       string `json:"state"`
	content     []byte
}

func Root(system bool) (string, error) {
	home, err := os.UserHomeDir()
	if system {
		home, err = "/etc/skel", nil
	}
	if err != nil {
		return "", err
	}
	return filepath.Join(home, ".agents", "skills"), nil
}

func checksum(b []byte) string { return fmt.Sprintf("%x\n", sha256.Sum256(b)) }

func (s Skill) marker() string { return filepath.Join(filepath.Dir(s.Path), ".berth.sha256") }
func (s Skill) Text() string   { return string(s.content) }

func (s Skill) state() (string, error) {
	dir, err := os.Lstat(filepath.Dir(s.Path))
	if errors.Is(err, fs.ErrNotExist) {
		return "missing", nil
	}
	if err != nil {
		return "", err
	}
	if !dir.IsDir() {
		return "unmanaged", nil
	}
	for _, path := range []string{s.Path, s.marker()} {
		st, err := os.Lstat(path)
		if errors.Is(err, fs.ErrNotExist) {
			return "unmanaged", nil
		}
		if err != nil {
			return "", err
		}
		if !st.Mode().IsRegular() {
			return "unmanaged", nil
		}
	}
	b, err := os.ReadFile(s.Path)
	if err != nil {
		return "", err
	}
	stamp, err := os.ReadFile(s.marker())
	if err != nil {
		return "", err
	}
	if checksum(b) != string(stamp) {
		return "modified", nil
	}
	if string(b) != string(s.content) {
		return "outdated", nil
	}
	return "installed", nil
}

func List(root string, names []string) ([]Skill, error) {
	entries, err := files.ReadDir("bundle")
	if err != nil {
		return nil, err
	}
	wanted := map[string]bool{}
	for _, n := range names {
		wanted[n] = true
	}
	var result []Skill
	for _, entry := range entries {
		n := entry.Name()
		if len(names) > 0 && !wanted[n] {
			continue
		}
		delete(wanted, n)
		b, err := files.ReadFile("bundle/" + n + "/SKILL.md")
		if err != nil {
			return nil, err
		}
		s := Skill{Name: n, Path: filepath.Join(root, n, "SKILL.md"), content: b}
		for _, line := range strings.Split(string(b), "\n") {
			if text, ok := strings.CutPrefix(line, "description: "); ok {
				s.Description = text
				break
			}
		}
		s.State, err = s.state()
		if err != nil {
			return nil, err
		}
		result = append(result, s)
	}
	for n := range wanted {
		return nil, fmt.Errorf("unknown Berth skill %q", n)
	}
	return result, nil
}

func atomicWrite(path string, b []byte) error {
	f, err := os.CreateTemp(filepath.Dir(path), ".tmp-")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	if _, err = f.Write(b); err == nil {
		err = f.Chmod(0644)
	}
	if closeErr := f.Close(); err == nil {
		err = closeErr
	}
	if err != nil {
		return err
	}
	return os.Rename(f.Name(), path)
}

// Apply owns only directories it created. A local edit or collision always wins,
// including on uninstall. Never recursively remove a skill directory.
func Apply(root string, names []string, remove, dry bool, report func(string, ...any)) error {
	list, err := List(root, names)
	if err != nil {
		return err
	}
	for _, s := range list {
		switch s.State {
		case "modified", "unmanaged":
			report("preserve %s (%s)", s.Path, s.State)
			continue
		case "missing":
			if remove {
				continue
			}
		case "installed":
			if !remove {
				continue
			}
		}
		dir := filepath.Dir(s.Path)
		if remove {
			report("remove %s", s.Path)
			if dry {
				continue
			}
			if err := os.Remove(s.Path); err != nil {
				return err
			}
			if err := os.Remove(s.marker()); err != nil {
				return err
			}
			_ = os.Remove(dir)
			continue
		}
		report("install %s", s.Path)
		if dry {
			continue
		}
		if s.State == "missing" {
			if err := os.MkdirAll(root, 0755); err != nil {
				return err
			}
			if err := os.Mkdir(dir, 0755); err != nil {
				return err
			}
		}
		if err := atomicWrite(s.Path, s.content); err != nil {
			return err
		}
		if err := atomicWrite(s.marker(), []byte(checksum(s.content))); err != nil {
			return err
		}
	}
	return nil
}
