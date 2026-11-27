package manage

import (
	"bytes"
	"context"
	"encoding/binary"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"regexp"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"

	"golang.org/x/crypto/ssh"
	"golang.org/x/crypto/ssh/knownhosts"
)

type Config struct{ DockerSocket, SSHHost, SSHUser, SSHKey, KnownHosts string }
type Service struct {
	cfg         Config
	docker      *http.Client
	version     string
	versionOnce sync.Once
	refresh     sync.Mutex
	stats       map[string]cpuCounter
	mu          sync.Mutex
	cacheAt     time.Time
	containers  any
	proxyAt     time.Time
	proxy       any
}

func New(c Config) *Service {
	s := &Service{cfg: c, version: "v1.44", stats: make(map[string]cpuCounter)}
	s.docker = &http.Client{Timeout: 15 * time.Second, Transport: &http.Transport{DialContext: func(ctx context.Context, _, _ string) (net.Conn, error) {
		return (&net.Dialer{Timeout: 3 * time.Second}).DialContext(ctx, "unix", c.DockerSocket)
	}, MaxIdleConns: 8, MaxIdleConnsPerHost: 8, IdleConnTimeout: 60 * time.Second}}
	return s
}
func write(w http.ResponseWriter, status int, v any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(v)
}
func fail(w http.ResponseWriter, e error) { write(w, 400, map[string]any{"error": e.Error()}) }
func decode(w http.ResponseWriter, r *http.Request, v any) bool {
	if e := json.NewDecoder(http.MaxBytesReader(w, r.Body, 1<<20)).Decode(v); e != nil {
		fail(w, errors.New("请求格式错误"))
		return false
	}
	return true
}
func (s *Service) Register(m *http.ServeMux) {
	s.registerDockerExtended(m)
	s.registerProxyProfiles(m)
	m.HandleFunc("GET /api/v1/docker/containers", s.listContainers)
	m.HandleFunc("POST /api/v1/docker/containers/{id}/{action}", s.containerAction)
	m.HandleFunc("GET /api/v1/docker/containers/{id}/logs", s.logs)
	m.HandleFunc("GET /api/v1/docker/images", s.images)
	m.HandleFunc("POST /api/v1/docker/images/pull", s.pullImage)
	m.HandleFunc("DELETE /api/v1/docker/images/{id}", s.removeImage)
	m.HandleFunc("GET /api/v1/proxy", s.proxyStatus)
	m.HandleFunc("GET /api/v1/proxy/env", s.proxyEnv)
	m.HandleFunc("POST /api/v1/proxy/action", s.proxyAction)
	m.HandleFunc("POST /api/v1/proxy/import", s.proxyImport)
	m.HandleFunc("GET /api/v1/thermal/control", s.thermalStatus)
	m.HandleFunc("POST /api/v1/thermal/control", s.thermalAction)
}
func (s *Service) negotiate(ctx context.Context) {
	s.versionOnce.Do(func() {
		req, _ := http.NewRequestWithContext(ctx, "GET", "http://docker/version", nil)
		if res, e := s.docker.Do(req); e == nil {
			defer res.Body.Close()
			var v struct{ APIVersion string }
			if json.NewDecoder(io.LimitReader(res.Body, 8192)).Decode(&v) == nil && regexp.MustCompile(`^[0-9]+\.[0-9]+$`).MatchString(v.APIVersion) {
				s.version = "v" + v.APIVersion
			}
		}
	})
}
func (s *Service) request(ctx context.Context, method, p string, body io.Reader) (*http.Response, error) {
	s.negotiate(ctx)
	req, e := http.NewRequestWithContext(ctx, method, "http://docker/"+s.version+p, body)
	if e != nil {
		return nil, e
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	res, e := s.docker.Do(req)
	if e != nil {
		return nil, errors.New("Docker 服务不可用")
	}
	if res.StatusCode >= 300 {
		defer res.Body.Close()
		b, _ := io.ReadAll(io.LimitReader(res.Body, 4096))
		var msg struct{ Message string }
		_ = json.Unmarshal(b, &msg)
		if msg.Message == "" {
			msg.Message = res.Status
		}
		return nil, fmt.Errorf("Docker: %s", msg.Message)
	}
	return res, nil
}
func (s *Service) get(ctx context.Context, p string, v any) error {
	res, e := s.request(ctx, "GET", p, nil)
	if e != nil {
		return e
	}
	defer res.Body.Close()
	return json.NewDecoder(io.LimitReader(res.Body, 8<<20)).Decode(v)
}

type rawContainer struct {
	ID                   string
	Names                []string
	Image, State, Status string
	Ports                []map[string]any
	Mounts               []map[string]any
}

func (s *Service) listContainers(w http.ResponseWriter, r *http.Request) {
	s.refresh.Lock()
	defer s.refresh.Unlock()
	s.mu.Lock()
	if time.Since(s.cacheAt) < 3*time.Second && s.containers != nil {
		v := s.containers
		s.mu.Unlock()
		write(w, 200, v)
		return
	}
	s.mu.Unlock()
	var raw []rawContainer
	if e := s.get(r.Context(), "/containers/json?all=1", &raw); e != nil {
		write(w, 200, map[string]any{"available": false, "items": []any{}, "error": e.Error()})
		return
	}
	items := make([]map[string]any, 0, len(raw))
	present := make(map[string]bool, len(raw))
	for _, c := range raw {
		present[c.ID] = true
	}
	s.mu.Lock()
	for id := range s.stats {
		if !present[id] {
			delete(s.stats, id)
		}
	}
	s.mu.Unlock()
	for _, c := range raw {
		name := c.ID[:min(12, len(c.ID))]
		if len(c.Names) > 0 {
			name = strings.TrimPrefix(c.Names[0], "/")
		}
		v := map[string]any{"id": c.ID, "name": name, "image": c.Image, "state": c.State, "status": c.Status, "cpu": 0, "memory": 0, "ports": c.Ports, "mounts": c.Mounts}
		items = append(items, v)
	}
	// One bounded stats round per shared refresh, never one polling loop per browser.
	sem := make(chan struct{}, 2)
	var wg sync.WaitGroup
	for i, c := range raw {
		if c.State != "running" || i >= 20 {
			continue
		}
		i, c := i, c
		wg.Add(1)
		go func() {
			defer wg.Done()
			select {
			case sem <- struct{}{}:
			case <-r.Context().Done():
				return
			}
			defer func() { <-sem }()
			ctx, cancel := context.WithTimeout(r.Context(), 3*time.Second)
			defer cancel()
			var st map[string]any
			if s.get(ctx, "/containers/"+c.ID+"/stats?stream=false&one-shot=true", &st) == nil {
				cpu := object(st, "cpu_stats")
				usage := object(cpu, "cpu_usage")
				mem := object(st, "memory_stats")
				cur := cpuCounter{total: number(usage, "total_usage"), system: number(cpu, "system_cpu_usage")}
				s.mu.Lock()
				previous, seen := s.stats[c.ID]
				s.stats[c.ID] = cur
				s.mu.Unlock()
				if seen && cur.system > previous.system && cur.total >= previous.total {
					items[i]["cpu"] = (cur.total - previous.total) / (cur.system - previous.system) * max(number(cpu, "online_cpus"), 1) * 100
				}
				items[i]["cpuAvailable"] = seen
				items[i]["memory"] = max(number(mem, "usage")-number(object(mem, "stats"), "inactive_file"), 0)
			}
		}()
	}
	wg.Wait()
	out := map[string]any{"items": items, "available": true}
	s.mu.Lock()
	s.cacheAt = time.Now()
	s.containers = out
	s.mu.Unlock()
	write(w, 200, out)
}

type cpuCounter struct{ total, system float64 }

func object(m map[string]any, k string) map[string]any { v, _ := m[k].(map[string]any); return v }
func number(m map[string]any, k string) float64        { v, _ := m[k].(float64); return v }

var dockerID = regexp.MustCompile(`^[a-f0-9]{12,64}$`)

func (s *Service) containerAction(w http.ResponseWriter, r *http.Request) {
	id, action := r.PathValue("id"), r.PathValue("action")
	if !dockerID.MatchString(id) {
		fail(w, errors.New("容器标识无效"))
		return
	}
	var info struct {
		Name   string
		Config struct{ Labels map[string]string }
	}
	if e := s.get(r.Context(), "/containers/"+id+"/json", &info); e != nil {
		fail(w, e)
		return
	}
	if info.Config.Labels["io.rock-panel.role"] != "" || strings.HasPrefix(strings.TrimPrefix(info.Name, "/"), "rock-panel-") {
		fail(w, errors.New("面板自身容器由部署命令管理，禁止在网页中停止或移除"))
		return
	}
	method, p := "POST", "/containers/"+id+"/"+action
	switch action {
	case "start":
	case "stop", "restart":
		p += "?t=10"
	case "remove":
		var inspect struct{ State struct{ Running bool } }
		if e := s.get(r.Context(), "/containers/"+id+"/json", &inspect); e != nil {
			fail(w, e)
			return
		}
		if inspect.State.Running {
			fail(w, errors.New("请先停止容器，卷将保留"))
			return
		}
		method = "DELETE"
		p = "/containers/" + id + "?v=false&force=false"
	default:
		fail(w, errors.New("不支持的容器操作"))
		return
	}
	res, e := s.request(r.Context(), method, p, nil)
	if e != nil {
		fail(w, e)
		return
	}
	res.Body.Close()
	s.mu.Lock()
	s.cacheAt = time.Time{}
	s.mu.Unlock()
	write(w, 200, map[string]bool{"ok": true})
}
func dockerLogs(data []byte) string {
	var out bytes.Buffer
	for len(data) >= 8 && data[0] <= 2 && data[1] == 0 && data[2] == 0 && data[3] == 0 {
		n := int(binary.BigEndian.Uint32(data[4:8]))
		if n > len(data)-8 {
			break
		}
		out.Write(data[8 : 8+n])
		data = data[8+n:]
	}
	if out.Len() == 0 {
		return string(data)
	}
	return out.String()
}
func (s *Service) logs(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	if !dockerID.MatchString(id) {
		fail(w, errors.New("容器标识无效"))
		return
	}
	n, _ := strconv.Atoi(r.URL.Query().Get("tail"))
	if n < 1 || n > 1000 {
		n = 200
	}
	res, e := s.request(r.Context(), "GET", "/containers/"+id+"/logs?stdout=true&stderr=true&timestamps=true&tail="+strconv.Itoa(n), nil)
	if e != nil {
		fail(w, e)
		return
	}
	defer res.Body.Close()
	b, e := io.ReadAll(io.LimitReader(res.Body, (1<<20)+1))
	if e != nil {
		fail(w, e)
		return
	}
	truncated := len(b) > 1<<20
	if truncated {
		b = b[:1<<20]
	}
	write(w, 200, map[string]any{"logs": dockerLogs(b), "truncated": truncated})
}
func (s *Service) images(w http.ResponseWriter, r *http.Request) {
	var raw []struct {
		ID       string
		RepoTags []string
		Size     int64
		Created  int64
	}
	if e := s.get(r.Context(), "/images/json", &raw); e != nil {
		fail(w, e)
		return
	}
	items := []any{}
	for _, v := range raw {
		items = append(items, map[string]any{"id": v.ID, "tags": v.RepoTags, "size": v.Size, "created": v.Created})
	}
	write(w, 200, map[string]any{"items": items})
}

var imageName = regexp.MustCompile(`^[A-Za-z0-9][A-Za-z0-9._:/@-]{0,255}$`)

func (s *Service) pullImage(w http.ResponseWriter, r *http.Request) {
	var in struct{ Image string }
	if !decode(w, r, &in) {
		return
	}
	if !imageName.MatchString(in.Image) {
		fail(w, errors.New("镜像名称无效"))
		return
	}
	ctx, cancel := context.WithTimeout(r.Context(), 10*time.Minute)
	defer cancel()
	s.negotiate(ctx)
	req, _ := http.NewRequestWithContext(ctx, "POST", "http://docker/"+s.version+"/images/create?fromImage="+url.QueryEscape(in.Image), nil)
	client := *s.docker
	client.Timeout = 0
	res, e := client.Do(req)
	if e != nil {
		fail(w, e)
		return
	}
	defer res.Body.Close()
	if res.StatusCode >= 300 {
		fail(w, errors.New("镜像拉取失败"))
		return
	}
	dec := json.NewDecoder(res.Body)
	for {
		var event map[string]any
		e = dec.Decode(&event)
		if e == io.EOF {
			break
		}
		if e != nil {
			fail(w, e)
			return
		}
		if msg, ok := event["error"].(string); ok {
			fail(w, errors.New(msg))
			return
		}
	}
	write(w, 200, map[string]bool{"ok": true})
}
func (s *Service) removeImage(w http.ResponseWriter, r *http.Request) {
	id := r.PathValue("id")
	id = strings.TrimPrefix(id, "sha256:")
	if !dockerID.MatchString(id) {
		fail(w, errors.New("镜像标识无效"))
		return
	}
	res, e := s.request(r.Context(), "DELETE", "/images/sha256:"+id+"?force=false&noprune=true", nil)
	if e != nil {
		fail(w, e)
		return
	}
	res.Body.Close()
	write(w, 200, map[string]bool{"ok": true})
}

func (s *Service) host(ctx context.Context, request any) (json.RawMessage, error) {
	key, e := os.ReadFile(s.cfg.SSHKey)
	if e != nil {
		return nil, errors.New("控制凭据尚未配置")
	}
	signer, e := ssh.ParsePrivateKey(key)
	if e != nil {
		return nil, errors.New("控制凭据无效")
	}
	verify, e := knownhosts.New(s.cfg.KnownHosts)
	if e != nil {
		return nil, errors.New("主机指纹尚未配置")
	}
	conn, e := (&net.Dialer{Timeout: 5 * time.Second}).DialContext(ctx, "tcp", s.cfg.SSHHost)
	if e != nil {
		return nil, errors.New("宿主 SSH 不可达")
	}
	defer conn.Close()
	timeout := 100 * time.Second
	if data, ok := request.(map[string]any); ok {
		if action, _ := data["action"].(string); strings.HasPrefix(action, "profile-") {
			timeout = 180 * time.Second
		}
	}
	_ = conn.SetDeadline(time.Now().Add(timeout))
	ch := make(chan struct{})
	defer close(ch)
	go func() {
		select {
		case <-ctx.Done():
			conn.Close()
		case <-ch:
		}
	}()
	c, cs, rs, e := ssh.NewClientConn(conn, s.cfg.SSHHost, &ssh.ClientConfig{User: s.cfg.SSHUser, Auth: []ssh.AuthMethod{ssh.PublicKeys(signer)}, HostKeyCallback: verify, HostKeyAlgorithms: []string{ssh.KeyAlgoED25519}, Timeout: 5 * time.Second})
	if e != nil {
		return nil, errors.New("宿主控制认证失败或指纹不匹配")
	}
	client := ssh.NewClient(c, cs, rs)
	defer client.Close()
	sess, e := client.NewSession()
	if e != nil {
		return nil, e
	}
	defer sess.Close()
	data, _ := json.Marshal(request)
	sess.Stdin = bytes.NewReader(data)
	var buf limitedBuffer
	sess.Stdout = &buf
	var stderr limitedBuffer
	sess.Stderr = &stderr
	runErr := sess.Run("rock-panel-control")
	var result struct {
		OK     bool
		Result json.RawMessage
		Error  string
	}
	if e = json.Unmarshal(buf.Bytes(), &result); e != nil {
		if runErr != nil {
			return nil, errors.New("宿主受限入口执行失败")
		}
		return nil, errors.New("宿主返回格式错误")
	}
	if !result.OK {
		if result.Error == "" {
			result.Error = "宿主操作失败"
		}
		return nil, errors.New(result.Error)
	}
	return result.Result, nil
}

type limitedBuffer struct{ bytes.Buffer }

func (b *limitedBuffer) Write(p []byte) (int, error) {
	if b.Len()+len(p) > 1<<20 {
		return 0, errors.New("host response too large")
	}
	return b.Buffer.Write(p)
}
func (s *Service) proxyStatus(w http.ResponseWriter, r *http.Request) {
	s.mu.Lock()
	if s.proxy != nil && time.Since(s.proxyAt) < 5*time.Second {
		v := s.proxy
		s.mu.Unlock()
		write(w, 200, v)
		return
	}
	s.mu.Unlock()
	raw, e := s.host(r.Context(), map[string]any{"module": "proxy", "action": "status"})
	if e != nil {
		write(w, 200, map[string]any{"available": false, "error": e.Error(), "groups": []any{}})
		return
	}
	var out map[string]any
	_ = json.Unmarshal(raw, &out)
	out["available"] = true
	if _, ok := out["groups"]; !ok {
		out["groups"] = []any{}
	}
	s.mu.Lock()
	s.proxy = out
	s.proxyAt = time.Now()
	s.mu.Unlock()
	write(w, 200, out)
}
func (s *Service) proxyEnv(w http.ResponseWriter, r *http.Request) {
	raw, e := s.host(r.Context(), map[string]any{"module": "proxy", "action": "env"})
	if e != nil {
		write(w, 200, map[string]any{"enabled": false, "error": e.Error()})
		return
	}
	var out map[string]any
	if json.Unmarshal(raw, &out) != nil || out == nil {
		write(w, 200, map[string]any{"enabled": false, "error": "宿主返回格式错误"})
		return
	}
	if _, ok := out["enabled"]; !ok {
		out["enabled"] = false
	}
	write(w, 200, out)
}
func (s *Service) proxyAction(w http.ResponseWriter, r *http.Request) {
	var in map[string]any
	if !decode(w, r, &in) {
		return
	}
	action, _ := in["action"].(string)
	valid := map[string]bool{"start": true, "stop": true, "restart": true, "autostart": true, "mode": true, "system-proxy": true, "lan": true, "tun": true, "select": true, "update": true, "delay": true}
	if !valid[action] {
		fail(w, errors.New("不支持的代理操作"))
		return
	}
	if action == "tun" && in["value"] != false {
		fail(w, errors.New("TUN 开启请通过现有 rk5b+_clash CLI 完成外部新 SSH 验证；网页仅支持关闭"))
		return
	}
	in["module"] = "proxy"
	raw, e := s.host(r.Context(), in)
	if e != nil {
		fail(w, e)
		return
	}
	s.mu.Lock()
	s.proxyAt = time.Time{}
	s.mu.Unlock()
	write(w, 200, json.RawMessage(raw))
}
func (s *Service) proxyImport(w http.ResponseWriter, r *http.Request) {
	var in struct{ Source string }
	if json.NewDecoder(http.MaxBytesReader(w, r.Body, 9<<20)).Decode(&in) != nil || len(in.Source) == 0 || len(in.Source) > 8<<20 {
		fail(w, errors.New("配置必须为不超过 8 MiB 的 YAML 文本"))
		return
	}
	raw, e := s.host(r.Context(), map[string]any{"module": "proxy", "action": "import", "source": in.Source})
	if e != nil {
		fail(w, e)
		return
	}
	s.mu.Lock()
	s.proxyAt = time.Time{}
	s.mu.Unlock()
	write(w, 200, json.RawMessage(raw))
}
func (s *Service) thermalStatus(w http.ResponseWriter, r *http.Request) {
	raw, e := s.host(r.Context(), map[string]any{"module": "thermal", "action": "status"})
	if e != nil {
		write(w, 200, map[string]any{"available": false, "error": e.Error()})
		return
	}
	write(w, 200, json.RawMessage(raw))
}
func (s *Service) thermalAction(w http.ResponseWriter, r *http.Request) {
	var in map[string]any
	if !decode(w, r, &in) {
		return
	}
	action, _ := in["action"].(string)
	if action != "threshold" && action != "restore" && action != "boost" {
		fail(w, errors.New("不支持的温控操作"))
		return
	}
	in["module"] = "thermal"
	raw, e := s.host(r.Context(), in)
	if e != nil {
		fail(w, e)
		return
	}
	write(w, 200, json.RawMessage(raw))
}

// Deterministic helper used in tests and public names sorting.
func sortedKeys(m map[string]any) []string {
	a := make([]string, 0, len(m))
	for k := range m {
		a = append(a, k)
	}
	sort.Strings(a)
	return a
}
