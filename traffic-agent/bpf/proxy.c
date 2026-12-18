// Count only explicitly mapped HTTP proxy peers. No packet data or flow log.
#include <linux/bpf.h>
#include <bpf/bpf_helpers.h>
#include <bpf/bpf_endian.h>

struct address { __u32 words[4]; };
struct {
    __uint(type, BPF_MAP_TYPE_HASH);
    __uint(max_entries, 1024);
    __type(key, struct address);
    __type(value, __u32);
} peers SEC(".maps");

struct {
    __uint(type, BPF_MAP_TYPE_ARRAY);
    __uint(max_entries, 1024);
    __type(key, __u32);
    __type(value, __u64);
} totals SEC(".maps");

const volatile __u32 port;
const volatile __u32 client;

static __always_inline int account(struct __sk_buff *skb, int tx)
{
    struct bpf_sock *sk = skb->sk;
    if (!sk)
        return 1;
    sk = bpf_sk_fullsock(sk);
    if (!sk || sk->protocol != 6)
        return 1;
    if ((client ? bpf_ntohs(sk->dst_port) : sk->src_port) != port)
        return 1;

    struct address peer = {};
    if (sk->family == 2) {
        peer.words[2] = bpf_htonl(0xffff);
        peer.words[3] = sk->dst_ip4;
    } else if (sk->family == 10) {
        __builtin_memcpy(peer.words, sk->dst_ip6, sizeof(peer.words));
    } else {
        return 1;
    }
    __u32 *slot = bpf_map_lookup_elem(&peers, &peer);
    if (slot) {
        // On the server side, sends are downloads for the proxy client.
        __u32 key = 2 * *slot + (client ? tx : 1 - tx);
        __u64 *bytes = bpf_map_lookup_elem(&totals, &key);
        if (bytes)
            __sync_fetch_and_add(bytes, skb->len);
    }
    return 1;
}

SEC("cgroup_skb/ingress")
int download(struct __sk_buff *skb) { return account(skb, 0); }
SEC("cgroup_skb/egress")
int upload(struct __sk_buff *skb) { return account(skb, 1); }
char LICENSE[] SEC("license") = "GPL";
