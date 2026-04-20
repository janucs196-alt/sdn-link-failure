# SDN Link Failure Detection and Recovery — POX Version
# Project 14 | Course: UE24CS252B
# Controller: POX | Topology: Mininet linear,3

---

## File to submit
- `ext/link_monitor.py`  — place this inside your cloned `~/pox/ext/` folder

---

## Exact commands (mirrors classmate guide)

### Terminal 1 — Setup POX

```bash
# Step 1: Clone POX (only needed once)
cd ~
git clone https://github.com/noxrepo/pox.git
cd pox
ls
# You should see: pox.py  pox/  ext/  README  ...
```

```bash
# Step 2: Create the controller file
nano ext/link_monitor.py
# Paste the entire contents of link_monitor.py, then Ctrl+O → Enter → Ctrl+X
```

```bash
# Step 3: Verify the file
cat ext/link_monitor.py | head -5
# Expected output:
# # File: ~/pox/ext/link_monitor.py
# # Project 14 — Link Failure Detection and Recovery
# ...
```

```bash
# Step 4: Start the controller (keep this terminal open)
cd ~/pox
python3 pox.py log.level --DEBUG openflow.of_01 link_monitor
```

Expected controller output:
```
POX 0.7.0 / Copyright 2011-2020 James McCauley, et al.
=======================================================
  Link Failure Detection & Recovery Controller
  Project 14 — UE24CS252B
=======================================================
INFO:link_monitor:Controller ready — waiting for switches to connect
```

---

### Terminal 2 — Start Mininet

```bash
cd ~
sudo mn --topo linear,3 --mac --switch ovsk --controller remote,ip=127.0.0.1,port=6633
```

You should see in **Terminal 1**:
```
INFO:link_monitor:Switch 00-00-00-00-00-01 connected to controller
INFO:link_monitor:Switch 00-00-00-00-00-02 connected to controller
INFO:link_monitor:Switch 00-00-00-00-00-03 connected to controller
```

---

## Scenario 1 — Normal Operation (all links UP)

```
mininet> pingall
```
Expected:
```
*** Ping: testing ping reachability
h1 -> h2 h3
h2 -> h1 h3
h3 -> h1 h2
*** Results: 0% dropped (6/6 received)
```

---

## Scenario 2 — Link Failure and Recovery

### Step A: Bring down s1↔s2 link
```
mininet> link s1 s2 down
```

Controller log should show:
```
WARNING:link_monitor:*** LINK DOWN  : Switch 00-...-01  port 2 went DOWN — failure detected!
INFO:link_monitor:Flow table flushed on switch 00-...-01
INFO:link_monitor:*** RECOVERY ACTION : Flow table cleared — rerouting traffic
```

### Step B: Test h1 → h3 after failure (linear topology — no alternate path)
```
mininet> h1 ping -c 3 h3
```
Expected (linear,3 has NO alternate path, so traffic fails — this is the correct behavior to demonstrate):
```
PING 10.0.0.3 (10.0.0.3) 56(84) bytes of data.
From 10.0.0.1 icmp_seq=1 Destination Host Unreachable
...
3 packets transmitted, 0 received, 100% packet loss
```
> **This is intentional for Scenario 2.** It proves the controller DETECTED the failure.
> Screenshot this along with the controller WARNING log for your report.

### Step C: Restore the link
```
mininet> link s1 s2 up
```

Controller log:
```
INFO:link_monitor:*** LINK UP    : Switch 00-...-01  port 2 came UP — installing flows
INFO:link_monitor:Flow table flushed on switch 00-...-01
INFO:link_monitor:*** RECOVERY   : Flow table cleared — re-learning routes
```

### Step D: Verify recovery
```
mininet> h1 ping -c 3 h3
```
Expected:
```
3 packets transmitted, 3 received, 0% packet loss
```

---

## Scenario 3 — Performance Measurement

```
mininet> h1 ping -c 10 h3
```
Shows average latency.

```
mininet> iperf h1 h3
```
Shows throughput between h1 and h3.

---

## Flow Table Inspection (Proof of Execution)

```
mininet> sh ovs-ofctl dump-flows s1
mininet> sh ovs-ofctl dump-flows s2
mininet> sh ovs-ofctl dump-flows s3
```

Example output after pingall:
```
NXST_FLOW reply:
 cookie=0x0, priority=100, in_port=1,dl_src=00:00:00:00:00:01,dl_dst=00:00:00:00:00:02
   actions=output:2
 cookie=0x0, priority=100, in_port=2,dl_src=00:00:00:00:00:02,dl_dst=00:00:00:00:00:01
   actions=output:1
```

## Port Stats

```
mininet> sh ovs-ofctl dump-ports s1
```

---

## Exit

```
mininet> exit
```

---

## What to screenshot for your submission

| Screenshot | What to capture |
|-----------|-----------------|
| 1 | `pingall` output — 0% dropped |
| 2 | Controller WARNING log when `link s1 s2 down` is run |
| 3 | `h1 ping h3` showing 100% loss after failure |
| 4 | Controller INFO log when `link s1 s2 up` is run |
| 5 | `h1 ping h3` showing 0% loss after recovery |
| 6 | `ovs-ofctl dump-flows s1/s2/s3` |
| 7 | `iperf h1 h3` output |

---

## References

1. POX Wiki — https://noxrepo.github.io/pox-doc/html/
2. Mininet Walkthrough — https://mininet.org/walkthrough/
3. OpenFlow 1.0 Specification — https://opennetworking.org/
4. Mininet Documentation — https://github.com/mininet/mininet/wiki/Documentation
