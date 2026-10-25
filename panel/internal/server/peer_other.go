//go:build !linux

package server

import (
	"context"
	"net"
	"net/http"
)

func PeerContext(ctx context.Context, c net.Conn) context.Context { return ctx }

// Development only; production Linux checks SO_PEERCRED.
func RequirePeer(uid uint32, next http.Handler) http.Handler { return next }
