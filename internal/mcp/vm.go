package mcp

import (
	"bytes"
	"encoding/json"
	"fmt"
	"strconv"
	"strings"

	"github.com/killedoxygen/berth/internal/vm"
)

func enum(values ...string) map[string]any { return map[string]any{"type": "string", "enum": values} }
func integer(desc string) map[string]any {
	return map[string]any{"type": "integer", "description": desc}
}
func boolean(desc string) map[string]any {
	return map[string]any{"type": "boolean", "description": desc}
}

// Explicit tools keep the destructive flags visible in the schema. The CLI
// remains the sole implementation of validation, admission and ownership.
func vmTools() []tool {
	host := str("Registered SSH alias or local (default). Use auto only for create.")
	name := str("Exact Berth VM name")
	confirm := boolean("Explicitly confirm replacement or permanent deletion")
	return []tool{
		{"berth_vm_doctor", "Check prerequisites and storage. Setup initializes per-user directories once, without installing packages.", obj(map[string]any{"host": host, "setup": boolean("Initialize directories before checking"), "gpu": str("Check this pre-reserved VFIO device with doctor")})},
		{"berth_vm_status", "Inspect a VM, its snapshots and reservation, or list all managed guests.", obj(map[string]any{"host": host, "name": name})},
		{"berth_vm_create", "Create a persistent copy-on-write guest. Boot is queued independently of this session. Check status before sending input.", obj(map[string]any{
			"host": host, "name": name, "image": str("Image family or NAME@VERSION"), "image_sha256": str("Require this digest"), "ram": str("Guest RAM, e.g. 6G"), "cpus": integer("vCPUs"), "disk": str("Expected disk growth"), "network": str("offline (default), nat, network:NAME or bridge:NAME"), "gpu": str("Pre-reserved VFIO PCI address"), "define_only": boolean("Leave guest stopped"),
		}, "name", "image")},
		{"berth_vm_install", "Boot an OS installer ISO on a new blank disk. Complete setup via the GUI, then stop, eject and capture the guest.", obj(map[string]any{
			"host": host, "name": name, "os": enum("linux", "windows"), "iso": str("Installer ISO on the guest host"), "drivers": str("Drivers ISO"), "answer": str("Unattended configuration ISO"), "size": str("Virtual disk size"),
			"ram": str("Guest RAM"), "cpus": integer("vCPUs"), "disk": str("Expected disk growth"), "network": str("Default offline"), "gpu": str("Reserved GPU PCI address"), "define_only": boolean("Leave guest stopped"),
		}, "name", "os", "iso")},
		{"berth_vm_lifecycle", "Control a managed VM. Stop before snapshots, restore or destroy. Restore, drop-snapshot and destroy require yes.", obj(map[string]any{
			"host": host, "name": name, "action": enum("start", "stop", "eject", "pause", "resume", "reboot", "snapshot", "restore", "drop-snapshot", "destroy"),
			"snapshot": str("Snapshot name"), "yes": confirm, "snapshots": boolean("Include snapshots in destroy"), "force": boolean("Hard power-off on stop, risking data loss"),
		}, "action", "name")},
		{"berth_vm_image", "Manage immutable base images. Use target for push/pull. Paths belong to the selected host. Remove needs a version and yes.", obj(map[string]any{
			"host": host, "action": enum("list", "show", "verify", "build", "import", "capture", "remove", "prune", "push", "pull"),
			"ref": str("Image NAME or NAME@VERSION"), "path": str("Input disk for import"), "recipe": str("Pinned JSON build recipe"), "os": enum("windows", "linux"),
			"format": enum("raw", "qcow2"), "firmware": enum("bios", "uefi", "uefi-secure"), "sha256": str("Expected SHA-256"), "link": boolean("Hard-link a read-only qcow2"),
			"machine": str("Stopped guest for capture"), "target": str("Registered host alias for replication"), "yes": confirm, "apply": boolean("Prune cached downloads after preview"),
		}, "action")},
		{"berth_vm_gui", "Observe virtual screen 0 or send input then observe. Returns PNG and frame token. Use native zero-based pixels. Type printable US ASCII only. Never put passwords in MCP arguments.", obj(map[string]any{
			"host": host, "name": name, "action": enum("shot", "key", "type", "move", "click", "drag", "scroll"), "x": integer("Horizontal pixel"), "y": integer("Vertical pixel"), "to_x": integer("Drag destination X"), "to_y": integer("Drag destination Y"),
			"button": enum("left", "right", "middle"), "double": boolean("Double click"), "direction": enum("up", "down"), "count": integer("Wheel steps, 1–30"),
			"key": str("Shortcut such as win+r, ctrl+a, enter"), "text": str("Non-sensitive printable text"), "delay": integer("Milliseconds before capture"), "if_frame": str("Reject input if the previous frame changed"),
		}, "name", "action")},
		{"berth_host", "List registered SSH hosts, check one or preview placement. Register hosts through the local CLI.", obj(map[string]any{
			"action": enum("list", "check", "choose"), "name": str("Alias for check"), "memory": str("Total memory including VM overhead"), "cpus": integer("CPU count"), "disk": str("Disk budget"), "gpus": integer("GPU count"), "image": str("Require VM image"),
		}, "action")},
	}
}

func vmArgs(t tool, raw json.RawMessage) ([]string, string, error) {
	var p map[string]any
	if len(raw) > 0 {
		if err := json.Unmarshal(raw, &p); err != nil {
			return nil, "", err
		}
	}
	props := t.InputSchema["properties"].(map[string]any)
	for k, v := range p {
		schema, ok := props[k].(map[string]any)
		if !ok {
			return nil, "", fmt.Errorf("unknown argument %q", k)
		}
		switch schema["type"] {
		case "integer":
			n, ok := v.(float64)
			if !ok || float64(int(n)) != n {
				return nil, "", fmt.Errorf("%s must be an integer", k)
			}
			p[k] = strconv.Itoa(int(n))
		case "string":
			s, ok := v.(string)
			if !ok || s == "" || strings.ContainsRune(s, 0) {
				return nil, "", fmt.Errorf("invalid %s", k)
			}
			if values, ok := schema["enum"].([]string); ok {
				found := false
				for _, option := range values {
					if s == option {
						found = true
					}
				}
				if !found {
					return nil, "", fmt.Errorf("invalid %s", k)
				}
			}
		case "boolean":
			if _, ok := v.(bool); !ok {
				return nil, "", fmt.Errorf("%s must be boolean", k)
			}
		}
	}
	required, _ := t.InputSchema["required"].([]string)
	for _, k := range required {
		if p[k] == nil {
			return nil, "", fmt.Errorf("missing %s", k)
		}
	}
	var args []string
	var input string
	take := func(k string) string { s, _ := p[k].(string); delete(p, k); return s }
	if h := take("host"); h != "" && h != "local" {
		args = append(args, "--host", h)
	}
	op := take("action")
	var invalid error
	positional := func(keys ...string) {
		for _, k := range keys {
			v := take(k)
			if v == "" || strings.HasPrefix(v, "-") {
				invalid = fmt.Errorf("missing or invalid %s", k)
			}
			args = append(args, v)
		}
	}
	flag := func(k string) {
		if p[k] == true {
			args = append(args, "--"+strings.ReplaceAll(k, "_", "-"))
		}
		delete(p, k)
	}
	option := func(keys ...string) {
		for _, k := range keys {
			if s := take(k); s != "" {
				args = append(args, "--"+strings.ReplaceAll(k, "_", "-")+"="+s)
			}
		}
	}
	if t.Name != "berth_host" {
		args = append(args, "vm")
	}
	switch t.Name {
	case "berth_host":
		args = append(args, "host", op)
		if op == "check" {
			positional("name")
		}
		if op == "choose" {
			option("memory", "cpus", "gpus", "disk", "image")
		}
	case "berth_vm_status":
		args = append(args, "status")
		if p["name"] != nil {
			positional("name")
		}
	case "berth_vm_doctor":
		if p["setup"] == true {
			args = append(args, "setup")
		} else {
			args = append(args, "doctor")
			option("gpu")
		}
		delete(p, "setup")
	case "berth_vm_create":
		args = append(args, "create")
		positional("name")
		option("image", "image_sha256", "cpus", "ram", "disk", "network", "gpu")
		flag("define_only")
	case "berth_vm_install":
		args = append(args, "install")
		positional("name")
		option("os", "iso", "drivers", "answer", "size", "cpus", "ram", "disk", "network", "gpu")
		flag("define_only")
	case "berth_vm_lifecycle":
		args = append(args, op)
		positional("name")
		switch op {
		case "stop":
			flag("force")
		case "snapshot", "restore", "drop-snapshot":
			positional("snapshot")
			if op != "snapshot" {
				flag("yes")
			}
		case "destroy":
			flag("yes")
			flag("snapshots")
		}
	case "berth_vm_image":
		args = append(args, "image", op)
		if op != "list" && op != "prune" {
			positional("ref")
		}
		switch op {
		case "import":
			positional("path")
			option("os", "format", "firmware", "sha256")
			flag("link")
		case "capture":
			args = append(args, "--from")
			positional("machine")
		case "build":
			option("recipe")
		case "remove":
			flag("yes")
		case "prune":
			flag("apply")
		case "push", "pull":
			positional("target")
		}
	case "berth_vm_gui":
		args = append(args, "gui")
		positional("name")
		args = append(args, op)
		switch op {
		case "move", "click", "drag", "scroll":
			positional("x", "y")
			switch op {
			case "click":
				option("button")
				flag("double")
			case "drag":
				positional("to_x", "to_y")
			case "scroll":
				positional("direction")
				if p["count"] != nil {
					positional("count")
				}
			}
		case "key":
			positional("key")
		case "type":
			input = take("text")
			if input == "" {
				return nil, "", fmt.Errorf("missing text")
			}
			args = append(args, "--stdin")
		}
		option("delay")
		if op != "shot" {
			option("if_frame")
		}
		args = append(args, "--inline")
	}
	if invalid != nil {
		return nil, "", invalid
	}
	for k := range p {
		return nil, "", fmt.Errorf("unexpected %s for %s", k, op)
	}
	return args, input, nil
}

func vmCall(t tool, raw json.RawMessage) (string, any, error) {
	args, input, err := vmArgs(t, raw)
	if err != nil {
		return "", nil, err
	}
	var out, stderr bytes.Buffer
	if err := vm.Run(args, strings.NewReader(input), &out, &stderr); err != nil {
		msg := strings.TrimSpace(stderr.String())
		if msg == "" {
			msg = strings.TrimSpace(out.String())
		}
		return "", nil, fmt.Errorf("%w: %s", err, msg)
	}
	var data map[string]any
	decoder := json.NewDecoder(&out)
	decoder.UseNumber()
	if err := decoder.Decode(&data); err != nil {
		return "", nil, err
	}
	return "berth", data, nil
}
