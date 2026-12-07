package link

import (
	"testing"
	"time"
)

func TestControlRequiresDirectPairAndEnabledHost(t *testing.T) {
	client, host := peer(t, t.TempDir()), peer(t, t.TempDir())
	try := func(allowed bool) {
		c := connect(t, client, host, nil)
		defer c.Close()
		c.SetDeadline(time.Now().Add(2 * time.Second))
		c.Write([]byte{'C'})
		frameWrite(c, `{"op":"status"}`)
		if allowed {
			deadline := time.Now().Add(time.Second)
			delivered := false
			for !delivered && time.Now().Before(deadline) {
				r, _ := host.controlPoll()
				for _, m := range r["requests"].([]*controlMessage) {
					if m.Peer != client.id || m.Body != `{"op":"status"}` {
						t.Fatal("sender mismatch")
					}
					host.Command(Request{Op: "controlReply", RequestID: m.ID, Value: `{"jobs":[]}`})
					delivered = true
				}
				time.Sleep(time.Millisecond)
			}
		}
		response, err := frameRead(c, controlLimit)
		if (err == nil) != allowed || (allowed && response != `{"jobs":[]}`) {
			t.Fatalf("allowed %t response %q error %v", allowed, response, err)
		}
	}
	host.enableControl(false)
	try(false)
	host.mu.Lock()
	host.trusted[client.id] = true
	host.mu.Unlock()
	try(true)
	host.Command(Request{Op: "controlOff"})
	try(false)
}
