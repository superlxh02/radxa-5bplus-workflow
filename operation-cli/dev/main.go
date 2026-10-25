// dev embeds the Python client and board worker in the usual native CLI binary.
package main

import (
	_ "embed"
	"encoding/base64"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"syscall"
)

//go:embed client.py
var client string

//go:embed agent.py
var agent []byte

//go:embed rkdev_common.py
var common []byte

func main() {
	python, err := exec.LookPath("python3")
	if err != nil {
		fmt.Fprintln(os.Stderr, "rk5b+_dev 需要本机 Python 3:", err)
		os.Exit(1)
	}
	exe, _ := os.Executable()
	exe, _ = filepath.EvalSymlinks(exe)
	root := filepath.Dir(exe)
	for dir := root; dir != filepath.Dir(dir); dir = filepath.Dir(dir) {
		if filepath.Base(dir) == "operation-cli" {
			root = filepath.Dir(dir)
			break
		}
	}
	env := append(os.Environ(),
		"RKDEV_AGENT_B64="+base64.StdEncoding.EncodeToString(agent),
		"RKDEV_COMMON_B64="+base64.StdEncoding.EncodeToString(common),
		"RKDEV_REPO_ROOT="+root)
	args := append([]string{python, "-c", client}, os.Args[1:]...)
	if err := syscall.Exec(python, args, env); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
