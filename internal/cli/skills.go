package cli

import (
	"fmt"
	"os"

	"github.com/killedoxygen/berth/internal/skills"
)

func cmdSkills(args []string) int {
	if len(args) == 0 {
		args = []string{"list"}
	}
	if args[0] == "--help" || args[0] == "-h" {
		fmt.Println("Usage: berth skills list [--json] | show NAME | install [--dry-run] [NAME...] | remove [--dry-run] [NAME...]")
		return 0
	}
	root, err := skills.Root(false)
	if err != nil {
		return fail(err)
	}
	switch args[0] {
	case "list", "show":
		fs := newFlags("skills "+args[0], "[--json] [NAME...]")
		asJSON := fs.Bool("json", false, "machine-readable list")
		if ok, code := parse(fs, args[1:]); !ok {
			return code
		}
		if args[0] == "show" && fs.NArg() != 1 {
			return fail(fmt.Errorf("use berth skills show NAME"))
		}
		list, err := skills.List(root, fs.Args())
		if err != nil {
			return fail(err)
		}
		if args[0] == "show" {
			fmt.Print(list[0].Text())
			return 0
		}
		if *asJSON {
			printJSON(list)
			return 0
		}
		for _, s := range list {
			fmt.Printf("%-21s %-10s %s\n", s.Name, s.State, s.Description)
		}
	case "install", "remove":
		fs := newFlags("skills "+args[0], "[--dry-run] [NAME...]")
		dry := fs.Bool("dry-run", false, "preview changes")
		if ok, code := parse(fs, args[1:]); !ok {
			return code
		}
		report := func(format string, values ...any) {
			if *dry {
				format = "(dry run) " + format
			}
			fmt.Fprintf(os.Stdout, format+"\n", values...)
		}
		if err := skills.Apply(root, fs.Args(), args[0] == "remove", *dry, report); err != nil {
			return fail(err)
		}
	default:
		return fail(fmt.Errorf("unknown command: berth skills %s", args[0]))
	}
	return 0
}
