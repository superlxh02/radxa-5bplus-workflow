package files

import (
	"fmt"
	"io"
	"net/http"
	"os"
	"path"
	"strconv"
	"sync"
	"time"
)

type upload struct {
	mu                               sync.Mutex
	id, path, part, policy, previous string
	size, offset                     int64
	modified                         time.Time
	closed                           bool
}

func (s *Service) uploadInit(w http.ResponseWriter, r *http.Request) {
	var q struct {
		Path     string `json:"path"`
		Size     int64  `json:"size"`
		Modified string `json:"modified"`
		Policy   string `json:"policy"`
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
	if q.Size < 0 {
		writeErr(w, fail(400, "文件大小不能为负数"))
		return
	}
	if q.Policy == "" {
		q.Policy = "ask"
	}
	switch q.Policy {
	case "ask", "skip", "rename", "overwrite":
	default:
		writeErr(w, fail(400, "无效的同名文件策略"))
		return
	}
	c, done, e := s.acquire(r.Context())
	if e != nil {
		writeErr(w, e)
		return
	}
	defer done()
	existing, e := c.client.Lstat(p)
	if e != nil && !os.IsNotExist(e) {
		writeErr(w, e)
		return
	}
	previous := ""
	if e == nil {
		if !existing.Mode().IsRegular() {
			writeErr(w, fail(409, "同名目标不是普通文件，不能覆盖"))
			return
		}
		switch q.Policy {
		case "ask":
			writeErr(w, fail(409, "目标文件已存在，请选择跳过、重命名或覆盖"))
			return
		case "skip":
			jsonOut(w, map[string]any{"skipped": true, "path": p, "offset": q.Size})
			return
		case "rename":
			ext := path.Ext(p)
			base := p[:len(p)-len(ext)]
			found := false
			for n := 1; n <= 1000; n++ {
				candidate := fmt.Sprintf("%s (%d)%s", base, n, ext)
				if _, e = c.client.Lstat(candidate); os.IsNotExist(e) {
					p = candidate
					found = true
					break
				} else if e != nil {
					writeErr(w, e)
					return
				}
			}
			if !found {
				writeErr(w, fail(409, "重命名候选已用完"))
				return
			}
		case "overwrite":
			if _, ok := c.client.HasExtension("posix-rename@openssh.com"); !ok {
				writeErr(w, fail(501, "服务端不支持原子覆盖，请选择重命名"))
				return
			}
			previous = fingerprints(existing)
		}
	}
	s.mu.Lock()
	if s.targets[p] {
		s.mu.Unlock()
		writeErr(w, fail(409, "此目标已有上传任务"))
		return
	}
	s.targets[p] = true
	s.mu.Unlock()
	installed := false
	defer func() {
		if !installed {
			s.mu.Lock()
			delete(s.targets, p)
			s.mu.Unlock()
		}
	}()
	id, e := s.newTask(path.Base(p), "upload", "browser", p, q.Size)
	if e != nil {
		writeErr(w, e)
		return
	}
	part := path.Join(path.Dir(p), ".rock-panel-"+id+".part")
	f, e := c.client.OpenFile(part, os.O_WRONLY|os.O_CREATE|os.O_EXCL)
	if e != nil {
		s.taskStatus(id, "error", e)
		writeErr(w, e)
		return
	}
	if e = f.Close(); e != nil {
		s.taskStatus(id, "error", e)
		writeErr(w, e)
		return
	}
	u := &upload{id: id, path: p, part: part, size: q.Size, policy: q.Policy, previous: previous}
	if q.Modified != "" {
		u.modified, _ = time.Parse(time.RFC3339Nano, q.Modified)
	}
	s.mu.Lock()
	s.uploads[id] = u
	installed = true
	s.mu.Unlock()
	jsonOut(w, map[string]any{"id": id, "offset": 0, "path": p})
}

func (s *Service) getUpload(id string) (*upload, error) {
	s.mu.Lock()
	u := s.uploads[id]
	s.mu.Unlock()
	if u == nil {
		return nil, fail(404, "上传任务不存在或服务已重启，请重新选择源文件")
	}
	return u, nil
}
func (s *Service) uploadStatus(w http.ResponseWriter, r *http.Request) {
	u, e := s.getUpload(r.PathValue("id"))
	if e != nil {
		writeErr(w, e)
		return
	}
	u.mu.Lock()
	defer u.mu.Unlock()
	jsonOut(w, map[string]any{"id": u.id, "path": u.path, "offset": u.offset, "size": u.size, "closed": u.closed})
}

func (s *Service) uploadChunk(w http.ResponseWriter, r *http.Request) {
	u, e := s.getUpload(r.PathValue("id"))
	if e != nil {
		writeErr(w, e)
		return
	}
	u.mu.Lock()
	defer u.mu.Unlock()
	if u.closed {
		writeErr(w, fail(409, "上传任务已关闭"))
		return
	}
	offset, e := strconv.ParseInt(r.URL.Query().Get("offset"), 10, 64)
	if e != nil || offset != u.offset {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(409)
		jsonOut(w, map[string]any{"error": "上传偏移不匹配，请同步任务状态后重试", "offset": u.offset})
		return
	}
	if r.ContentLength > maxChunk || r.ContentLength < 0 {
		writeErr(w, fail(400, "上传块需要明确长度且不能超过 8 MiB"))
		return
	}
	if r.ContentLength > u.size-u.offset {
		writeErr(w, fail(400, "上传块超过声明的文件大小"))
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
	f, e := c.client.OpenFile(u.part, os.O_WRONLY)
	if e != nil {
		writeErr(w, e)
		return
	}
	defer f.Close()
	info, e := f.Stat()
	if e != nil {
		writeErr(w, e)
		return
	}
	if info.Size() != u.offset {
		writeErr(w, fail(409, "远端临时文件大小变化，不能继续追加"))
		return
	}
	if _, e = f.Seek(u.offset, io.SeekStart); e != nil {
		writeErr(w, e)
		return
	}
	s.taskStatus(u.id, "running", nil)
	n, e := io.CopyBuffer(progressWriter{f, s, u.id}, io.LimitReader(r.Body, r.ContentLength), make([]byte, bufferSize))
	u.offset += n
	if e != nil || n != r.ContentLength {
		if e == nil {
			e = io.ErrUnexpectedEOF
		}
		s.taskStatus(u.id, "paused", e)
		writeErr(w, e)
		return
	}
	jsonOut(w, map[string]any{"offset": u.offset})
}

func (s *Service) uploadCommit(w http.ResponseWriter, r *http.Request) {
	u, e := s.getUpload(r.PathValue("id"))
	if e != nil {
		writeErr(w, e)
		return
	}
	u.mu.Lock()
	defer u.mu.Unlock()
	if u.closed {
		writeErr(w, fail(409, "上传任务已关闭"))
		return
	}
	if u.offset != u.size {
		writeErr(w, fail(409, "文件尚未上传完整"))
		return
	}
	c, done, e := s.acquire(r.Context())
	if e != nil {
		writeErr(w, e)
		return
	}
	defer done()
	info, e := c.client.Lstat(u.part)
	if e != nil {
		writeErr(w, e)
		return
	}
	if !info.Mode().IsRegular() || info.Size() != u.size {
		writeErr(w, fail(409, "临时文件大小或类型校验失败"))
		return
	}
	existing, err := c.client.Lstat(u.path)
	if err != nil && !os.IsNotExist(err) {
		writeErr(w, err)
		return
	}
	if u.previous != "" {
		if err != nil || fingerprints(existing) != u.previous {
			writeErr(w, fail(409, "上传期间目标已变化，请保留临时文件并重新确认"))
			return
		}
		e = c.client.PosixRename(u.part, u.path)
	} else {
		if err == nil {
			writeErr(w, fail(409, "上传期间出现同名文件，未覆盖"))
			return
		}
		e = c.client.Rename(u.part, u.path)
	}
	if e != nil {
		s.taskStatus(u.id, "error", e)
		writeErr(w, e)
		return
	}
	u.closed = true
	if !u.modified.IsZero() {
		c.client.Chtimes(u.path, u.modified, u.modified)
	}
	s.taskStatus(u.id, "completed", nil)
	s.mu.Lock()
	delete(s.uploads, u.id)
	delete(s.targets, u.path)
	s.mu.Unlock()
	jsonOut(w, map[string]any{"ok": true, "path": u.path, "size": u.size})
}

func (s *Service) uploadCancel(w http.ResponseWriter, r *http.Request) {
	u, e := s.getUpload(r.PathValue("id"))
	if e != nil {
		writeErr(w, e)
		return
	}
	u.mu.Lock()
	defer u.mu.Unlock()
	if u.closed {
		writeErr(w, fail(409, "任务已关闭"))
		return
	}
	keep := r.URL.Query().Get("keep") == "1"
	if !keep {
		c, done, e := s.acquire(r.Context())
		if e != nil {
			writeErr(w, e)
			return
		}
		defer done()
		if e = c.client.Remove(u.part); e != nil && !os.IsNotExist(e) {
			writeErr(w, e)
			return
		}
	}
	u.closed = true
	s.taskStatus(u.id, "cancelled", nil)
	s.mu.Lock()
	delete(s.uploads, u.id)
	delete(s.targets, u.path)
	s.mu.Unlock()
	jsonOut(w, map[string]any{"ok": true, "kept": keep, "partialPath": u.part})
}
