package vm

import (
	"bytes"
	"os/exec"
	"runtime"
	"strings"
	"testing"
)

func TestEmbeddedBackend(t *testing.T) {
	python := "/usr/bin/python3"
	if runtime.GOOS != "linux" {
		python = "python3"
	}
	if _, err := exec.LookPath(python); err != nil {
		t.Skip("Python not installed")
	}
	t.Setenv("XDG_CONFIG_HOME", t.TempDir())
	t.Setenv("TMPDIR", t.TempDir())
	for _, tc := range []struct {
		args []string
		want string
	}{
		{[]string{"vm", "--help"}, "snapshot"},
		{[]string{"vm", "image", "--help"}, "capture"},
		{[]string{"host", "list"}, `{"hosts": {}}`},
	} {
		var out, stderr bytes.Buffer
		if err := Run(tc.args, nil, &out, &stderr); err != nil || !strings.Contains(out.String(), tc.want) {
			t.Fatalf("%v: %v, out=%s stderr=%s", tc.args, err, &out, &stderr)
		}
	}
}
