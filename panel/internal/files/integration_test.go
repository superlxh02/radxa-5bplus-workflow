package files

import (
	"archive/tar"
	"archive/zip"
	"bytes"
	"context"
	"crypto/ecdsa"
	"crypto/ed25519"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/x509"
	"encoding/binary"
	"encoding/json"
	"encoding/pem"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/pkg/sftp"
	"golang.org/x/crypto/ssh"
	"golang.org/x/crypto/ssh/knownhosts"
)

type fixture struct {
	root    string
	service *Service
	http    *httptest.Server
	cfg     Config
}

func key(t *testing.T) (ssh.Signer, []byte) {
	t.Helper()
	_, private, e := ed25519.GenerateKey(rand.Reader)
	if e != nil {
		t.Fatal(e)
	}
	signer, e := ssh.NewSignerFromKey(private)
	if e != nil {
		t.Fatal(e)
	}
	der, e := x509.MarshalPKCS8PrivateKey(private)
	if e != nil {
		t.Fatal(e)
	}
	return signer, pem.EncodeToMemory(&pem.Block{Type: "PRIVATE KEY", Bytes: der})
}

func newFixture(t *testing.T) *fixture {
	t.Helper()
	root := t.TempDir()
	clientSigner, private := key(t)
	hostSigner, _ := key(t)
	keyFile := filepath.Join(root, "client-key")
	if e := os.WriteFile(keyFile, private, 0600); e != nil {
		t.Fatal(e)
	}
	ln, e := net.Listen("tcp", "127.0.0.1:0")
	if e != nil {
		t.Fatal(e)
	}
	known := filepath.Join(root, "known_hosts")
	if e = os.WriteFile(known, []byte(knownhosts.Line([]string{ln.Addr().String()}, hostSigner.PublicKey())+"\n"), 0600); e != nil {
		t.Fatal(e)
	}
	config := &ssh.ServerConfig{PublicKeyCallback: func(meta ssh.ConnMetadata, k ssh.PublicKey) (*ssh.Permissions, error) {
		if meta.User() != "test-user" || !bytes.Equal(k.Marshal(), clientSigner.PublicKey().Marshal()) {
			return nil, errors.New("invalid test user or key")
		}
		return &ssh.Permissions{}, nil
	}}
	config.AddHostKey(hostSigner)
	// Real OpenSSH offers multiple host key algorithms. The deployment pins only
	// the trusted Ed25519 key, so the client must negotiate that algorithm rather
	// than accepting a different key or relaxing known_hosts verification.
	ecKey, e := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if e != nil {
		t.Fatal(e)
	}
	ecSigner, e := ssh.NewSignerFromKey(ecKey)
	if e != nil {
		t.Fatal(e)
	}
	config.AddHostKey(ecSigner)
	var mu sync.Mutex
	active := map[net.Conn]bool{}
	var wg sync.WaitGroup
	wg.Add(1)
	go func() {
		defer wg.Done()
		for {
			raw, e := ln.Accept()
			if e != nil {
				return
			}
			mu.Lock()
			active[raw] = true
			mu.Unlock()
			wg.Add(1)
			go func(raw net.Conn) {
				defer wg.Done()
				defer raw.Close()
				defer func() { mu.Lock(); delete(active, raw); mu.Unlock() }()
				_, channels, requests, e := ssh.NewServerConn(raw, config)
				if e != nil {
					return
				}
				go ssh.DiscardRequests(requests)
				var sessions sync.WaitGroup
				for nc := range channels {
					if nc.ChannelType() != "session" {
						_ = nc.Reject(ssh.UnknownChannelType, "session required")
						continue
					}
					ch, reqs, e := nc.Accept()
					if e != nil {
						continue
					}
					sessions.Add(1)
					go func() {
						defer sessions.Done()
						defer ch.Close()
						for r := range reqs {
							var payload struct{ Name string }
							if r.Type != "subsystem" || ssh.Unmarshal(r.Payload, &payload) != nil || payload.Name != "sftp" {
								_ = r.Reply(false, nil)
								continue
							}
							_ = r.Reply(true, nil)
							server, e := sftp.NewServer(ch, sftp.WithServerWorkingDirectory(root))
							if e != nil {
								return
							}
							_ = server.Serve()
							_ = server.Close()
							return
						}
					}()
				}
				sessions.Wait()
			}(raw)
		}
	}()
	cfg := Config{Host: ln.Addr().String(), User: "test-user", KeyFile: keyFile, KnownHostsFile: known}
	service := New(cfg)
	mux := http.NewServeMux()
	service.Register(mux)
	httpServer := httptest.NewServer(mux)
	f := &fixture{root: root, service: service, http: httpServer, cfg: cfg}
	t.Cleanup(func() {
		_ = service.Close()
		httpServer.Close()
		ln.Close()
		mu.Lock()
		for c := range active {
			c.Close()
		}
		mu.Unlock()
		wg.Wait()
	})
	return f
}

func (f *fixture) request(t *testing.T, method, endpoint string, payload any, headers map[string]string) (int, []byte, http.Header) {
	t.Helper()
	var body io.Reader
	switch v := payload.(type) {
	case []byte:
		body = bytes.NewReader(v)
	case nil:
	default:
		b, e := json.Marshal(v)
		if e != nil {
			t.Fatal(e)
		}
		body = bytes.NewReader(b)
	}
	req, e := http.NewRequest(method, f.http.URL+"/api/v1"+endpoint, body)
	if e != nil {
		t.Fatal(e)
	}
	for k, v := range headers {
		req.Header.Set(k, v)
	}
	res, e := (&http.Client{Timeout: 20 * time.Second}).Do(req)
	if e != nil {
		t.Fatal(e)
	}
	defer res.Body.Close()
	b, e := io.ReadAll(io.LimitReader(res.Body, 32<<20))
	if e != nil {
		t.Fatal(e)
	}
	return res.StatusCode, b, res.Header
}

func jsonValue[T any](t *testing.T, b []byte) T {
	t.Helper()
	var out T
	if e := json.Unmarshal(b, &out); e != nil {
		t.Fatalf("JSON %q: %v", b, e)
	}
	return out
}
func requireStatus(t *testing.T, status, want int, b []byte) {
	t.Helper()
	if status != want {
		t.Fatalf("HTTP %d want %d: %s", status, want, b)
	}
}
func queryPath(endpoint, p string) string {
	return endpoint + "?path=" + url.QueryEscape(filepath.ToSlash(p))
}

func TestSFTPDirectoryCRUDAndPermissionErrors(t *testing.T) {
	f := newFixture(t)
	dir := filepath.Join(f.root, "数据 空格'目录")
	if e := os.Mkdir(dir, 0750); e != nil {
		t.Fatal(e)
	}
	for _, name := range []string{"b.txt", "A.txt", "aa.txt", ".隐藏"} {
		if e := os.WriteFile(filepath.Join(dir, name), []byte(name), 0640); e != nil {
			t.Fatal(e)
		}
	}
	if e := os.Mkdir(filepath.Join(dir, "empty"), 0750); e != nil {
		t.Fatal(e)
	}
	if e := os.Symlink("b.txt", filepath.Join(dir, "linked")); e != nil {
		t.Fatal(e)
	}
	status, b, _ := f.request(t, "GET", queryPath("/files/list", dir)+"&sort=name&order=desc", nil, nil)
	requireStatus(t, status, 200, b)
	list := jsonValue[struct {
		Items []Entry
		Total int
	}](t, b)
	if list.Total != 5 || list.Items[0].Type != "directory" {
		t.Fatalf("unexpected list %s", b)
	}
	status, b, _ = f.request(t, "GET", queryPath("/files/list", dir)+"&hidden=1&limit=2&offset=2", nil, nil)
	requireStatus(t, status, 200, b)
	list = jsonValue[struct {
		Items []Entry
		Total int
	}](t, b)
	if list.Total != 6 || len(list.Items) != 2 {
		t.Fatalf("pagination %s", b)
	}
	status, b, _ = f.request(t, "GET", queryPath("/files/stat", filepath.Join(dir, "linked")), nil, nil)
	requireStatus(t, status, 200, b)
	link := jsonValue[Entry](t, b)
	if link.Type != "symlink" || link.Link != "b.txt" {
		t.Fatalf("link metadata %s", b)
	}
	newDir := filepath.Join(dir, "new", "empty")
	status, b, _ = f.request(t, "POST", "/files/mkdir", map[string]any{"path": newDir}, nil)
	requireStatus(t, status, 200, b)
	status, b, _ = f.request(t, "POST", "/files/rename", map[string]any{"path": newDir, "target": newDir + "-renamed"}, nil)
	requireStatus(t, status, 200, b)
	status, b, _ = f.request(t, "POST", "/files/chmod", map[string]any{"path": filepath.Join(dir, "b.txt"), "mode": "600"}, nil)
	requireStatus(t, status, 200, b)
	info, e := os.Stat(filepath.Join(dir, "b.txt"))
	if e != nil || info.Mode().Perm() != 0600 {
		t.Fatalf("chmod failed: %v %#v", e, info)
	}
	status, b, _ = f.request(t, "POST", "/files/chmod", map[string]any{"path": filepath.Join(dir, "linked"), "mode": "600"}, nil)
	requireStatus(t, status, 400, b)
	status, b, _ = f.request(t, "POST", "/files/copy", map[string]any{"path": filepath.Join(dir, "b.txt"), "target": filepath.Join(dir, "copied.txt")}, nil)
	requireStatus(t, status, 200, b)
	copyData, e := os.ReadFile(filepath.Join(dir, "copied.txt"))
	if e != nil || string(copyData) != "b.txt" {
		t.Fatalf("copy content %q %v", copyData, e)
	}
	status, b, _ = f.request(t, "POST", "/files/copy", map[string]any{"path": filepath.Join(dir, "copied.txt"), "target": filepath.Join(dir, "moved.txt"), "move": true}, nil)
	requireStatus(t, status, 200, b)
	if _, e = os.Stat(filepath.Join(dir, "copied.txt")); !os.IsNotExist(e) {
		t.Fatal("move retained old file")
	}
	status, b, _ = f.request(t, "POST", "/files/remove", map[string]any{"paths": []string{filepath.Join(dir, "new")}, "recursive": true}, nil)
	requireStatus(t, status, 200, b)
	if _, e = os.Stat(filepath.Join(dir, "new")); !os.IsNotExist(e) {
		t.Fatal("recursive delete retained directory")
	}
	for _, p := range []string{"/", "/data", "/home/dev-lxh", "/proc/self"} {
		status, b, _ = f.request(t, "POST", "/files/remove", map[string]any{"paths": []string{p}, "recursive": true}, nil)
		requireStatus(t, status, 403, b)
	}
	status, b, _ = f.request(t, "GET", "/files/list?path=/tmp/../etc", nil, nil)
	requireStatus(t, status, 400, b)
	status, b, _ = f.request(t, "GET", queryPath("/files/stat", filepath.Join(dir, "missing")), nil, nil)
	requireStatus(t, status, 404, b)
}

func TestSFTPUploadOffsetsConflictsCancelAndRange(t *testing.T) {
	f := newFixture(t)
	destination := filepath.Join(f.root, "中文 文件'名.bin")
	content := bytes.Repeat([]byte("内容-0123456789\n"), 40000)
	status, b, _ := f.request(t, "POST", "/files/upload/init", map[string]any{"path": destination, "size": len(content), "policy": "ask"}, nil)
	requireStatus(t, status, 200, b)
	init := jsonValue[struct {
		ID     string
		Offset int64
		Path   string
	}](t, b)
	if init.ID == "" || init.Offset != 0 {
		t.Fatalf("init %s", b)
	}
	status, b, _ = f.request(t, "POST", "/files/upload/"+init.ID+"/commit", map[string]any{}, nil)
	requireStatus(t, status, 409, b)
	half := len(content) / 2
	status, b, _ = f.request(t, "PUT", "/files/upload/"+init.ID+"?offset=0", content[:half], nil)
	requireStatus(t, status, 200, b)
	status, b, _ = f.request(t, "PUT", "/files/upload/"+init.ID+"?offset=0", content[half:], nil)
	requireStatus(t, status, 409, b)
	status, b, _ = f.request(t, "GET", "/files/upload/"+init.ID, nil, nil)
	requireStatus(t, status, 200, b)
	state := jsonValue[struct{ Offset int64 }](t, b)
	if state.Offset != int64(half) {
		t.Fatalf("offset %s", b)
	}
	status, b, _ = f.request(t, "PUT", fmt.Sprintf("/files/upload/%s?offset=%d", init.ID, half), content[half:], nil)
	requireStatus(t, status, 200, b)
	status, b, _ = f.request(t, "POST", "/files/upload/"+init.ID+"/commit", map[string]any{}, nil)
	requireStatus(t, status, 200, b)
	got, e := os.ReadFile(destination)
	if e != nil || !bytes.Equal(got, content) {
		t.Fatalf("upload mismatch %v", e)
	}
	status, b, headers := f.request(t, "GET", queryPath("/files/download", destination), nil, map[string]string{"Range": "bytes=7-123"})
	requireStatus(t, status, 206, b)
	if !bytes.Equal(b, content[7:124]) || headers.Get("Content-Range") == "" {
		t.Fatal("incorrect ranged content")
	}
	status, b, _ = f.request(t, "POST", "/files/upload/init", map[string]any{"path": destination, "size": 3, "policy": "ask"}, nil)
	requireStatus(t, status, 409, b)
	status, b, _ = f.request(t, "POST", "/files/upload/init", map[string]any{"path": destination, "size": 3, "policy": "skip"}, nil)
	requireStatus(t, status, 200, b)
	if !jsonValue[struct{ Skipped bool }](t, b).Skipped {
		t.Fatalf("skip %s", b)
	}
	status, b, _ = f.request(t, "POST", "/files/upload/init", map[string]any{"path": destination, "size": 3, "policy": "rename"}, nil)
	requireStatus(t, status, 200, b)
	renamed := jsonValue[struct{ ID, Path string }](t, b)
	if renamed.Path == destination {
		t.Fatal("rename policy did not change destination")
	}
	status, b, _ = f.request(t, "PUT", "/files/upload/"+renamed.ID+"?offset=0", []byte("new"), nil)
	requireStatus(t, status, 200, b)
	status, b, _ = f.request(t, "POST", "/files/upload/"+renamed.ID+"/commit", map[string]any{}, nil)
	requireStatus(t, status, 200, b)
	if data, e := os.ReadFile(renamed.Path); e != nil || string(data) != "new" {
		t.Fatal("renamed upload missing")
	}
	status, b, _ = f.request(t, "POST", "/files/upload/init", map[string]any{"path": destination, "size": 3, "policy": "overwrite"}, nil)
	requireStatus(t, status, 200, b)
	overwrite := jsonValue[struct{ ID string }](t, b)
	status, b, _ = f.request(t, "PUT", "/files/upload/"+overwrite.ID+"?offset=0", []byte("new"), nil)
	requireStatus(t, status, 200, b)
	if e = os.WriteFile(destination, []byte("external change"), 0644); e != nil {
		t.Fatal(e)
	}
	status, b, _ = f.request(t, "POST", "/files/upload/"+overwrite.ID+"/commit", map[string]any{}, nil)
	requireStatus(t, status, 409, b)
	status, b, _ = f.request(t, "DELETE", "/files/upload/"+overwrite.ID, nil, nil)
	requireStatus(t, status, 200, b)
	cancelled := jsonValue[struct{ PartialPath string }](t, b)
	if _, e = os.Stat(cancelled.PartialPath); !os.IsNotExist(e) {
		t.Fatal("cancel should remove only own .part")
	}
	status, b, _ = f.request(t, "GET", "/files/upload/"+overwrite.ID, nil, nil)
	requireStatus(t, status, 404, b)
	status, b, _ = f.request(t, "GET", "/files/tasks", nil, nil)
	requireStatus(t, status, 200, b)
	tasks := jsonValue[struct{ Items []Task }](t, b)
	if len(tasks.Items) < 4 {
		t.Fatalf("task history %s", b)
	}
}

func TestSFTPArchivesPreserveContentsAndLinks(t *testing.T) {
	f := newFixture(t)
	root := filepath.Join(f.root, "资料")
	if e := os.MkdirAll(filepath.Join(root, "empty"), 0755); e != nil {
		t.Fatal(e)
	}
	if e := os.MkdirAll(filepath.Join(root, "nested"), 0755); e != nil {
		t.Fatal(e)
	}
	if e := os.WriteFile(filepath.Join(root, "nested", "file.txt"), []byte("file payload"), 0640); e != nil {
		t.Fatal(e)
	}
	if e := os.WriteFile(filepath.Join(root, ".hidden"), []byte("hidden payload"), 0600); e != nil {
		t.Fatal(e)
	}
	if e := os.Symlink("nested", filepath.Join(root, "link")); e != nil {
		t.Fatal(e)
	}
	paths, _ := json.Marshal([]string{root, filepath.Join(root, "nested")})
	status, b, _ := f.request(t, "GET", "/files/archive?format=zip&paths="+url.QueryEscape(string(paths)), nil, nil)
	requireStatus(t, status, 200, b)
	zr, e := zip.NewReader(bytes.NewReader(b), int64(len(b)))
	if e != nil {
		t.Fatal(e)
	}
	zipEntries := map[string][]byte{}
	zipLinks := false
	for _, entry := range zr.File {
		r, e := entry.Open()
		if e != nil {
			t.Fatal(e)
		}
		v, e := io.ReadAll(r)
		r.Close()
		if e != nil {
			t.Fatal(e)
		}
		zipEntries[entry.Name] = v
		if strings.HasSuffix(entry.Name, "/link") {
			zipLinks = entry.Mode()&os.ModeSymlink != 0
		}
	}
	if string(zipEntries["资料/nested/file.txt"]) != "file payload" || string(zipEntries["资料/.hidden"]) != "hidden payload" {
		t.Fatalf("archive lost content: %v", zipEntries)
	}
	if _, ok := zipEntries["资料/empty/"]; !ok {
		t.Fatal("empty directory missing")
	}
	if !zipLinks || string(zipEntries["资料/link"]) != "nested" {
		t.Fatal("symlink was followed or lost")
	}
	status, b, _ = f.request(t, "POST", "/files/archive", map[string]any{"paths": []string{root}, "format": "tar"}, nil)
	requireStatus(t, status, 200, b)
	tr := tar.NewReader(bytes.NewReader(b))
	tarFiles := map[string][]byte{}
	hasLink := false
	for {
		h, e := tr.Next()
		if e == io.EOF {
			break
		}
		if e != nil {
			t.Fatal(e)
		}
		v, e := io.ReadAll(tr)
		if e != nil {
			t.Fatal(e)
		}
		tarFiles[h.Name] = v
		if h.Name == "资料/link" {
			hasLink = h.Typeflag == tar.TypeSymlink && h.Linkname == "nested"
		}
	}
	if !hasLink || string(tarFiles["资料/nested/file.txt"]) != "file payload" {
		t.Fatalf("tar invalid %v", tarFiles)
	}
	f.service.mu.Lock()
	metadata := f.service.metadata
	f.service.mu.Unlock()
	if metadata != 0 {
		t.Fatalf("metadata leaked: %d", metadata)
	}
}

func TestSFTPBoundedLargeDirectoryAndArchivePreflight(t *testing.T) {
	f := newFixture(t)
	dir := filepath.Join(f.root, "large")
	if e := os.Mkdir(dir, 0755); e != nil {
		t.Fatal(e)
	}
	for i := 0; i < maxDirectoryEntries+1; i++ {
		name := fmt.Sprintf("%05d-%s", i, strings.Repeat("x", 200))
		if e := os.WriteFile(filepath.Join(dir, name), nil, 0644); e != nil {
			t.Fatal(e)
		}
	}
	status, b, _ := f.request(t, "GET", queryPath("/files/list", dir)+"&hidden=1&limit=200", nil, nil)
	requireStatus(t, status, 200, b)
	list := jsonValue[struct {
		Items   []Entry
		Total   int
		Limited bool
		Warning string
	}](t, b)
	if !list.Limited || list.Total > maxDirectoryEntries || len(list.Items) != 200 || list.Warning == "" {
		t.Fatalf("unbounded or unmarked list: %s", b)
	}
	paths, _ := json.Marshal([]string{dir})
	status, b, _ = f.request(t, "GET", "/files/archive?format=zip&paths="+url.QueryEscape(string(paths)), nil, nil)
	requireStatus(t, status, 422, b)
	f.service.mu.Lock()
	metadata := f.service.metadata
	f.service.mu.Unlock()
	if metadata != 0 {
		t.Fatalf("metadata leaked after budget rejection: %d", metadata)
	}
}

func TestSFTPRejectsMismatchedHostKey(t *testing.T) {
	f := newFixture(t)
	other, _ := key(t)
	wrong := filepath.Join(t.TempDir(), "wrong_hosts")
	if e := os.WriteFile(wrong, []byte(knownhosts.Line([]string{f.cfg.Host}, other.PublicKey())+"\n"), 0600); e != nil {
		t.Fatal(e)
	}
	cfg := f.cfg
	cfg.KnownHostsFile = wrong
	s := New(cfg)
	defer s.Close()
	_, _, e := s.acquire(context.Background())
	var ae *apiError
	if !errors.As(e, &ae) || ae.code != 502 {
		t.Fatalf("expected strict host-key failure, got %v", e)
	}
}

func TestDirectoryPacketLengthAndGlobalBudget(t *testing.T) {
	s := New(Config{})
	defer s.Close()
	var head [4]byte
	binary.BigEndian.PutUint32(head[:], maxPacket+1)
	d := &dirCursor{out: bytes.NewReader(head[:]), s: s, ctx: context.Background()}
	_, _, e := d.packet()
	var ae *apiError
	if !errors.As(e, &ae) || ae.code != 502 {
		t.Fatalf("oversized packet accepted: %v", e)
	}
	release, e := s.reserve(maxMetadata - 1)
	if e != nil {
		t.Fatal(e)
	}
	if _, e = s.reserve(2); !errors.As(e, &ae) || ae.code != 429 {
		t.Fatalf("budget exceeded without rejection: %v", e)
	}
	release()
	release()
	if s.metadata != 0 {
		t.Fatal("reservation double-release changed metadata")
	}
}

func TestArchiveRootNamesAndStableSort(t *testing.T) {
	roots := []string{"/one/a", "/two/a", "/three/a (2)"}
	names := archiveNames(roots)
	unique := map[string]bool{}
	for _, name := range names {
		if unique[name] {
			t.Fatalf("duplicate archive root %s", name)
		}
		unique[name] = true
	}
	for _, p := range []string{"/proc/self", "/sys/class", "/dev/fd"} {
		if _, e := normalizeRoots([]string{p}); e == nil {
			t.Fatalf("virtual subtree accepted %s", p)
		}
	}
	entries := []Entry{{Name: "a", Type: "file"}, {Name: "A", Type: "file"}, {Name: "z", Type: "directory"}}
	sortedEntries(entries, "name", "desc")
	if entries[0].Name != "z" || entries[1].Name != "a" || entries[2].Name != "A" {
		t.Fatalf("sort %v", entries)
	}
}

func TestCloseCancelsPendingHandshakeAndWaiters(t *testing.T) {
	_, private := key(t)
	dir := t.TempDir()
	kf := filepath.Join(dir, "key")
	if e := os.WriteFile(kf, private, 0600); e != nil {
		t.Fatal(e)
	}
	host, _ := key(t)
	ln, e := net.Listen("tcp", "127.0.0.1:0")
	if e != nil {
		t.Fatal(e)
	}
	defer ln.Close()
	kh := filepath.Join(dir, "known")
	os.WriteFile(kh, []byte(knownhosts.Line([]string{ln.Addr().String()}, host.PublicKey())), 0600)
	accepted := make(chan net.Conn, 1)
	go func() {
		c, e := ln.Accept()
		if e == nil {
			accepted <- c
		}
	}()
	s := New(Config{Host: ln.Addr().String(), User: "test", KeyFile: kf, KnownHostsFile: kh})
	finished := make(chan error, 1)
	go func() { _, _, e := s.acquire(context.Background()); finished <- e }()
	var raw net.Conn
	select {
	case raw = <-accepted:
	case <-time.After(time.Second):
		t.Fatal("did not connect")
	}
	defer raw.Close()
	if e = s.Close(); e != nil {
		t.Fatal(e)
	}
	select {
	case e := <-finished:
		if e == nil {
			t.Fatal("handshake unexpectedly succeeded")
		}
	case <-time.After(time.Second):
		t.Fatal("Close did not cancel handshake")
	}
	if e = s.Close(); e != nil {
		t.Fatal(e)
	}
}

func TestConcurrentUploadInitReservesOneTarget(t *testing.T) {
	f := newFixture(t)
	target := filepath.Join(f.root, "same-target.bin")
	start := make(chan struct{})
	type response struct {
		status int
		body   []byte
		err    error
	}
	results := make(chan response, 12)
	var wg sync.WaitGroup
	for i := 0; i < 12; i++ {
		wg.Add(1)
		go func() {
			defer wg.Done()
			<-start
			body, _ := json.Marshal(map[string]any{"path": target, "size": 3, "policy": "ask"})
			res, e := f.http.Client().Post(f.http.URL+"/api/v1/files/upload/init", "application/json", bytes.NewReader(body))
			if e != nil {
				results <- response{err: e}
				return
			}
			defer res.Body.Close()
			b, e := io.ReadAll(res.Body)
			results <- response{status: res.StatusCode, body: b, err: e}
		}()
	}
	close(start)
	wg.Wait()
	close(results)
	var id string
	success := 0
	for r := range results {
		if r.err != nil {
			t.Fatal(r.err)
		}
		if r.status == 200 {
			success++
			id = jsonValue[struct{ ID string }](t, r.body).ID
		} else if r.status != 409 {
			t.Fatalf("unexpected init: %d %s", r.status, r.body)
		}
	}
	if success != 1 {
		t.Fatalf("simultaneous upload sessions targeting same file: %d", success)
	}
	status, b, _ := f.request(t, "DELETE", "/files/upload/"+id, nil, nil)
	requireStatus(t, status, 200, b)
	f.service.mu.Lock()
	targets := len(f.service.targets)
	f.service.mu.Unlock()
	if targets != 0 {
		t.Fatal("cancel did not release target reservation")
	}
	status, b, _ = f.request(t, "POST", "/files/upload/init", map[string]any{"path": target, "size": 0, "policy": "ask"}, nil)
	requireStatus(t, status, 200, b)
	id = jsonValue[struct{ ID string }](t, b).ID
	status, b, _ = f.request(t, "POST", "/files/upload/"+id+"/commit", map[string]any{}, nil)
	requireStatus(t, status, 200, b)
	if info, e := os.Stat(target); e != nil || info.Size() != 0 {
		t.Fatal("empty-file upload failed")
	}
}

type failedBody struct{}

func (failedBody) Read([]byte) (int, error) { return 0, io.ErrUnexpectedEOF }

func TestPartialUploadBodyCanResumeAtAcknowledgedOffset(t *testing.T) {
	f := newFixture(t)
	target := filepath.Join(f.root, "partial.bin")
	content := bytes.Repeat([]byte("payload"), 10000)
	status, b, _ := f.request(t, "POST", "/files/upload/init", map[string]any{"path": target, "size": len(content)}, nil)
	requireStatus(t, status, 200, b)
	id := jsonValue[struct{ ID string }](t, b).ID
	n := len(content) / 2
	req := httptest.NewRequest("PUT", "/api/v1/files/upload/"+id+"?offset=0", io.MultiReader(bytes.NewReader(content[:n]), failedBody{}))
	req.ContentLength = int64(len(content))
	recorder := httptest.NewRecorder()
	f.http.Config.Handler.ServeHTTP(recorder, req)
	if recorder.Code < 400 {
		t.Fatal("incomplete body was reported successful")
	}
	status, b, _ = f.request(t, "GET", "/files/upload/"+id, nil, nil)
	requireStatus(t, status, 200, b)
	offset := jsonValue[struct{ Offset int64 }](t, b).Offset
	if offset != int64(n) {
		t.Fatalf("incorrect resumable offset %d want %d", offset, n)
	}
	status, b, _ = f.request(t, "PUT", fmt.Sprintf("/files/upload/%s?offset=%d", id, offset), content[n:], nil)
	requireStatus(t, status, 200, b)
	status, b, _ = f.request(t, "POST", "/files/upload/"+id+"/commit", map[string]any{}, nil)
	requireStatus(t, status, 200, b)
	got, e := os.ReadFile(target)
	if e != nil || !bytes.Equal(got, content) {
		t.Fatal("resumed upload does not match source")
	}
}

func TestCloseWakesAllPoolWaiters(t *testing.T) {
	s := New(Config{})
	for i := 0; i < 3; i++ {
		s.connections[&connection{}] = true
	}
	var wg sync.WaitGroup
	results := make(chan error, 6)
	for i := 0; i < 6; i++ {
		wg.Add(1)
		go func() { defer wg.Done(); _, _, e := s.acquire(context.Background()); results <- e }()
	}
	if e := s.Close(); e != nil {
		t.Fatal(e)
	}
	done := make(chan struct{})
	go func() { wg.Wait(); close(done) }()
	select {
	case <-done:
	case <-time.After(time.Second):
		t.Fatal("closed service left pool waiters blocked")
	}
	close(results)
	for e := range results {
		if e == nil {
			t.Fatal("closed pool accepted a new request")
		}
	}
}
