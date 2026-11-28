// Package perf exposes the board-side rkperf runner to the panel.
//
// The agent never runs profiling tools itself.  It connects to a dedicated
// loopback SSH key whose authorized_keys entry is restricted to
// `rkperf-runner rpc`; all arguments arrive as one JSON document on stdin.
package perf

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"time"

	"golang.org/x/crypto/ssh"
	"golang.org/x/crypto/ssh/knownhosts"
)

const maxResponse = 8 << 20

type Config struct {
	SSHHost    string
	SSHUser    string
	SSHKey     string
	KnownHosts string
	Runner     string
}

type Service struct {
	cfg Config
}

type RPCError struct {
	Code    string
	Message string
}

func (e *RPCError) Error() string { return e.Message }

func New(cfg Config) *Service {
	if cfg.SSHHost == "" {
		cfg.SSHHost = "127.0.0.1:22"
	}
	if cfg.SSHUser == "" {
		cfg.SSHUser = "dev-lxh"
	}
	if cfg.Runner == "" {
		cfg.Runner = "rkperf-runner rpc"
	}
	return &Service{cfg: cfg}
}

// Call sends one JSON RPC request and returns its result.  It deliberately
// mirrors manage.host so both host-side entry points have the same key,
// known_hosts and timeout behaviour.
func (s *Service) Call(ctx context.Context, payload any) (json.RawMessage, error) {
	key, err := os.ReadFile(s.cfg.SSHKey)
	if err != nil {
		return nil, errors.New("性能执行凭据尚未配置")
	}
	signer, err := ssh.ParsePrivateKey(key)
	if err != nil {
		return nil, errors.New("性能执行凭据无效")
	}
	verify, err := knownhosts.New(s.cfg.KnownHosts)
	if err != nil {
		return nil, errors.New("性能执行主机指纹尚未配置")
	}
	conn, err := (&net.Dialer{Timeout: 5 * time.Second}).DialContext(ctx, "tcp", s.cfg.SSHHost)
	if err != nil {
		return nil, errors.New("板端性能入口不可达")
	}
	defer conn.Close()
	ch := make(chan struct{})
	defer close(ch)
	go func() {
		select {
		case <-ctx.Done():
			conn.Close()
		case <-ch:
		}
	}()
	clientConn, channels, requests, err := ssh.NewClientConn(conn, s.cfg.SSHHost, &ssh.ClientConfig{
		User:              s.cfg.SSHUser,
		Auth:              []ssh.AuthMethod{ssh.PublicKeys(signer)},
		HostKeyCallback:   verify,
		HostKeyAlgorithms: []string{ssh.KeyAlgoED25519},
		Timeout:           5 * time.Second,
	})
	if err != nil {
		return nil, errors.New("性能执行认证失败或主机指纹不匹配")
	}
	client := ssh.NewClient(clientConn, channels, requests)
	defer client.Close()
	session, err := client.NewSession()
	if err != nil {
		return nil, err
	}
	defer session.Close()
	request, err := json.Marshal(payload)
	if err != nil {
		return nil, err
	}
	session.Stdin = bytes.NewReader(request)
	var stdout limitedBuffer
	var stderr limitedBuffer
	session.Stdout = &stdout
	session.Stderr = &stderr
	runErr := session.Run(s.cfg.Runner)
	var envelope struct {
		OK     bool            `json:"ok"`
		Result json.RawMessage `json:"result"`
		Error  string          `json:"error"`
		Code   string          `json:"code"`
	}
	if err := json.Unmarshal(stdout.Bytes(), &envelope); err != nil {
		if runErr != nil {
			return nil, fmt.Errorf("板端性能入口执行失败: %w", runErr)
		}
		return nil, errors.New("板端性能入口返回格式错误")
	}
	if !envelope.OK {
		msg := envelope.Error
		if msg == "" {
			msg = "板端性能操作失败"
		}
		return nil, &RPCError{Code: envelope.Code, Message: msg}
	}
	return envelope.Result, nil
}

type limitedBuffer struct{ bytes.Buffer }

func (b *limitedBuffer) Write(p []byte) (int, error) {
	if b.Len()+len(p) > maxResponse {
		return 0, io.ErrShortBuffer
	}
	return b.Buffer.Write(p)
}
