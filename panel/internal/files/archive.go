package files

import (
	"archive/tar"
	"archive/zip"
	"context"
	"encoding/json"
	"fmt"
	"io"
	"mime"
	"net/http"
	"os"
	"path"
	"sort"
	"strings"
	"time"
)

type archiveRequest struct {
	Paths  []string `json:"paths"`
	Format string   `json:"format"`
}

func normalizeRoots(paths []string) ([]string, error) {
	if len(paths) == 0 || len(paths) > 100 {
		return nil, fail(400, "请选择 1–100 个下载对象")
	}
	roots := make([]string, 0, len(paths))
	for _, p := range paths {
		v, e := cleanPath(p)
		if e != nil {
			return nil, e
		}
		if v == "/" || v == "/proc" || strings.HasPrefix(v, "/proc/") || v == "/sys" || strings.HasPrefix(v, "/sys/") || v == "/dev" || strings.HasPrefix(v, "/dev/") {
			return nil, fail(400, "请下载具体目录，不能归档整个系统或内核目录")
		}
		roots = append(roots, v)
	}
	sort.Slice(roots, func(i, j int) bool {
		if len(roots[i]) == len(roots[j]) {
			return roots[i] < roots[j]
		}
		return len(roots[i]) < len(roots[j])
	})
	out := make([]string, 0, len(roots))
	for _, p := range roots {
		covered := false
		for _, parent := range out {
			if p == parent || strings.HasPrefix(p, parent+"/") {
				covered = true
				break
			}
		}
		if !covered {
			out = append(out, p)
		}
	}
	return out, nil
}

func archiveNames(roots []string) map[string]string {
	names := map[string]string{}
	seen := map[string]bool{}
	for _, p := range roots {
		base := path.Base(p)
		name := base
		for n := 2; seen[name]; n++ {
			name = fmt.Sprintf("%s (%d)", base, n)
		}
		seen[name] = true
		names[p] = name
	}
	return names
}
func safeArchiveName(p string, roots []string, names map[string]string) (string, error) {
	var name string
	for _, root := range roots {
		if p == root || strings.HasPrefix(p, root+"/") {
			name = names[root] + strings.TrimPrefix(p, root)
			break
		}
	}
	if name == "" || strings.HasPrefix(name, "/") || path.Clean(name) != name || strings.Contains(name, "\\") {
		return "", fail(422, "归档中有不安全或不兼容的路径，请单独下载该文件")
	}
	for _, part := range strings.Split(name, "/") {
		if part == ".." || part == "." || strings.Contains(part, ":") {
			return "", fail(422, "归档路径无法安全跨系统提取")
		}
	}
	return name, nil
}

func (s *Service) archive(w http.ResponseWriter, r *http.Request) {
	var q archiveRequest
	if r.Method == http.MethodGet {
		if e := json.Unmarshal([]byte(r.URL.Query().Get("paths")), &q.Paths); e != nil {
			writeErr(w, fail(400, "无效的归档路径清单"))
			return
		}
		q.Format = r.URL.Query().Get("format")
	} else {
		if e := decode(r, &q); e != nil {
			writeErr(w, e)
			return
		}
	}
	if q.Format == "" {
		q.Format = "zip"
	}
	if q.Format != "zip" && q.Format != "tar" {
		writeErr(w, fail(400, "归档格式需要 zip 或 tar"))
		return
	}
	roots, e := normalizeRoots(q.Paths)
	if e != nil {
		writeErr(w, e)
		return
	}
	names := archiveNames(roots)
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
	var count int
	var metadata, total int64
	// ZIP retains its central directory until Close. Count and budget it before
	// sending headers; TAR has no central directory and does not prewalk a tree.
	if q.Format == "zip" {
		e = s.walk(r.Context(), c, roots, func(p string, i os.FileInfo, depth int) error {
			name, e := safeArchiveName(p, roots, names)
			if e != nil {
				return e
			}
			if !i.Mode().IsRegular() && !i.IsDir() && i.Mode()&os.ModeSymlink == 0 {
				return fail(422, "归档包含设备、套接字或其他特殊文件")
			}
			count++
			metadata += int64(512 + len(name)*3)
			if count > maxArchiveEntries || metadata > maxArchiveMetadata {
				return fail(422, "ZIP 条目或索引预算超限，请拆分下载或改用 TAR")
			}
			if i.Mode().IsRegular() {
				total += i.Size()
			}
			return nil
		})
		if e != nil {
			writeErr(w, e)
			return
		}
	}
	release, e := s.reserve(metadata)
	if e != nil {
		writeErr(w, e)
		return
	}
	defer release()
	filename := "download." + q.Format
	if len(roots) == 1 {
		filename = path.Base(roots[0]) + "." + q.Format
	}
	id, e := s.newTask(filename, "download", strings.Join(roots, ", "), "browser", total)
	if e != nil {
		writeErr(w, e)
		return
	}
	w.Header().Set("Content-Disposition", mime.FormatMediaType("attachment", map[string]string{"filename": filename}))
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("X-Transfer-ID", id)
	if q.Format == "zip" {
		w.Header().Set("Content-Type", "application/zip")
	} else {
		w.Header().Set("Content-Type", "application/x-tar")
	}
	if q.Format == "zip" {
		e = s.streamZip(r.Context(), w, c, roots, names, id, count, metadata)
	} else {
		e = s.streamTar(r.Context(), w, c, roots, names, id)
	}
	if e != nil {
		s.taskStatus(id, "error", e)
		panic(http.ErrAbortHandler)
	}
	s.taskStatus(id, "completed", nil)
}

func (s *Service) streamZip(ctx context.Context, w io.Writer, c *connection, roots []string, names map[string]string, id string, expectedCount int, expectedMetadata int64) error {
	zw := zip.NewWriter(w)
	count := 0
	var metadata int64
	err := s.walk(ctx, c, roots, func(p string, i os.FileInfo, depth int) error {
		name, e := safeArchiveName(p, roots, names)
		if e != nil {
			return e
		}
		count++
		metadata += int64(512 + len(name)*3)
		if count > expectedCount || metadata > expectedMetadata {
			return fail(409, "预检后目录发生变化，归档已中止，请重试或使用 TAR")
		}
		header, e := zip.FileInfoHeader(i)
		if e != nil {
			return e
		}
		header.Name = name
		header.Method = zip.Store
		if i.IsDir() {
			header.Name += "/"
		}
		if !i.Mode().IsRegular() && !i.IsDir() && i.Mode()&os.ModeSymlink == 0 {
			return fail(422, "不能归档特殊文件")
		}
		out, e := zw.CreateHeader(header)
		if e != nil {
			return e
		}
		if i.IsDir() {
			return nil
		}
		if i.Mode()&os.ModeSymlink != 0 {
			link, e := c.client.ReadLink(p)
			if e != nil {
				return e
			}
			_, e = io.WriteString(out, link)
			return e
		}
		return s.archiveFile(ctx, c, p, i, out, id)
	})
	if err != nil {
		return err
	}
	if count != expectedCount {
		return fail(409, "预检后目录条目发生变化，归档已中止")
	}
	return zw.Close()
}

func (s *Service) streamTar(ctx context.Context, w io.Writer, c *connection, roots []string, names map[string]string, id string) error {
	tw := tar.NewWriter(w)
	err := s.walk(ctx, c, roots, func(p string, i os.FileInfo, depth int) error {
		name, e := safeArchiveName(p, roots, names)
		if e != nil {
			return e
		}
		link := ""
		if i.Mode()&os.ModeSymlink != 0 {
			link, e = c.client.ReadLink(p)
			if e != nil {
				return e
			}
		}
		if !i.Mode().IsRegular() && !i.IsDir() && i.Mode()&os.ModeSymlink == 0 {
			return fail(422, "不能归档设备、套接字或其他特殊文件")
		}
		header, e := tar.FileInfoHeader(i, link)
		if e != nil {
			return e
		}
		header.Name = name
		if i.IsDir() {
			header.Name += "/"
		}
		en := entry(p, i)
		header.Uid = int(en.UID)
		header.Gid = int(en.GID)
		if e = tw.WriteHeader(header); e != nil {
			return e
		}
		if i.Mode().IsRegular() {
			return s.archiveFile(ctx, c, p, i, tw, id)
		}
		return nil
	})
	if err != nil {
		return err
	}
	return tw.Close()
}

func (s *Service) archiveFile(ctx context.Context, c *connection, p string, i os.FileInfo, out io.Writer, id string) error {
	f, e := c.client.Open(p)
	if e != nil {
		return e
	}
	defer f.Close()
	current, e := f.Stat()
	if e != nil {
		return e
	}
	if fingerprints(current) != fingerprints(i) {
		return fail(409, "归档期间文件已变化")
	}
	n, e := io.CopyBuffer(progressWriter{out, s, id}, io.LimitReader(&contextReader{ctx, f}, i.Size()), make([]byte, bufferSize))
	if e != nil {
		return e
	}
	if n != i.Size() {
		return io.ErrUnexpectedEOF
	}
	after, e := f.Stat()
	if e != nil {
		return e
	}
	if fingerprints(after) != fingerprints(i) {
		return fail(409, "归档期间文件已变化")
	}
	return nil
}

var _ = time.Second
