package mcp

import (
	"encoding/json"
	"slices"
	"testing"
)

func TestVMRequests(t *testing.T) {
	tools := map[string]tool{}
	for _, v := range vmTools() {
		tools[v.Name] = v
	}
	tests := []struct {
		name, request string
		expected      []string
		stdin         string
	}{
		{"berth_vm_gui", `{"host":"desk","name":"clone","action":"type","text":"hello world"}`, []string{"--host", "desk", "vm", "gui", "clone", "type", "--stdin", "--inline"}, "hello world"},
		{"berth_vm_gui", `{"name":"clone","action":"click","x":0,"y":12,"double":true,"if_frame":"abc"}`, []string{"vm", "gui", "clone", "click", "0", "12", "--double", "--if-frame=abc", "--inline"}, ""},
		{"berth_vm_image", `{"action":"capture","machine":"guest","ref":"clean@1"}`, []string{"vm", "image", "capture", "clean@1", "--from", "guest"}, ""},
		{"berth_vm_lifecycle", `{"action":"destroy","name":"x","yes":true,"snapshots":true}`, []string{"vm", "destroy", "x", "--yes", "--snapshots"}, ""},
		{"berth_vm_lifecycle", `{"action":"stop","name":"x","yes":true}`, nil, ""},
		{"berth_vm_lifecycle", `{"action":"destroy","name":"--yes"}`, nil, ""},
		{"berth_vm_gui", `{"action":"click","name":"x","x":2.5,"y":2}`, nil, ""},
		{"berth_vm_gui", `{"action":"click","name":"x","x":2}`, nil, ""},
		{"berth_vm_image", `{"action":"list","unexpected":true}`, nil, ""},
	}
	for _, test := range tests {
		args, in, err := vmArgs(tools[test.name], json.RawMessage(test.request))
		if (err != nil) != (test.expected == nil) || !slices.Equal(args, test.expected) || in != test.stdin {
			t.Errorf("%s: %v %q %v", test.request, args, in, err)
		}
	}
}
