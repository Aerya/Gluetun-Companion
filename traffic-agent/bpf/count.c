// Socket accounting only. Never change a packet or reject traffic.
#include <linux/bpf.h>
#include <bpf/bpf_helpers.h>

const volatile __u32 vpn_index;
struct {
    __uint(type, BPF_MAP_TYPE_ARRAY);
    __uint(max_entries, 6);
    __type(key, __u32);
    __type(value, __u64);
} counts SEC(".maps");

static __always_inline int count(struct __sk_buff *skb, int tx)
{
    if ((tx ? skb->ifindex : skb->ingress_ifindex) != vpn_index)
        return 1;
    struct bpf_sock *sk = skb->sk;
    if (sk)
        sk = bpf_sk_fullsock(sk);
    __u32 proto = sk ? sk->protocol : 0;
    // TCP, UDP, other; RX then TX for each.
    __u32 key = (proto == 6 ? 0 : proto == 17 ? 2 : 4) + tx;
    __u64 *bytes = bpf_map_lookup_elem(&counts, &key);
    if (bytes)
        __sync_fetch_and_add(bytes, skb->len);
    return 1;
}

SEC("cgroup_skb/ingress")
int download(struct __sk_buff *skb) { return count(skb, 0); }

SEC("cgroup_skb/egress")
int upload(struct __sk_buff *skb) { return count(skb, 1); }

char LICENSE[] SEC("license") = "GPL";
