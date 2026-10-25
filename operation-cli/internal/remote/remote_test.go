package remote

import (
	"os/exec"
	"strings"
	"testing"
)

func TestQuoteRoundTrip(t *testing.T) {
	for _, s := range []string{"", "/home/dev-lxh", "a b'c;$(printf BAD)\n*", "中文路径"} {
		out, err := exec.Command("sh", "-c", "printf '%s' "+Quote(s)).Output()
		if err != nil || string(out) != s {
			t.Fatalf("shell quoting changed %q: %q, %v", s, out, err)
		}
	}
}

func TestRejectOptionInjection(t *testing.T) {
	for _, c := range []Config{{Host: "-oProxyCommand=bad", User: "dev", Port: 22}, {Host: "host", User: "dev;id", Port: 22}, {Host: "host", User: "dev", Port: 0}} {
		if c.Validate() == nil {
			t.Fatalf("accepted unsafe connection: %+v", c)
		}
	}
}

func TestRemoteSourcePathIsOneShellArgument(t *testing.T) {
	c := Config{Host: "example.com", User: "dev", Port: 22}
	source := c.Source("/tmp/a 'b;$(printf BAD)")
	quoted := strings.SplitN(source, ":", 2)[1]
	out, err := exec.Command("sh", "-c", "printf '%s' "+quoted).Output()
	if err != nil || string(out) != "/tmp/a 'b;$(printf BAD)/" {
		t.Fatalf("unsafe remote path: %q %v", out, err)
	}
}
