package files

import (
	"bytes"
	"context"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"os"
	"path"
	"time"

	"github.com/pkg/sftp"
	"golang.org/x/crypto/ssh"
)

// SFTP v3 has server-side directory handles, but pkg/sftp.ReadDir accumulates
// every entry. This small cursor uses a separate SSH subsystem channel and
// bounds packets before allocation. File contents and all other operations use
// pkg/sftp; no SSH cryptography or transport is implemented here.
type dirCursor struct {
	session *ssh.Session
	in      io.WriteCloser
	out     io.Reader
	next    uint32
	s       *Service
	ctx     context.Context
}

func (s *Service) cursor(ctx context.Context, c *connection) (*dirCursor, error) {
	se, err := c.ssh.NewSession()
	if err != nil {
		return nil, err
	}
	in, err := se.StdinPipe()
	if err != nil {
		se.Close()
		return nil, err
	}
	out, err := se.StdoutPipe()
	if err != nil {
		se.Close()
		return nil, err
	}
	if err = se.RequestSubsystem("sftp"); err != nil {
		se.Close()
		return nil, err
	}
	d := &dirCursor{session: se, in: in, out: out, s: s, ctx: ctx}
	if err = d.sendRaw([]byte{1, 0, 0, 0, 3}); err != nil {
		d.Close()
		return nil, err
	}
	p, release, err := d.packet()
	if err != nil {
		d.Close()
		return nil, err
	}
	defer release()
	if len(p) < 5 || p[0] != 2 || binary.BigEndian.Uint32(p[1:5]) != 3 {
		d.Close()
		return nil, fail(502, "SFTP 服务端未提供支持的 v3 目录协议")
	}
	return d, nil
}
func (d *dirCursor) Close() error { return d.session.Close() }
func (d *dirCursor) sendRaw(b []byte) error {
	if err := d.ctx.Err(); err != nil {
		return err
	}
	var h [4]byte
	binary.BigEndian.PutUint32(h[:], uint32(len(b)))
	if _, e := d.in.Write(h[:]); e != nil {
		return e
	}
	_, e := d.in.Write(b)
	return e
}
func (d *dirCursor) packet() ([]byte, func(), error) {
	var h [4]byte
	if _, e := io.ReadFull(d.out, h[:]); e != nil {
		return nil, nil, e
	}
	n := int64(binary.BigEndian.Uint32(h[:]))
	if n < 1 || n > maxPacket {
		return nil, nil, fail(502, "SFTP 目录数据包超过安全上限")
	}
	release, e := d.s.reserve(n*4 + 4096)
	if e != nil {
		return nil, nil, e
	}
	b := make([]byte, int(n))
	if _, e = io.ReadFull(d.out, b); e != nil {
		release()
		return nil, nil, e
	}
	return b, release, nil
}
func putString(b *bytes.Buffer, s string) {
	binary.Write(b, binary.BigEndian, uint32(len(s)))
	b.WriteString(s)
}
func (d *dirCursor) request(kind byte, arg string) ([]byte, func(), error) {
	d.next++
	var b bytes.Buffer
	b.WriteByte(kind)
	binary.Write(&b, binary.BigEndian, d.next)
	putString(&b, arg)
	if e := d.sendRaw(b.Bytes()); e != nil {
		return nil, nil, e
	}
	p, release, e := d.packet()
	if e != nil {
		return nil, nil, e
	}
	if len(p) < 5 || binary.BigEndian.Uint32(p[1:5]) != d.next {
		release()
		return nil, nil, fail(502, "SFTP 目录响应编号不匹配")
	}
	if p[0] == 101 {
		rd := decoder{b: p[5:]}
		code := rd.u32()
		rd.str() // The human-readable server message is not a stable API field.
		release()
		if code == 1 {
			return nil, nil, io.EOF
		}
		if code == 0 {
			return nil, func() {}, nil
		}
		return nil, nil, &sftp.StatusError{Code: code}
	}
	return p, release, nil
}
func (d *dirCursor) open(p string) (string, error) {
	b, rel, e := d.request(11, p)
	if e != nil {
		return "", e
	}
	defer rel()
	if len(b) < 5 || b[0] != 102 {
		return "", fail(502, "SFTP 未返回目录句柄")
	}
	rd := decoder{b: b[5:]}
	handle := rd.str()
	if rd.err != nil || handle == "" {
		return "", fail(502, "SFTP 返回无效目录句柄")
	}
	return handle, nil
}
func (d *dirCursor) closeHandle(handle string) {
	_, rel, _ := d.request(4, handle)
	if rel != nil {
		rel()
	}
}

type remoteInfo struct {
	name     string
	size     int64
	mode     os.FileMode
	mtime    time.Time
	uid, gid uint32
}

func (i remoteInfo) Name() string       { return i.name }
func (i remoteInfo) Size() int64        { return i.size }
func (i remoteInfo) Mode() os.FileMode  { return i.mode }
func (i remoteInfo) ModTime() time.Time { return i.mtime }
func (i remoteInfo) IsDir() bool        { return i.mode.IsDir() }
func (i remoteInfo) Sys() any           { return &sftp.FileStat{Size: uint64(i.size), UID: i.uid, GID: i.gid} }

type decoder struct {
	b   []byte
	at  int
	err error
}

func (r *decoder) take(n int) []byte {
	if r.err != nil {
		return nil
	}
	if n < 0 || n > len(r.b)-r.at {
		r.err = io.ErrUnexpectedEOF
		return nil
	}
	b := r.b[r.at : r.at+n]
	r.at += n
	return b
}
func (r *decoder) u32() uint32 {
	b := r.take(4)
	if len(b) != 4 {
		return 0
	}
	return binary.BigEndian.Uint32(b)
}
func (r *decoder) u64() uint64 {
	b := r.take(8)
	if len(b) != 8 {
		return 0
	}
	return binary.BigEndian.Uint64(b)
}
func (r *decoder) str() string {
	n := r.u32()
	if n > maxPacket {
		r.err = errors.New("oversized SFTP string")
		return ""
	}
	return string(r.take(int(n)))
}
func (r *decoder) attrs(name string) remoteInfo {
	flags := r.u32()
	i := remoteInfo{name: name, mode: 0644}
	if flags&1 != 0 {
		i.size = int64(r.u64())
	}
	if flags&2 != 0 {
		i.uid = r.u32()
		i.gid = r.u32()
	}
	if flags&4 != 0 {
		i.mode = unixMode(r.u32())
	}
	if flags&8 != 0 {
		r.u32()
		i.mtime = time.Unix(int64(r.u32()), 0)
	}
	if flags&0x80000000 != 0 {
		n := r.u32()
		if n > 1024 {
			r.err = errors.New("too many extended SFTP attributes")
			return i
		}
		for j := uint32(0); j < n; j++ {
			r.str()
			r.str()
		}
	}
	return i
}
func unixMode(m uint32) os.FileMode {
	out := os.FileMode(m & 0777)
	switch m & 0170000 {
	case 0040000:
		out |= os.ModeDir
	case 0120000:
		out |= os.ModeSymlink
	case 0020000:
		out |= os.ModeDevice | os.ModeCharDevice
	case 0060000:
		out |= os.ModeDevice
	case 0010000:
		out |= os.ModeNamedPipe
	case 0140000:
		out |= os.ModeSocket
	}
	if m&04000 != 0 {
		out |= os.ModeSetuid
	}
	if m&02000 != 0 {
		out |= os.ModeSetgid
	}
	if m&01000 != 0 {
		out |= os.ModeSticky
	}
	return out
}

// each can recursively enumerate more directories on this same subsystem
// channel. Parent handles remain open, while only one packet per depth is held.
func (d *dirCursor) each(p string, fn func(os.FileInfo) error) error {
	h, e := d.open(p)
	if e != nil {
		return e
	}
	defer d.closeHandle(h)
	for {
		if e = d.ctx.Err(); e != nil {
			return e
		}
		b, release, err := d.request(12, h)
		if err == io.EOF {
			return nil
		}
		if err != nil {
			return err
		}
		if len(b) < 9 || b[0] != 104 {
			release()
			return fail(502, "SFTP 目录响应格式无效")
		}
		rd := decoder{b: b[5:]}
		n := rd.u32()
		if n > 10000 {
			release()
			return fail(502, "SFTP 目录单包条目过多")
		}
		for j := uint32(0); j < n; j++ {
			name := rd.str()
			rd.str()
			info := rd.attrs(name)
			if rd.err != nil {
				release()
				return fmt.Errorf("无效 SFTP 目录属性: %w", rd.err)
			}
			if name == "." || name == ".." {
				continue
			}
			if name == "" || path.Base(name) != name || name == "/" {
				release()
				return fail(502, "SFTP 返回无效目录名称")
			}
			if e = fn(info); e != nil {
				release()
				return e
			}
		}
		release()
	}
}

func (s *Service) walk(ctx context.Context, c *connection, roots []string, fn func(string, os.FileInfo, int) error) error {
	d, e := s.cursor(ctx, c)
	if e != nil {
		return e
	}
	defer d.Close()
	var visit func(string, os.FileInfo, int) error
	visit = func(p string, i os.FileInfo, depth int) error {
		if e := ctx.Err(); e != nil {
			return e
		}
		if depth > 128 {
			return fail(422, "目录深度超过 128 层上限")
		}
		if e := fn(p, i, depth); e != nil {
			return e
		}
		if i.IsDir() {
			return d.each(p, func(child os.FileInfo) error { return visit(path.Join(p, child.Name()), child, depth+1) })
		}
		return nil
	}
	for _, p := range roots {
		i, e := c.client.Lstat(p)
		if e != nil {
			return e
		}
		if e = visit(p, i, 0); e != nil {
			return e
		}
	}
	return nil
}
