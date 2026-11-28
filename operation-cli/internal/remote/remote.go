// Package remote shares SSH connection settings between the command line tools.
package remote

import (
	"context"
	"flag"
	"fmt"
	"io"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
)

type Config struct {
	Host, User, Identity string
	Port                 int
}

func (c *Config) Flags(fs *flag.FlagSet) {
	home, _ := os.UserHomeDir()
	key := filepath.Join(home, ".ssh", "id_ed25519_rock5bplus")
	if _, err := os.Stat(key); err != nil {
		key = ""
	}
	fs.StringVar(&c.Host, "host", "192.168.50.100", "服务器 IP 或 SSH 主机别名")
	fs.IntVar(&c.Port, "port", 22, "SSH/SFTP 服务端口")
	fs.StringVar(&c.User, "user", "dev-lxh", "SSH 用户")
	fs.StringVar(&c.Identity, "identity", key, "SSH 私钥路径；空值使用 SSH 默认配置/agent")
}

func (c Config) Validate() error {
	if c.Port < 1 || c.Port > 65535 {
		return fmt.Errorf("端口必须为 1..65535")
	}
	if !regexp.MustCompile(`^[a-zA-Z0-9_][a-zA-Z0-9_.-]*$`).MatchString(c.User) {
		return fmt.Errorf("用户名格式不正确")
	}
	if c.Host == "" || strings.HasPrefix(c.Host, "-") || !regexp.MustCompile(`^[a-zA-Z0-9_.:%-]+$`).MatchString(c.Host) {
		return fmt.Errorf("主机名格式不正确（IPv6 不加方括号）")
	}
	if c.Identity != "" {
		if _, err := os.Stat(c.Identity); err != nil {
			return fmt.Errorf("私钥不可用: %w", err)
		}
	}
	return nil
}

// Quote always produces one POSIX shell word, including paths containing quotes/spaces.
func Quote(s string) string { return "'" + strings.ReplaceAll(s, "'", "'\"'\"'") + "'" }

func (c Config) Options() []string {
	a := []string{"-p", strconv.Itoa(c.Port), "-o", "BatchMode=yes", "-o", "ConnectTimeout=10", "-o", "ServerAliveInterval=15", "-o", "ServerAliveCountMax=3", "-o", "Compression=no", "-o", "StrictHostKeyChecking=yes"}
	// Reuse the already trusted board host key when connecting to its fixed IP.
	if c.Host == "192.168.50.100" {
		a = append(a, "-o", "HostKeyAlias=rock5bplus.local")
	}
	if c.Identity != "" {
		a = append(a, "-i", c.Identity, "-o", "IdentitiesOnly=yes")
	}
	return a
}

func (c Config) Command(ctx context.Context, script string) *exec.Cmd {
	a := append(c.Options(), "-l", c.User, "--", c.Host, script)
	return exec.CommandContext(ctx, "ssh", a...)
}

// CommandInput is Command with bytes streamed to stdin.  It is used for JSON
// RPC and for bootstrapping small runner packages without opening a shell
// interpolation path.
func (c Config) CommandInput(ctx context.Context, script string, stdin io.Reader) *exec.Cmd {
	cmd := c.Command(ctx, script)
	cmd.Stdin = stdin
	return cmd
}

// SFTPCommand uses batch stdin; paths inside it use SFTP syntax, not shell syntax.
func (c Config) SFTPCommand(ctx context.Context) *exec.Cmd {
	a := c.Options()
	a[0] = "-P" // ssh uses -p, sftp uses -P for the port.
	a = append(a, "-o", "User="+c.User, "-b", "-", "--", c.Host)
	return exec.CommandContext(ctx, "sftp", a...)
}

func (c Config) RsyncShell() string {
	a := []string{"ssh"}
	for _, s := range c.Options() {
		a = append(a, Quote(s))
	}
	return strings.Join(a, " ")
}

func (c Config) Source(path string) string {
	host := c.Host
	if net.ParseIP(strings.Split(host, "%")[0]) != nil && strings.Contains(host, ":") {
		host = "[" + host + "]"
	}
	return c.User + "@" + host + ":" + Quote(strings.TrimRight(path, "/")+"/")
}

func DefaultDestination() string {
	exe, err := os.Executable()
	if err != nil {
		return ""
	}
	exe, _ = filepath.EvalSymlinks(exe)
	for dir := filepath.Dir(exe); dir != filepath.Dir(dir); dir = filepath.Dir(dir) {
		if filepath.Base(dir) == "operation-cli" {
			return filepath.Join(filepath.Dir(dir), "backup", "data")
		}
	}
	return ""
}
