// Package vm ships the optional libvirt backend in the release binary.
// Ordinary queue commands and the daemon never load Python or libvirt.
package vm

import (
	"archive/zip"
	"embed"
	"fmt"
	"io"
	"os"
	"os/exec"
	"runtime"
	"strings"
)

//go:embed backend/*.py
var backend embed.FS

func pack(out io.Writer) error {
	z := zip.NewWriter(out)
	entries, err := backend.ReadDir("backend")
	if err != nil {
		return err
	}
	for _, entry := range entries {
		data, err := backend.ReadFile("backend/" + entry.Name())
		if err != nil {
			return err
		}
		w, err := z.Create(entry.Name())
		if err != nil {
			return err
		}
		if _, err = w.Write(data); err != nil {
			return err
		}
	}
	return z.Close()
}

func Run(args []string, in io.Reader, out, stderr io.Writer) error {
	python := "/usr/bin/python3"
	if runtime.GOOS != "linux" {
		python = "python3"
	}
	self, err := os.Executable()
	if err != nil {
		return err
	}
	// A private zipapp uses the OS Python bindings, independent of the caller's
	// working directory or virtualenv. No persistent scripts to keep in sync.
	f, err := os.CreateTemp("", "berth-vm-*.pyz")
	if err != nil {
		return err
	}
	defer f.Close()
	path := f.Name()
	if runtime.GOOS == "linux" {
		// Workers can be forcibly cancelled. Unlink before writing and let
		// Python reopen the inherited descriptor through procfs.
		if err := os.Remove(path); err != nil {
			return err
		}
		path = "/proc/self/fd/3"
	} else {
		defer os.Remove(path)
	}
	if err := pack(f); err != nil {
		return err
	}
	cmd := exec.Command(python, append([]string{"-I", "-B", path, self}, args...)...)
	if runtime.GOOS == "linux" {
		cmd.ExtraFiles = []*os.File{f}
	}
	cmd.Stdin, cmd.Stdout, cmd.Stderr = in, out, stderr
	if err := cmd.Run(); err != nil {
		if _, ok := err.(*exec.ExitError); ok {
			return err
		}
		return fmt.Errorf("VM and host commands require Python 3: %w", err)
	}
	return nil
}

func Main(args []string) int {
	err := Run(args, os.Stdin, os.Stdout, os.Stderr)
	if err == nil {
		return 0
	}
	if e, ok := err.(*exec.ExitError); ok && e.ExitCode() >= 0 {
		return e.ExitCode()
	}
	fmt.Fprintln(os.Stderr, "berth:", err)
	return 125
}

func HostFlag(arg string) bool { return arg == "--host" || strings.HasPrefix(arg, "--host=") }
