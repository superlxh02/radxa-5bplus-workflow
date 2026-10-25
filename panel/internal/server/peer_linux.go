//go:build linux

package server

import (
	"context"
	"net"
	"net/http"
	"syscall"
)

type peerKey struct{}

func PeerContext(ctx context.Context, c net.Conn) context.Context {
	uid := uint32(^uint32(0))
	if u, ok := c.(*net.UnixConn); ok {
		if raw, e := u.SyscallConn(); e == nil {
			_ = raw.Control(func(fd uintptr) {
				if cred, e := syscall.GetsockoptUcred(int(fd), syscall.SOL_SOCKET, syscall.SO_PEERCRED); e == nil {
					uid = cred.Uid
				}
			})
		}
	}
	return context.WithValue(ctx, peerKey{}, uid)
}
func RequirePeer(uid uint32, next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		p, ok := r.Context().Value(peerKey{}).(uint32)
		if !ok || (p != uid && p != 0) {
			JSONError(w, 403, "untrusted IPC peer")
			return
		}
		next.ServeHTTP(w, r)
	})
}
