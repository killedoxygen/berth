package skills

import (
	"os"
	"path/filepath"
	"testing"
)

func TestManagedLifecycle(t *testing.T) {
	root := filepath.Join(t.TempDir(), ".agents", "skills")
	apply := func(remove, dry bool) {
		t.Helper()
		if err := Apply(root, nil, remove, dry, func(string, ...any) {}); err != nil {
			t.Fatal(err)
		}
	}
	apply(false, true)
	if _, err := os.Stat(root); !os.IsNotExist(err) {
		t.Fatal("dry run wrote files")
	}
	apply(false, false)
	list, err := List(root, nil)
	if err != nil || len(list) < 5 {
		t.Fatal(err, list)
	}
	for _, s := range list {
		if s.State != "installed" || s.Description == "" {
			t.Fatal(s)
		}
	}
	write := func(path, text string) {
		if err := os.WriteFile(path, []byte(text), 0600); err != nil {
			t.Fatal(err)
		}
	}
	write(list[0].Path, "local changes")
	write(list[1].Path, "old")
	write(list[1].marker(), checksum([]byte("old")))
	extra := filepath.Join(filepath.Dir(list[2].Path), "extra.md")
	write(extra, "preserve")
	apply(false, false)
	after, _ := List(root, nil)
	if after[0].State != "modified" || after[1].State != "installed" {
		t.Fatal(after)
	}
	apply(true, false)
	for _, p := range []string{extra, list[0].Path} {
		if _, err := os.Stat(p); err != nil {
			t.Fatal(err)
		}
	}
	if _, err := os.Stat(list[1].Path); !os.IsNotExist(err) {
		t.Fatal("managed file retained")
	}
}

func TestUnmanagedSkillsAndSymlinks(t *testing.T) {
	root := t.TempDir()
	dest := t.TempDir()
	if err := os.Symlink(dest, filepath.Join(root, "create-vm")); err != nil {
		t.Fatal(err)
	}
	if err := os.Mkdir(filepath.Join(root, "distribute-work"), 0700); err != nil {
		t.Fatal(err)
	}
	if err := Apply(root, nil, false, false, func(string, ...any) {}); err != nil {
		t.Fatal(err)
	}
	for _, d := range []string{dest, filepath.Join(root, "distribute-work")} {
		e, err := os.ReadDir(d)
		if err != nil || len(e) > 0 {
			t.Fatal(err, e)
		}
	}
	if _, err := List(root, []string{"../other"}); err == nil {
		t.Fatal("unknown name accepted")
	}
}
