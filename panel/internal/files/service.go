// Package files exposes a streaming, account-scoped SFTP gateway.
package files

import (
	"context"
	"crypto/rand"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"path"
	"sort"
	"strconv"
	"strings"
	"sync"
	"sync/atomic"
	"time"

	"github.com/pkg/sftp"
	"golang.org/x/crypto/ssh"
	"golang.org/x/crypto/ssh/knownhosts"
)

const (
	maxPacket           = 1 << 20
	maxMetadata         = 16 << 20
	maxDirectoryEntries = 10000
	maxArchiveEntries   = 20000
	maxArchiveMetadata  = 8 << 20
	maxChunk            = 8 << 20
	bufferSize          = 256 << 10
)

type Config struct{ Host, User, KeyFile, KnownHostsFile string }

type Service struct {
	cfg         Config
	mu          sync.Mutex
	pool        []*connection
	connections map[*connection]bool
	notify      chan struct{}
	stop        chan struct{}
	closed      bool
	transfers   chan struct{}
	tasks       map[string]*Task
	taskOrder   []string
	uploads     map[string]*upload
	targets     map[string]bool
	metadata    int64
}

type connection struct {
	raw    net.Conn
	ssh    *ssh.Client
	client *sftp.Client
	used   time.Time
	dead   chan struct{}
}

// Each network operation renews an idle timeout. Large transfers are not
// interrupted merely because their total duration exceeds a fixed deadline.
type idleConn struct {
	net.Conn
	enabled atomic.Bool
}

func (c *idleConn) Read(p []byte) (int, error) {
	if c.enabled.Load() {
		_ = c.Conn.SetReadDeadline(time.Now().Add(time.Minute))
	}
	return c.Conn.Read(p)
}
func (c *idleConn) Write(p []byte) (int, error) {
	if c.enabled.Load() {
		_ = c.Conn.SetWriteDeadline(time.Now().Add(time.Minute))
	}
	return c.Conn.Write(p)
}
func (c *connection) alive() bool {
	select {
	case <-c.dead:
		return false
	default:
		return true
	}
}

type Task struct {
	ID          string  `json:"id"`
	Name        string  `json:"name"`
	Direction   string  `json:"direction"`
	Status      string  `json:"status"`
	Source      string  `json:"source"`
	Target      string  `json:"target"`
	Total       int64   `json:"total"`
	Transferred int64   `json:"transferred"`
	Speed       float64 `json:"speed"`
	Error       string  `json:"error,omitempty"`
	started     time.Time
}

type Entry struct {
	Name     string `json:"name"`
	Path     string `json:"path"`
	Type     string `json:"type"`
	Size     int64  `json:"size"`
	Modified string `json:"modified"`
	Mode     string `json:"mode"`
	UID      uint32 `json:"uid"`
	GID      uint32 `json:"gid"`
	Link     string `json:"link,omitempty"`
}

type apiError struct {
	code    int
	message string
}

func (e *apiError) Error() string         { return e.message }
func fail(code int, message string) error { return &apiError{code, message} }

func New(cfg Config) *Service {
	if cfg.Host == "" {
		cfg.Host = "127.0.0.1:22"
	}
	if cfg.User == "" {
		cfg.User = "dev-lxh"
	}
	return &Service{cfg: cfg, connections: make(map[*connection]bool), notify: make(chan struct{}, 1), stop: make(chan struct{}), transfers: make(chan struct{}, 2), tasks: make(map[string]*Task), uploads: make(map[string]*upload), targets: make(map[string]bool)}
}

func (s *Service) Register(mux *http.ServeMux) {
	mux.HandleFunc("GET /api/v1/files/list", s.list)
	mux.HandleFunc("GET /api/v1/files/stat", s.stat)
	mux.HandleFunc("POST /api/v1/files/mkdir", s.mkdir)
	mux.HandleFunc("POST /api/v1/files/rename", s.rename)
	mux.HandleFunc("POST /api/v1/files/remove", s.remove)
	mux.HandleFunc("POST /api/v1/files/chmod", s.chmod)
	mux.HandleFunc("POST /api/v1/files/copy", s.copy)
	mux.HandleFunc("POST /api/v1/files/upload/init", s.uploadInit)
	mux.HandleFunc("GET /api/v1/files/upload/{id}", s.uploadStatus)
	mux.HandleFunc("PUT /api/v1/files/upload/{id}", s.uploadChunk)
	mux.HandleFunc("POST /api/v1/files/upload/{id}/commit", s.uploadCommit)
	mux.HandleFunc("DELETE /api/v1/files/upload/{id}", s.uploadCancel)
	mux.HandleFunc("GET /api/v1/files/download", s.download)
	mux.HandleFunc("GET /api/v1/files/archive", s.archive)
	mux.HandleFunc("POST /api/v1/files/archive", s.archive)
	mux.HandleFunc("GET /api/v1/files/tasks", s.taskList)
}

func (s *Service) Close() error {
	s.mu.Lock()
	if s.closed {
		s.mu.Unlock()
		return nil
	}
	s.closed = true
	close(s.stop)
	conns := make([]*connection, 0, len(s.connections))
	for c := range s.connections {
		conns = append(conns, c)
	}
	s.pool = nil
	s.mu.Unlock()
	for _, c := range conns {
		if c.raw != nil {
			c.raw.Close()
		}
	}
	s.signal()
	return nil
}

func (s *Service) signal() {
	select {
	case s.notify <- struct{}{}:
	default:
	}
}

func (s *Service) dial(ctx context.Context) (*connection, error) {
	key, err := os.ReadFile(s.cfg.KeyFile)
	if err != nil {
		return nil, fail(503, "SFTP 凭据未配置或不可读")
	}
	signer, err := ssh.ParsePrivateKey(key)
	if err != nil {
		return nil, fail(503, "SFTP 私钥不可用")
	}
	verify, err := knownhosts.New(s.cfg.KnownHostsFile)
	if err != nil {
		return nil, fail(503, "SFTP 主机指纹未配置或不可读")
	}
	socket, err := (&net.Dialer{Timeout: 10 * time.Second}).DialContext(ctx, "tcp", s.cfg.Host)
	if err != nil {
		return nil, fail(502, "无法连接开发板 SFTP 服务")
	}
	raw := &idleConn{Conn: socket}
	raw.SetDeadline(time.Now().Add(15 * time.Second))
	handshakeDone := make(chan struct{})
	defer close(handshakeDone)
	go func() {
		select {
		case <-ctx.Done():
			raw.Close()
		case <-s.stop:
			raw.Close()
		case <-handshakeDone:
		}
	}()
	conf := &ssh.ClientConfig{User: s.cfg.User, Auth: []ssh.AuthMethod{ssh.PublicKeys(signer)}, HostKeyCallback: verify, HostKeyAlgorithms: []string{ssh.KeyAlgoED25519}, Timeout: 10 * time.Second}
	cc, chans, reqs, err := ssh.NewClientConn(raw, s.cfg.Host, conf)
	if err != nil {
		raw.Close()
		return nil, fail(502, "SFTP SSH 认证或主机指纹校验失败")
	}
	cl := ssh.NewClient(cc, chans, reqs)
	fc, err := sftp.NewClient(cl, sftp.MaxConcurrentRequestsPerFile(16), sftp.MaxPacketChecked(32768))
	if err != nil {
		cl.Close()
		return nil, fail(502, "无法启动 SFTP 子系统")
	}
	raw.enabled.Store(true)
	_ = raw.SetDeadline(time.Now().Add(time.Minute))
	c := &connection{raw: raw, ssh: cl, client: fc, used: time.Now(), dead: make(chan struct{})}
	go func() { _ = cl.Wait(); close(c.dead); s.signal() }()
	return c, nil
}

// acquire grants exclusive use of one SSH/SFTP connection. Request cancellation
// closes that connection, so abandoned uploads cannot strand a protocol read.
func (s *Service) acquire(ctx context.Context) (*connection, func(), error) {
	for {
		s.mu.Lock()
		if s.closed {
			s.mu.Unlock()
			return nil, nil, fail(503, "文件服务已停止")
		}
		var c *connection
		for len(s.pool) > 0 {
			n := len(s.pool) - 1
			c = s.pool[n]
			s.pool = s.pool[:n]
			if time.Since(c.used) > 30*time.Second || !c.alive() {
				delete(s.connections, c)
				c.raw.Close()
				c = nil
				continue
			}
			break
		}
		if c == nil && len(s.connections) < 3 {
			// Reserve a connection slot while dialing outside the mutex.
			placeholder := &connection{}
			s.connections[placeholder] = true
			s.mu.Unlock()
			var err error
			c, err = s.dial(ctx)
			s.mu.Lock()
			delete(s.connections, placeholder)
			if err != nil {
				s.mu.Unlock()
				s.signal()
				return nil, nil, err
			}
			if s.closed {
				s.mu.Unlock()
				c.raw.Close()
				return nil, nil, fail(503, "文件服务已停止")
			}
			s.connections[c] = true
		}
		if c == nil {
			s.mu.Unlock()
			select {
			case <-ctx.Done():
				return nil, nil, ctx.Err()
			case <-s.stop:
				return nil, nil, fail(503, "文件服务已停止")
			case <-s.notify:
			}
			continue
		}
		s.mu.Unlock()
		done := make(chan struct{})
		go func() {
			select {
			case <-ctx.Done():
				c.raw.Close()
			case <-done:
			}
		}()
		var once sync.Once
		release := func() {
			once.Do(func() {
				close(done)
				s.mu.Lock()
				if s.closed || ctx.Err() != nil || !c.alive() {
					delete(s.connections, c)
					c.raw.Close()
				} else {
					c.used = time.Now()
					s.pool = append(s.pool, c)
				}
				s.mu.Unlock()
				s.signal()
			})
		}
		return c, release, nil
	}
}

func (s *Service) slot(ctx context.Context) (func(), error) {
	select {
	case s.transfers <- struct{}{}:
		return func() { <-s.transfers }, nil
	case <-ctx.Done():
		return nil, ctx.Err()
	case <-s.stop:
		return nil, fail(503, "文件服务已停止")
	}
}

func (s *Service) reserve(n int64) (func(), error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if n < 0 || s.metadata+n > maxMetadata {
		return nil, fail(429, "文件元数据预算已满，请减少并发或改用 TAR")
	}
	s.metadata += n
	var once sync.Once
	return func() { once.Do(func() { s.mu.Lock(); s.metadata -= n; s.mu.Unlock() }) }, nil
}

func cleanPath(p string) (string, error) {
	if p == "" {
		p = "/home/dev-lxh"
	}
	if !strings.HasPrefix(p, "/") || strings.ContainsRune(p, 0) || len(p) > 4096 {
		return "", fail(400, "需要合法的绝对路径")
	}
	for _, v := range strings.Split(p, "/") {
		if v == ".." {
			return "", fail(400, "路径不能包含 ..")
		}
	}
	return path.Clean(p), nil
}

func mutationPath(p string, destructive bool) (string, error) {
	p, err := cleanPath(p)
	if err != nil {
		return "", err
	}
	for _, root := range []string{"/proc", "/sys", "/dev"} {
		if p == root || strings.HasPrefix(p, root+"/") {
			return "", fail(403, "此接口不允许修改设备或内核目录")
		}
	}
	if destructive {
		for _, base := range []string{"/", "/boot", "/data", "/home", "/home/dev-lxh", "/etc", "/usr", "/var", "/run"} {
			if p == base {
				return "", fail(403, "不能删除或移动系统目录、挂载根目录和用户根目录")
			}
		}
	}
	return p, nil
}

func entry(p string, info os.FileInfo) Entry {
	kind := "file"
	if info.IsDir() {
		kind = "directory"
	}
	if info.Mode()&os.ModeSymlink != 0 {
		kind = "symlink"
	}
	e := Entry{Name: info.Name(), Path: p, Type: kind, Size: info.Size(), Modified: info.ModTime().UTC().Format(time.RFC3339), Mode: info.Mode().String()}
	if st, ok := info.Sys().(*sftp.FileStat); ok {
		e.UID = st.UID
		e.GID = st.GID
	}
	return e
}

func decode(r *http.Request, v any) error {
	defer r.Body.Close()
	dec := json.NewDecoder(io.LimitReader(r.Body, 64<<10))
	if err := dec.Decode(v); err != nil {
		return fail(400, "无效的 JSON 请求")
	}
	return nil
}
func jsonOut(w http.ResponseWriter, v any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	json.NewEncoder(w).Encode(v)
}
func writeErr(w http.ResponseWriter, err error) {
	code := 500
	msg := "文件操作失败"
	var ae *apiError
	if errors.As(err, &ae) {
		code = ae.code
		msg = ae.message
	} else if errors.Is(err, os.ErrPermission) {
		code = 403
		msg = "账号没有此路径的访问权限"
	} else if errors.Is(err, os.ErrNotExist) {
		code = 404
		msg = "文件或目录不存在"
	} else if errors.Is(err, context.Canceled) {
		code = 499
		msg = "操作已取消"
	} else {
		var se *sftp.StatusError
		if errors.As(err, &se) {
			switch se.Code {
			case 2:
				code = 404
			case 3:
				code = 403
			case 8:
				code = 501
			default:
				code = 409
			}
			msg = "SFTP 操作失败：" + se.Error()
		} else if err != nil {
			msg = err.Error()
		}
	}
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(code)
	json.NewEncoder(w).Encode(map[string]any{"error": msg})
}

func newID() string {
	b := make([]byte, 16)
	if _, err := rand.Read(b); err != nil {
		panic(err)
	}
	return hex.EncodeToString(b)
}
func (s *Service) newTask(name, direction, source, target string, total int64) (string, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.closed {
		return "", fail(503, "文件服务已停止")
	}
	for len(s.taskOrder) >= 100 {
		removed := false
		for i, id := range s.taskOrder {
			t := s.tasks[id]
			if t.Status == "completed" || t.Status == "cancelled" || t.Status == "error" {
				if _, active := s.uploads[id]; active {
					continue
				}
				delete(s.tasks, id)
				s.taskOrder = append(s.taskOrder[:i], s.taskOrder[i+1:]...)
				removed = true
				break
			}
		}
		if !removed {
			return "", fail(429, "传输队列已满，请先完成或取消现有任务")
		}
	}
	id := newID()
	s.tasks[id] = &Task{ID: id, Name: name, Direction: direction, Source: source, Target: target, Total: total, Status: "running", started: time.Now()}
	s.taskOrder = append(s.taskOrder, id)
	return id, nil
}
func (s *Service) taskProgress(id string, n int64) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if t := s.tasks[id]; t != nil {
		t.Transferred += n
		seconds := time.Since(t.started).Seconds()
		if seconds > 0 {
			t.Speed = float64(t.Transferred) / seconds
		}
	}
}
func (s *Service) taskStatus(id, status string, err error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	if t := s.tasks[id]; t != nil {
		t.Status = status
		if err != nil {
			t.Error = err.Error()
		} else {
			t.Error = ""
		}
	}
}
func (s *Service) taskList(w http.ResponseWriter, r *http.Request) {
	s.mu.Lock()
	items := make([]Task, 0, len(s.taskOrder))
	for i := len(s.taskOrder) - 1; i >= 0; i-- {
		if t := s.tasks[s.taskOrder[i]]; t != nil {
			items = append(items, *t)
		}
	}
	s.mu.Unlock()
	jsonOut(w, map[string]any{"items": items})
}

type progressWriter struct {
	dst io.Writer
	s   *Service
	id  string
}

func (p progressWriter) Write(b []byte) (int, error) {
	n, e := p.dst.Write(b)
	p.s.taskProgress(p.id, int64(n))
	return n, e
}

func intQuery(r *http.Request, key string, def, min, max int) int {
	n, e := strconv.Atoi(r.URL.Query().Get(key))
	if e != nil {
		return def
	}
	if n < min {
		return min
	}
	if n > max {
		return max
	}
	return n
}
func sortedEntries(items []Entry, key, order string) {
	sort.SliceStable(items, func(i, j int) bool {
		a, b := items[i], items[j]
		if a.Type == "directory" && b.Type != "directory" {
			return true
		}
		if b.Type == "directory" && a.Type != "directory" {
			return false
		}
		comparison := 0
		switch key {
		case "size":
			if a.Size < b.Size {
				comparison = -1
			} else if a.Size > b.Size {
				comparison = 1
			}
		case "modified":
			comparison = strings.Compare(a.Modified, b.Modified)
		}
		if comparison == 0 {
			comparison = strings.Compare(strings.ToLower(a.Name), strings.ToLower(b.Name))
		}
		if comparison == 0 {
			comparison = strings.Compare(a.Name, b.Name)
		}
		if order == "desc" {
			return comparison > 0
		}
		return comparison < 0
	})
}

func fingerprints(info os.FileInfo) string {
	if info == nil {
		return ""
	}
	return fmt.Sprintf("%d:%d:%d", info.Size(), info.ModTime().Unix(), info.Mode())
}
