// Test-only adapters: exercise current Python policy + Go manifest import.
// Production APFS code and policy remain unchanged.
package main

import (
    "encoding/json"
    "fmt"
    "os"
    "os/exec"
    "path/filepath"
    "github.com/deploymenttheory/go-apfs-v2/pkg/apfswrite"
)

func fixturePolicyManifest(root *apfswrite.Entry, directory string, persona, setup bool) string {
    extracted := filepath.Join(directory, "extracted")
    must(true, os.MkdirAll(extracted, 0700))
    metadata := map[string]any{}
    var walk func(*apfswrite.Entry, string)
    walk = func(parent *apfswrite.Entry, prefix string) {
        for _, entry := range parent.Children {
            relative := filepath.Join(prefix, entry.Name)
            mode := uint32(entry.Mode.Perm()) | 0100000
            if entry.Mode.IsDir() { mode = uint32(entry.Mode.Perm()) | 0040000 }
            if entry.Mode&os.ModeSymlink != 0 { mode = uint32(entry.Mode.Perm()) | 0120000 }
            metadata[filepath.ToSlash(relative)] = map[string]any{"exists":true, "mode":mode, "uid":entry.UID, "gid":entry.GID}
            path := filepath.Join(extracted, relative)
            if entry.Mode.IsDir() {
                must(true, os.MkdirAll(path, 0700))
                walk(entry, relative)
            } else {
                must(true, os.MkdirAll(filepath.Dir(path), 0700))
                must(true, os.WriteFile(path, entryData(entry), 0600))
            }
        }
    }
    walk(root, "")
    encoded := must(json.Marshal(metadata))
    input := filepath.Join(directory, "metadata.json")
    must(true, os.WriteFile(input, encoded, 0600))
    output := filepath.Join(directory, "policy")
    python := `import json,sys
from pathlib import Path
from project.firmware.data_policy import stage
stage(Path(sys.argv[1]),json.loads(Path(sys.argv[2]).read_text()),'',Path(sys.argv[3]),persona=sys.argv[4]=='true',setup_complete=sys.argv[5]=='true')`
    command := exec.Command("python3", "-c", python, extracted, input, output, fmt.Sprint(persona), fmt.Sprint(setup))
    tools := must(filepath.Abs(".."))
    command.Env = append(os.Environ(), "PYTHONPATH="+tools)
    if result, err := command.CombinedOutput(); err != nil { panic(fmt.Sprintf("current policy fixture: %v: %s",err,result)) }
    return filepath.Join(output, "manifest.json")
}

func seedInitialPersona(root *apfswrite.Entry, count *stats) bool {
    directory := must(os.MkdirTemp("", "sagit-policy-fixture-"))
    defer os.RemoveAll(directory)
    before := *count
    addDataOverlay(root, fixturePolicyManifest(root,directory,true,false), count)
    return *count != before
}

func seedSetupCompletion(root *apfswrite.Entry, count *stats) {
    directory := must(os.MkdirTemp("", "sagit-policy-fixture-"))
    defer os.RemoveAll(directory)
    addDataOverlay(root, fixturePolicyManifest(root,directory,false,true), count)
}
