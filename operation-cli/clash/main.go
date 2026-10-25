// rk5b+_clash manages the user's ROCK 5B+ proxy through SSH, never a LAN controller.
package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"time"

	"gopkg.in/yaml.v3"
	"radxa-tools/internal/remote"
)

const maxConfig = 8 * 1024 * 1024

type response struct {
	OK     bool            `json:"ok"`
	Result json.RawMessage `json:"result"`
	Error  string          `json:"error"`
}

func call(ctx context.Context, c remote.Config, req map[string]any) (json.RawMessage, error) {
	data, err := json.Marshal(req)
	if err != nil {
		return nil, err
	}
	if len(data) > maxConfig {
		return nil, fmt.Errorf("配置请求超过 8 MiB")
	}
	cmd := c.Command(ctx, "sudo -n /usr/local/sbin/rk5b-clash-agent")
	cmd.Stdin = bytes.NewReader(data)
	cmd.Stderr = os.Stderr
	out, runErr := cmd.Output()
	var r response
	if err = json.Unmarshal(out, &r); err != nil {
		if runErr != nil {
			return nil, fmt.Errorf("SSH/板端管理程序不可用: %w", runErr)
		}
		return nil, fmt.Errorf("板端返回无法解析的响应")
	}
	if !r.OK {
		return nil, errors.New(r.Error)
	}
	if runErr != nil {
		return nil, runErr
	}
	return r.Result, nil
}

func readConfig(file string) ([]byte, error) {
	f, err := os.Open(file)
	if err != nil {
		return nil, err
	}
	defer f.Close()
	b, err := io.ReadAll(io.LimitReader(f, maxConfig+1))
	if err != nil {
		return nil, err
	}
	if len(b) > maxConfig {
		return nil, fmt.Errorf("配置文件超过 8 MiB")
	}
	return b, nil
}

// Read only the active profile. Never print URLs, source YAML or secrets.
func vergeProfile() (map[string]any, error) {
	home, _ := os.UserHomeDir()
	root := filepath.Join(home, "Library/Application Support/io.github.clash-verge-rev.clash-verge-rev")
	b, err := readConfig(filepath.Join(root, "profiles.yaml"))
	if err != nil {
		return nil, err
	}
	var index struct {
		Current string `yaml:"current"`
		Items   []struct {
			UID    string `yaml:"uid"`
			File   string `yaml:"file"`
			URL    string `yaml:"url"`
			Option struct {
				UserAgent string `yaml:"user_agent"`
			} `yaml:"option"`
		} `yaml:"items"`
	}
	if err = yaml.Unmarshal(b, &index); err != nil {
		return nil, fmt.Errorf("Clash Verge profile 索引解析失败")
	}
	for _, item := range index.Items {
		if item.UID != index.Current {
			continue
		}
		if item.File == "" || filepath.Base(item.File) != item.File {
			return nil, fmt.Errorf("活动配置文件名无效")
		}
		raw, err := readConfig(filepath.Join(root, "profiles", item.File))
		if err != nil {
			return nil, err
		}
		req := map[string]any{"action": "import", "source": string(raw)}
		if item.URL != "" {
			req["subscription"] = map[string]string{"url": item.URL, "user_agent": item.Option.UserAgent}
		}
		// Selection is optional: copy it only if this Mac's local controller responds.
		if runtime, err := readConfig(filepath.Join(root, "clash-verge.yaml")); err == nil {
			var config struct {
				Controller string `yaml:"external-controller"`
				Secret     string `yaml:"secret"`
			}
			if yaml.Unmarshal(runtime, &config) == nil && (strings.HasPrefix(config.Controller, "127.0.0.1:") || strings.HasPrefix(config.Controller, "localhost:")) {
				h := http.Client{Timeout: 2 * time.Second, Transport: &http.Transport{Proxy: nil}}
				r, _ := http.NewRequest("GET", "http://"+config.Controller+"/proxies", nil)
				r.Header.Set("Authorization", "Bearer "+config.Secret)
				if resp, err := h.Do(r); err == nil {
					var data struct {
						Proxies map[string]struct {
							Type string `json:"type"`
							Now  string `json:"now"`
						} `json:"proxies"`
					}
					if resp.StatusCode == 200 && json.NewDecoder(io.LimitReader(resp.Body, maxConfig)).Decode(&data) == nil {
						selected := map[string]string{}
						for name, p := range data.Proxies {
							if p.Type == "Selector" {
								selected[name] = p.Now
							}
						}
						req["selections"] = selected
					}
					resp.Body.Close()
				}
			}
		}
		return req, nil
	}
	return nil, fmt.Errorf("没有找到 Clash Verge 当前启用的配置")
}

func usage() {
	fmt.Fprint(os.Stderr, `用法：rk5b+_clash [连接参数] <命令> [参数]

  status                         查看状态（默认命令）
  start | stop | restart         启停服务；stop 同时关闭系统代理/TUN
  autostart on|off               开启/关闭开机自启动，不立即启停
  lan on|off                     允许/禁止家庭内网访问 7890 代理端口
  system-proxy on|off            板端 GNOME 与登录 shell 代理
  mode rule|global|direct        规则/全局/直连模式
  groups                         列出策略组、当前选择及成员
  nodes [--group 名称]           列出节点或指定组成员
  select --group 名称 --node 名称 选择节点/子策略组，重启后保持
  delay --node 名称              测试节点或策略组延迟
  import --from-verge            从本机当前 Clash Verge 订阅导入并保存更新地址
  import --file 配置.yaml        从本机 YAML 导入（清除之前的订阅更新地址）
  update                         从已保存订阅刷新，校验失败保留旧配置
  check                          通过板子本机代理检查外网
  tun on|off                     TUN 切换；开启后新建 SSH 验证，失败 90 秒自动回退

连接参数放在命令之前：--host --port --user --identity --json
默认：192.168.50.100:22，用户 dev-lxh，专用 SSH 密钥。
`)
}

func parseAction(args []string) (map[string]any, error) {
	if len(args) == 0 {
		return map[string]any{"action": "status"}, nil
	}
	action := args[0]
	rest := args[1:]
	req := map[string]any{"action": action}
	switch action {
	case "status", "start", "stop", "restart", "groups", "update", "check":
		if len(rest) != 0 {
			return nil, fmt.Errorf("%s 不接受额外参数", action)
		}
	case "autostart", "lan", "system-proxy", "tun":
		if len(rest) != 1 || (rest[0] != "on" && rest[0] != "off") {
			return nil, fmt.Errorf("%s 需要 on 或 off", action)
		}
		req["enabled"] = rest[0] == "on"
	case "mode":
		if len(rest) != 1 || (rest[0] != "rule" && rest[0] != "global" && rest[0] != "direct") {
			return nil, fmt.Errorf("mode 需要 rule/global/direct")
		}
		req["value"] = rest[0]
	case "nodes", "select", "delay":
		fs := flag.NewFlagSet(action, flag.ContinueOnError)
		group := fs.String("group", "", "策略组")
		node := fs.String("node", "", "节点/组成员")
		if err := fs.Parse(rest); err != nil {
			return nil, err
		}
		if fs.NArg() != 0 {
			return nil, fmt.Errorf("多余的位置参数")
		}
		if action == "select" && (*group == "" || *node == "") {
			return nil, fmt.Errorf("select 需要 --group 和 --node")
		}
		if action == "delay" && *node == "" {
			return nil, fmt.Errorf("delay 需要 --node")
		}
		req["group"] = *group
		req["node"] = *node
	case "import":
		fs := flag.NewFlagSet(action, flag.ContinueOnError)
		file := fs.String("file", "", "本机 YAML")
		verge := fs.Bool("from-verge", false, "本机当前订阅")
		if err := fs.Parse(rest); err != nil {
			return nil, err
		}
		if fs.NArg() != 0 || (*file == "") == !*verge {
			return nil, fmt.Errorf("请选择 --file 或 --from-verge，不能同时使用")
		}
		if *verge {
			return vergeProfile()
		}
		b, err := readConfig(*file)
		if err != nil {
			return nil, err
		}
		req["source"] = string(b)
	default:
		return nil, fmt.Errorf("未知命令 %q；使用 --help", action)
	}
	return req, nil
}

func run(ctx context.Context) error {
	var c remote.Config
	c.Flags(flag.CommandLine)
	jsonOutput := flag.Bool("json", false, "输出 JSON 结果")
	flag.Usage = usage
	flag.Parse()
	if err := c.Validate(); err != nil {
		return err
	}
	req, err := parseAction(flag.Args())
	if err != nil {
		return err
	}
	ctx, cancel := context.WithTimeout(ctx, 2*time.Minute)
	defer cancel()
	raw, err := call(ctx, c, req)
	if err != nil {
		return err
	}
	if req["action"] == "tun" && req["enabled"] == true {
		var result struct {
			Token string `json:"rollback_token"`
		}
		_ = json.Unmarshal(raw, &result)
		if result.Token != "" {
			fmt.Fprintln(os.Stderr, "TUN 已应用，正在通过全新 SSH 连接验证；未确认将在 90 秒后自动关闭……")
			raw, err = call(ctx, c, map[string]any{"action": "confirm-tun", "token": result.Token})
			if err != nil {
				return fmt.Errorf("新 SSH 验证失败，请等待自动回退: %w", err)
			}
		}
	}
	var pretty bytes.Buffer
	if err = json.Indent(&pretty, raw, "", "  "); err != nil {
		return err
	}
	if !*jsonOutput {
		fmt.Printf("开发板 %s:%d · %v\n", c.Host, c.Port, req["action"])
	}
	fmt.Println(pretty.String())
	return nil
}

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	if err := run(ctx); err != nil {
		fmt.Fprintln(os.Stderr, "操作失败：", err)
		os.Exit(1)
	}
}
