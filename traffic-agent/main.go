// The monitor owns this process via stdin. No pinned objects, network or Docker access.
package main

import (
	"bufio"
	"bytes"
	_ "embed"
	"encoding/json"
	"fmt"
	"log"
	"os"
	"path/filepath"
	"regexp"
	"strconv"

	"github.com/cilium/ebpf"
	"github.com/cilium/ebpf/link"
)

//go:embed count.o
var object []byte

var dockerID = regexp.MustCompile("^[a-f0-9]{64}$")

func openGroup(root, id string) (*os.File, error) {
	if !dockerID.MatchString(id) {
		return nil, fmt.Errorf("invalid Docker ID")
	}
	for _, rel := range []string{"system.slice/docker-" + id + ".scope", "docker/" + id} {
		f, err := os.Open(filepath.Join(root, rel))
		if err == nil {
			return f, nil
		}
	}
	return nil, fmt.Errorf("Docker cgroup not found")
}

// Only use FD-backed links so that termination always releases both hooks.
func attach(root, id string, coll *ebpf.Collection) (func(), error) {
	group, err := openGroup(root, id)
	if err != nil {
		return nil, err
	}
	defer group.Close()
	var links []*link.RawLink
	closeLinks := func() {
		for _, l := range links {
			l.Close()
		}
	}
	for name, kind := range map[string]ebpf.AttachType{"download": ebpf.AttachCGroupInetIngress, "upload": ebpf.AttachCGroupInetEgress} {
		l, err := link.AttachRawLink(link.RawLinkOptions{Target: int(group.Fd()), Program: coll.Programs[name], Attach: kind})
		if err != nil {
			closeLinks()
			return nil, err
		}
		links = append(links, l)
	}
	return closeLinks, nil
}

func run() error {
	if len(os.Args) == 3 && os.Args[2] == "proxy" {
		return proxy(os.Args[1])
	}
	if len(os.Args) < 4 || len(os.Args) > 131 {
		return fmt.Errorf("expected cgroup root, interface index and 1-128 Docker IDs")
	}
	index, err := strconv.ParseUint(os.Args[2], 10, 32)
	if err != nil || index == 0 {
		return fmt.Errorf("invalid interface index")
	}
	spec, err := ebpf.LoadCollectionSpecFromReader(bytes.NewReader(object))
	if err != nil {
		return err
	}
	if err = spec.Variables["vpn_index"].Set(uint32(index)); err != nil {
		return err
	}
	var counters []*ebpf.Map
	for _, id := range os.Args[3:] {
		coll, err := ebpf.NewCollection(spec)
		if err != nil {
			return err
		}
		defer coll.Close()
		detach, err := attach(os.Args[1], id, coll)
		if err != nil {
			return err
		}
		defer detach()
		counters = append(counters, coll.Maps["counts"])
	}
	in := bufio.NewScanner(os.Stdin)
	out := json.NewEncoder(os.Stdout)
	values := make([][6]uint64, len(counters))
	for in.Scan() {
		for i, m := range counters {
			for j := range values[i] {
				if err := m.Lookup(uint32(j), &values[i][j]); err != nil {
					return err
				}
			}
		}
		if err := out.Encode(values); err != nil {
			return err
		}
	}
	return in.Err()
}

func main() {
	if err := run(); err != nil {
		log.Fatalf("%+v", err)
	}
}
