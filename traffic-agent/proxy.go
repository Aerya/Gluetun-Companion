package main

import (
	"bufio"
	"bytes"
	_ "embed"
	"encoding/json"
	"fmt"
	"net/netip"
	"os"

	"github.com/cilium/ebpf"
)

//go:embed proxy.o
var proxyObject []byte

// The first entry is Gluetun. Optional subsequent entries measure the client
// end of a published port before Docker replaces the source address.
type endpoint struct {
	ID    string
	Port  uint16
	Peers [][]string
}

func proxy(root string) error {
	in := bufio.NewScanner(os.Stdin)
	in.Buffer(nil, 128*1024)
	var configs []endpoint
	if !in.Scan() || json.Unmarshal(in.Bytes(), &configs) != nil || len(configs) == 0 || len(configs) > 33 {
		return fmt.Errorf("invalid proxy configuration")
	}
	spec, err := ebpf.LoadCollectionSpecFromReader(bytes.NewReader(proxyObject))
	if err != nil {
		return err
	}
	var counters []*ebpf.Map
	var values [][2]uint64
	for i, c := range configs {
		if len(c.Peers) > 512 || c.Port == 0 {
			return fmt.Errorf("invalid proxy endpoint")
		}
		if len(c.Peers) == 0 {
			continue
		}
		client := uint32(0)
		if i > 0 {
			client = 1
		}
		if err := spec.Variables["port"].Set(uint32(c.Port)); err != nil {
			return err
		}
		if err := spec.Variables["client"].Set(client); err != nil {
			return err
		}
		coll, err := ebpf.NewCollection(spec)
		if err != nil {
			return err
		}
		defer coll.Close()
		for slot, ips := range c.Peers {
			for _, ip := range ips {
				addr, err := netip.ParseAddr(ip)
				if err != nil {
					return fmt.Errorf("invalid peer")
				}
				if err := coll.Maps["peers"].Update(addr.As16(), uint32(slot), ebpf.UpdateNoExist); err != nil {
					return err
				}
			}
			values = append(values, [2]uint64{})
		}
		detach, err := attach(root, c.ID, coll)
		if err != nil {
			return err
		}
		defer detach()
		counters = append(counters, coll.Maps["totals"])
	}
	out := json.NewEncoder(os.Stdout)
	for in.Scan() {
		pos, idx := 0, 0
		for _, c := range configs {
			if len(c.Peers) == 0 {
				continue
			}
			for slot := range c.Peers {
				for j := 0; j < 2; j++ {
					if err := counters[idx].Lookup(uint32(2*slot+j), &values[pos][j]); err != nil {
						return err
					}
				}
				pos++
			}
			idx++
		}
		if err := out.Encode(values); err != nil {
			return err
		}
	}
	return in.Err()
}
