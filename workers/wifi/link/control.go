// Remote PocketMind commands travel over the paired TLS connection. Only a
// directly paired controller may send requests to an explicitly enabled host.
package link

import (
	"context"
	"crypto/ed25519"
	"crypto/hmac"
	"crypto/sha256"
	"crypto/tls"
	"encoding/base64"
	"encoding/binary"
	"encoding/json"
	"errors"
	"io"
	"time"

	"pocketmind/wifi/relay"
)

const controlLimit = 256 << 10

type controlMessage struct {
	Peer     string `json:"peer"`
	ID       uint64 `json:"id"`
	Body     string `json:"body"`
	response chan string
}
type controlHost struct {
	ctx     context.Context
	cancel  context.CancelFunc
	invite  string
	next    uint64
	pending map[uint64]*controlMessage
	inbox   chan *controlMessage
}

func frameWrite(w io.Writer, s string) error {
	if len(s) > controlLimit {
		return denied
	}
	var n [4]byte
	binary.BigEndian.PutUint32(n[:], uint32(len(s)))
	if _, err := w.Write(n[:]); err != nil {
		return err
	}
	_, err := io.WriteString(w, s)
	return err
}
func frameRead(r io.Reader, limit uint32) (string, error) {
	var n [4]byte
	if _, err := io.ReadFull(r, n[:]); err != nil {
		return "", err
	}
	size := binary.BigEndian.Uint32(n[:])
	if size == 0 || size > limit {
		return "", denied
	}
	b := make([]byte, size)
	_, err := io.ReadFull(r, b)
	return string(b), err
}
func (e *Engine) enableControl(internet bool) {
	e.mu.Lock()
	if e.control != nil {
		e.control.cancel()
	}
	ctx, cancel := context.WithCancel(context.Background())
	h := &controlHost{ctx: ctx, cancel: cancel, inbox: make(chan *controlMessage, 16), pending: make(map[uint64]*controlMessage)}
	e.control = h
	e.mu.Unlock()
	if internet {
		go e.controlRelay(h)
	}
}
func (e *Engine) controlRelay(h *controlHost) {
	mac := hmac.New(sha256.New, e.cert.PrivateKey.(ed25519.PrivateKey).Seed())
	mac.Write([]byte("PocketMind Windows controller relay v1"))
	secret := base64.RawURLEncoding.EncodeToString(mac.Sum(nil))
	for h.ctx.Err() == nil {
		s, err := relay.Provider(h.ctx, e.relayURL, secret)
		if err == nil {
			e.mu.Lock()
			h.invite = "pmgpu2|" + relay.Room(secret) + "|" + e.id
			e.mu.Unlock()
			for h.ctx.Err() == nil {
				raw, err := s.Accept()
				if err != nil {
					break
				}
				gen := e.generation()
				c := tls.Server(raw, e.serverConfig())
				if e.track(gen, c) {
					go e.accept(gen, c, nil)
				}
			}
			s.Close()
		}
		e.mu.Lock()
		h.invite = ""
		e.mu.Unlock()
		select {
		case <-h.ctx.Done():
			return
		case <-time.After(4 * time.Second):
		}
	}
}
func (e *Engine) receiveControl(c *tls.Conn, peer string) {
	e.mu.Lock()
	h := e.control
	trusted := e.trusted[peer]
	e.mu.Unlock()
	if h == nil || !trusted {
		return
	}
	body, err := frameRead(c, 48<<10)
	if err != nil || !json.Valid([]byte(body)) {
		return
	}
	m := &controlMessage{Peer: peer, Body: body, response: make(chan string, 1)}
	e.mu.Lock()
	if e.control != h || len(h.pending) >= 16 {
		e.mu.Unlock()
		return
	}
	h.next++
	m.ID = h.next
	h.pending[m.ID] = m
	e.mu.Unlock()
	defer func() { e.mu.Lock(); delete(h.pending, m.ID); e.mu.Unlock() }()
	select {
	case h.inbox <- m:
	default:
		return
	}
	select {
	case <-h.ctx.Done():
	case reply := <-m.response:
		frameWrite(c, reply)
	case <-time.After(7 * time.Second):
	}
}
func (e *Engine) requestControl(q Request) (map[string]any, error) {
	if !e.isTrusted(q.Endpoint.ID) {
		return nil, errors.New("Windows와 먼저 6자리 코드를 교환하세요.")
	}
	c, err := e.dial(e.generation(), q.Endpoint)
	if err != nil {
		return nil, err
	}
	defer e.drop(c)
	c.SetDeadline(time.Now().Add(10 * time.Second))
	if _, err = c.Write([]byte{'C'}); err == nil {
		err = frameWrite(c, q.Value)
	}
	if err != nil {
		return nil, err
	}
	body, err := frameRead(c, controlLimit)
	if err != nil {
		return nil, errors.New("Windows에서 모바일 원격 제어를 켜고 연결을 확인하세요.")
	}
	var result map[string]any
	err = json.Unmarshal([]byte(body), &result)
	return result, err
}
func (e *Engine) controlPoll() (map[string]any, error) {
	e.mu.Lock()
	defer e.mu.Unlock()
	if e.control == nil {
		return nil, denied
	}
	var items []*controlMessage
	for len(e.control.inbox) > 0 {
		m := <-e.control.inbox
		if e.control.pending[m.ID] == m {
			items = append(items, m)
		}
	}
	return map[string]any{"requests": items, "invite": e.control.invite}, nil
}
