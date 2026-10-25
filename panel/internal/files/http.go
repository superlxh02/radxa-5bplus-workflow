package files

import (
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"io"
	"mime"
	"net/http"
	"os"
	"path"
	"strconv"
	"strings"
	"time"
)

func (s *Service) list(w http.ResponseWriter, r *http.Request) {
	p, e := cleanPath(r.URL.Query().Get("path"))
	if e != nil {
		writeErr(w, e)
		return
	}
	c, done, e := s.acquire(r.Context())
	if e != nil {
		writeErr(w, e)
		return
	}
	defer done()
	d, e := s.cursor(r.Context(), c)
	if e != nil {
		writeErr(w, e)
		return
	}
	defer d.Close()
	items := make([]Entry, 0, 200)
	var reservations []func()
	defer func() {
		for _, release := range reservations {
			release()
		}
	}()
	limited := false
	hidden := r.URL.Query().Get("hidden") == "1"
	stop := errors.New("directory entry budget")
	e = d.each(p, func(i os.FileInfo) error {
		if !hidden && strings.HasPrefix(i.Name(), ".") {
			return nil
		}
		if len(items) >= maxDirectoryEntries {
			limited = true
			return stop
		}
		item := entry(path.Join(p, i.Name()), i)
		release, e := s.reserve(int64(512 + len(item.Name)*2 + len(item.Path)*2))
		if e != nil {
			limited = true
			return stop
		}
		reservations = append(reservations, release)
		items = append(items, item)
		return nil
	})
	if e != nil && !errors.Is(e, stop) {
		writeErr(w, e)
		return
	}
	sortedEntries(items, r.URL.Query().Get("sort"), r.URL.Query().Get("order"))
	total := len(items)
	offset := intQuery(r, "offset", 0, 0, total)
	limit := intQuery(r, "limit", 200, 1, 200)
	end := offset + limit
	if end > total {
		end = total
	}
	result := map[string]any{"path": p, "parent": path.Dir(p), "items": items[offset:end], "total": total, "limited": limited}
	if limited {
		result["warning"] = "目录超过当前条目或内存预算，仅显示有界列表；请缩小路径范围或下载流式 TAR"
	}
	jsonOut(w, result)
}

func (s *Service) stat(w http.ResponseWriter, r *http.Request) {
	p, e := cleanPath(r.URL.Query().Get("path"))
	if e != nil {
		writeErr(w, e)
		return
	}
	c, done, e := s.acquire(r.Context())
	if e != nil {
		writeErr(w, e)
		return
	}
	defer done()
	i, e := c.client.Lstat(p)
	if e != nil {
		writeErr(w, e)
		return
	}
	item := entry(p, i)
	if item.Type == "symlink" {
		item.Link, _ = c.client.ReadLink(p)
	}
	jsonOut(w, item)
}

func (s *Service) mkdir(w http.ResponseWriter, r *http.Request) {
	var q struct {
		Path string `json:"path"`
	}
	if e := decode(r, &q); e != nil {
		writeErr(w, e)
		return
	}
	p, e := mutationPath(q.Path, false)
	if e != nil {
		writeErr(w, e)
		return
	}
	c, done, e := s.acquire(r.Context())
	if e != nil {
		writeErr(w, e)
		return
	}
	defer done()
	if e = c.client.MkdirAll(p); e != nil {
		writeErr(w, e)
		return
	}
	jsonOut(w, map[string]any{"ok": true, "path": p})
}

func (s *Service) rename(w http.ResponseWriter, r *http.Request) {
	var q struct {
		Path   string `json:"path"`
		Target string `json:"target"`
	}
	if e := decode(r, &q); e != nil {
		writeErr(w, e)
		return
	}
	p, e := mutationPath(q.Path, true)
	if e != nil {
		writeErr(w, e)
		return
	}
	target, e := mutationPath(q.Target, false)
	if e != nil {
		writeErr(w, e)
		return
	}
	if target == p || strings.HasPrefix(target, p+"/") {
		writeErr(w, fail(400, "目标不能等于源路径或位于源目录内"))
		return
	}
	c, done, e := s.acquire(r.Context())
	if e != nil {
		writeErr(w, e)
		return
	}
	defer done()
	if _, e = c.client.Lstat(target); e == nil {
		writeErr(w, fail(409, "目标已存在"))
		return
	} else if !os.IsNotExist(e) {
		writeErr(w, e)
		return
	}
	if e = c.client.Rename(p, target); e != nil {
		writeErr(w, e)
		return
	}
	jsonOut(w, map[string]any{"ok": true, "path": target})
}

func (s *Service) chmod(w http.ResponseWriter, r *http.Request) {
	var q struct {
		Path string `json:"path"`
		Mode string `json:"mode"`
	}
	if e := decode(r, &q); e != nil {
		writeErr(w, e)
		return
	}
	p, e := mutationPath(q.Path, false)
	if e != nil {
		writeErr(w, e)
		return
	}
	mode, e := strconv.ParseUint(q.Mode, 8, 32)
	if e != nil || mode > 0777 {
		writeErr(w, fail(400, "权限应为 000–777 的八进制数字"))
		return
	}
	c, done, e := s.acquire(r.Context())
	if e != nil {
		writeErr(w, e)
		return
	}
	defer done()
	i, e := c.client.Lstat(p)
	if e != nil {
		writeErr(w, e)
		return
	}
	if i.Mode()&os.ModeSymlink != 0 {
		writeErr(w, fail(400, "不通过符号链接修改目标权限"))
		return
	}
	if e = c.client.Chmod(p, os.FileMode(mode)); e != nil {
		writeErr(w, e)
		return
	}
	jsonOut(w, map[string]bool{"ok": true})
}

func (s *Service) remove(w http.ResponseWriter, r *http.Request) {
	var q struct {
		Paths     []string `json:"paths"`
		Recursive bool     `json:"recursive"`
	}
	if e := decode(r, &q); e != nil {
		writeErr(w, e)
		return
	}
	if len(q.Paths) == 0 || len(q.Paths) > 100 {
		writeErr(w, fail(400, "请选择 1–100 项"))
		return
	}
	for i, p := range q.Paths {
		var e error
		q.Paths[i], e = mutationPath(p, true)
		if e != nil {
			writeErr(w, e)
			return
		}
	}
	c, done, e := s.acquire(r.Context())
	if e != nil {
		writeErr(w, e)
		return
	}
	defer done()
	count := 0
	d, e := s.cursor(r.Context(), c)
	if e != nil {
		writeErr(w, e)
		return
	}
	defer d.Close()
	for _, p := range q.Paths {
		if e = s.removePath(r.Context(), c, d, p, q.Recursive, 0, &count); e != nil {
			writeErr(w, e)
			return
		}
	}
	jsonOut(w, map[string]any{"ok": true, "removed": count})
}

func (s *Service) removePath(ctx context.Context, c *connection, d *dirCursor, p string, recursive bool, depth int, count *int) error {
	if e := ctx.Err(); e != nil {
		return e
	}
	if depth > 128 || *count >= 100000 {
		return fail(422, "递归删除超过单次范围上限")
	}
	i, e := c.client.Lstat(p)
	if e != nil {
		return e
	}
	if i.IsDir() {
		if recursive {
			if e = d.each(p, func(child os.FileInfo) error {
				return s.removePath(ctx, c, d, path.Join(p, child.Name()), true, depth+1, count)
			}); e != nil {
				return e
			}
		}
		e = c.client.RemoveDirectory(p)
	} else {
		e = c.client.Remove(p)
	}
	if e == nil {
		*count++
	}
	return e
}

func (s *Service) copy(w http.ResponseWriter, r *http.Request) {
	var q struct {
		Path   string `json:"path"`
		Target string `json:"target"`
		Move   bool   `json:"move"`
	}
	if e := decode(r, &q); e != nil {
		writeErr(w, e)
		return
	}
	p, e := cleanPath(q.Path)
	if q.Move {
		p, e = mutationPath(q.Path, true)
	}
	if e != nil {
		writeErr(w, e)
		return
	}
	target, e := mutationPath(q.Target, false)
	if e != nil {
		writeErr(w, e)
		return
	}
	if target == p || strings.HasPrefix(target, p+"/") {
		writeErr(w, fail(400, "目标不能等于源路径或位于源目录内"))
		return
	}
	slot, e := s.slot(r.Context())
	if e != nil {
		writeErr(w, e)
		return
	}
	defer slot()
	c, done, e := s.acquire(r.Context())
	if e != nil {
		writeErr(w, e)
		return
	}
	defer done()
	if _, e = c.client.Lstat(target); e == nil {
		writeErr(w, fail(409, "目标已存在"))
		return
	} else if !os.IsNotExist(e) {
		writeErr(w, e)
		return
	}
	if q.Move {
		if e = c.client.Rename(p, target); e == nil {
			jsonOut(w, map[string]bool{"ok": true})
			return
		}
	}
	id, e := s.newTask(path.Base(p), "remote", p, target, 0)
	if e != nil {
		writeErr(w, e)
		return
	}
	count := 0
	e = s.walk(r.Context(), c, []string{p}, func(src string, i os.FileInfo, depth int) error {
		count++
		if count > 100000 {
			return fail(422, "复制超过单次条目上限")
		}
		rel := strings.TrimPrefix(src, p)
		dst := target + rel
		if i.IsDir() {
			return c.client.Mkdir(dst)
		}
		if i.Mode()&os.ModeSymlink != 0 {
			link, e := c.client.ReadLink(src)
			if e != nil {
				return e
			}
			return c.client.Symlink(link, dst)
		}
		if !i.Mode().IsRegular() {
			return fail(422, "不能复制设备、套接字或其他特殊文件")
		}
		return s.copyFile(r.Context(), c, src, dst, i, id)
	})
	if e == nil && q.Move {
		d, err := s.cursor(r.Context(), c)
		if err != nil {
			e = err
		} else {
			n := 0
			e = s.removePath(r.Context(), c, d, p, true, 0, &n)
			d.Close()
		}
	}
	if e != nil {
		s.taskStatus(id, "error", e)
		writeErr(w, e)
		return
	}
	s.taskStatus(id, "completed", nil)
	jsonOut(w, map[string]any{"ok": true, "taskId": id})
}

func (s *Service) copyFile(ctx context.Context, c *connection, src, dst string, i os.FileInfo, id string) error {
	in, e := c.client.Open(src)
	if e != nil {
		return e
	}
	defer in.Close()
	out, e := c.client.OpenFile(dst, os.O_WRONLY|os.O_CREATE|os.O_EXCL)
	if e != nil {
		return e
	}
	h := sha256.New()
	n, e := io.CopyBuffer(progressWriter{out, s, id}, io.TeeReader(&contextReader{ctx, in}, h), make([]byte, bufferSize))
	closeErr := out.Close()
	if e != nil {
		return e
	}
	if closeErr != nil {
		return closeErr
	}
	if n != i.Size() {
		return fail(409, "复制期间源文件大小变化，源文件已保留")
	}
	verify, e := c.client.Open(dst)
	if e != nil {
		return e
	}
	check := sha256.New()
	_, e = io.CopyBuffer(check, &contextReader{ctx, verify}, make([]byte, bufferSize))
	verify.Close()
	if e != nil {
		return e
	}
	if !bytesEqual(h.Sum(nil), check.Sum(nil)) {
		return fail(409, "复制校验失败，源文件已保留")
	}
	c.client.Chmod(dst, i.Mode().Perm())
	c.client.Chtimes(dst, i.ModTime(), i.ModTime())
	return nil
}
func bytesEqual(a, b []byte) bool {
	if len(a) != len(b) {
		return false
	}
	var z byte
	for i := range a {
		z |= a[i] ^ b[i]
	}
	return z == 0
}

type contextReader struct {
	ctx context.Context
	r   io.Reader
}

func (c *contextReader) Read(b []byte) (int, error) {
	if e := c.ctx.Err(); e != nil {
		return 0, e
	}
	return c.r.Read(b)
}

func (s *Service) download(w http.ResponseWriter, r *http.Request) {
	p, e := cleanPath(r.URL.Query().Get("path"))
	if e != nil {
		writeErr(w, e)
		return
	}
	slot, e := s.slot(r.Context())
	if e != nil {
		writeErr(w, e)
		return
	}
	defer slot()
	c, done, e := s.acquire(r.Context())
	if e != nil {
		writeErr(w, e)
		return
	}
	defer done()
	i, e := c.client.Lstat(p)
	if e != nil {
		writeErr(w, e)
		return
	}
	if !i.Mode().IsRegular() {
		writeErr(w, fail(400, "请选择普通文件；目录或符号链接请使用归档下载"))
		return
	}
	f, e := c.client.Open(p)
	if e != nil {
		writeErr(w, e)
		return
	}
	defer f.Close()
	id, e := s.newTask(i.Name(), "download", p, "browser", i.Size())
	if e != nil {
		writeErr(w, e)
		return
	}
	w.Header().Set("Content-Type", "application/octet-stream")
	w.Header().Set("Content-Disposition", mime.FormatMediaType("attachment", map[string]string{"filename": i.Name()}))
	w.Header().Set("ETag", fmt.Sprintf("\"%x-%x\"", i.Size(), i.ModTime().UnixNano()))
	w.Header().Set("X-Transfer-ID", id)
	w.Header().Set("Cache-Control", "no-store")
	// ServeContent handles bounded seeks and conditional HTTP Range without a Blob.
	reader := &trackingReadSeeker{ReadSeeker: f, s: s, id: id, ctx: r.Context()}
	http.ServeContent(w, r, i.Name(), i.ModTime(), reader)
	if reader.err != nil {
		s.taskStatus(id, "error", reader.err)
	} else if r.Context().Err() != nil {
		s.taskStatus(id, "cancelled", r.Context().Err())
	} else {
		s.taskStatus(id, "completed", nil)
	}
}

type trackingReadSeeker struct {
	io.ReadSeeker
	s   *Service
	id  string
	ctx context.Context
	err error
}

func (t *trackingReadSeeker) Read(b []byte) (int, error) {
	if e := t.ctx.Err(); e != nil {
		t.err = e
		return 0, e
	}
	if len(b) > bufferSize {
		b = b[:bufferSize]
	}
	n, e := t.ReadSeeker.Read(b)
	t.s.taskProgress(t.id, int64(n))
	if e != nil && e != io.EOF {
		t.err = e
	}
	return n, e
}

// Keep long-lived file handlers independent of metadata response timeouts.
var _ = time.Second
