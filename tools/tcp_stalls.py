#!/usr/bin/env python3
"""Score a capture of one-way TCP traffic from the Tab5: how often and how long it stalled.

  sudo tcpdump -i eth0 -s 96 -w run.pcap host <tab5-ip> and tcp port 5001 &
  tools/sappctl.py cmd tcpblast <pc-ip> 5001 8 32768 psram
  tools/tcp_stalls.py run.pcap <tab5-ip>

Prints the Tab5's data segments, retransmissions (and how many of them were fast
retransmissions), the number and total length of gaps over 300 ms between its data segments,
and the longest gap. On Wi-Fi, throughput alone swings widely from run to run; compare
settings with several interleaved runs each and score them with this (docs/kvm/testing.md).
Needs tshark.
"""
import subprocess
import sys


def main():
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    pcap, ip = sys.argv[1], sys.argv[2]
    out = subprocess.run(["tshark", "-r", pcap, "-Y", f"ip.src=={ip} && tcp.len>0", "-T", "fields",
                          "-e", "frame.time_relative", "-e", "tcp.analysis.retransmission",
                          "-e", "tcp.analysis.fast_retransmission"],
                         capture_output=True, text=True, check=True).stdout
    times, rtx, fast = [], 0, 0
    for line in out.splitlines():
        f = line.split("\t")
        if not f[0]:
            continue
        times.append(float(f[0]))
        rtx += len(f) > 1 and bool(f[1])
        fast += len(f) > 2 and bool(f[2])
    gaps = [b - a for a, b in zip(times, times[1:])]
    stalls = [g for g in gaps if g > 0.3]
    print(f"segments {len(times)} retrans {rtx} (fast {fast}) stalls>300ms {len(stalls)} "
          f"stall_time {sum(stalls):.2f}s max_gap {max(gaps) * 1000 if gaps else 0:.0f}ms")
    return 0 if times else 1


if __name__ == "__main__":
    sys.exit(main())
