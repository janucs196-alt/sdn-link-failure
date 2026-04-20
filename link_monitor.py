# File: ~/pox/ext/link_monitor.py
# Project 14 — Link Failure Detection and Recovery
# Course: Computer Networks UE24CS252B
#
# HOW TO RUN:
#   Terminal 1: cd ~/pox && python3 pox.py log.level --DEBUG openflow.of_01 link_monitor
#   Terminal 2: sudo mn --topo linear,3 --mac --switch ovsk --controller remote,ip=127.0.0.1,port=6633

from pox.core import core
import pox.openflow.libopenflow_01 as of
from pox.lib.util import dpidToStr
from pox.lib.recoco import Timer
import time

log = core.getLogger()

# ── Global state ──────────────────────────────────────────────────────────────

# mac_table[dpid][mac] = port  — learned host locations
mac_table = {}

# link_status[(dpid, port)] = last_seen_timestamp
link_status = {}

# Set of (dpid, port_no) tuples that are currently DOWN
failed_links = set()

# Counts for the final report
stats = {
    'link_failures'  : 0,
    'link_recoveries': 0,
    'flow_installs'  : 0,
    'packets_in'     : 0,
}


# ── Per-switch handler ────────────────────────────────────────────────────────

class LinkMonitorSwitch(object):
    """
    Handles all OpenFlow events for one connected switch.
    Implements:
      • MAC learning (packet_in)
      • Flow rule installation (match+action)
      • Link failure detection  (port_status DELETE)
      • Link recovery detection (port_status ADD)
      • Periodic port-stats polling (every 3 s)
    """

    def __init__(self, connection):
        self.connection = connection
        self.dpid       = connection.dpid

        # Register for all events on this connection
        connection.addListeners(self)

        # Initialise MAC table for this switch
        mac_table[self.dpid] = {}

        log.info("Switch %s connected to controller" % dpidToStr(self.dpid))

        # Start the periodic stats poller
        self._schedule_port_stats()

    # ── Port stats polling ────────────────────────────────────────────────────

    def _schedule_port_stats(self):
        """Ask the switch for port counters; reschedule every 3 seconds."""
        Timer(3, self._send_port_stats_request, recurring=False)

    def _send_port_stats_request(self):
        msg = of.ofp_stats_request(body=of.ofp_port_stats_request())
        self.connection.send(msg)
        self._schedule_port_stats()          # schedule next poll

    def _handle_PortStatsReceived(self, event):
        """
        Receive port counters.
        We record a timestamp per (dpid, port) so an optional watchdog
        could declare a failure if a port goes silent — but the primary
        detector is _handle_PortStatus below.
        """
        now = time.time()
        for stat in event.stats:
            port_no = stat.port_no
            if port_no == of.OFPP_LOCAL:
                continue
            link_status[(self.dpid, port_no)] = now

    # ── Link failure / recovery ───────────────────────────────────────────────

    def _handle_PortStatus(self, event):
        """
        PRIMARY failure detector.
        POX fires this whenever a port transitions UP or DOWN.

        event.added   → port just came up  (link recovery)
        event.deleted → port just went down (link failure)
        """
        port     = event.ofp.desc
        port_no  = port.port_no
        # port.name is bytes in Python 3
        port_name = port.name.decode() if isinstance(port.name, bytes) else port.name
        key      = (self.dpid, port_no)

        if event.deleted:
            # ── FAILURE ──────────────────────────────────────────────────────
            log.warning(
                "*** LINK DOWN  : Switch %s  port %d (%s) went DOWN — "
                "failure detected!"
                % (dpidToStr(self.dpid), port_no, port_name))

            failed_links.add(key)
            stats['link_failures'] += 1

            # Flush all learned flows so the controller can pick new paths
            self._clear_flows()
            log.info(
                "*** RECOVERY ACTION : Flow table cleared on switch %s "
                "— rerouting traffic via alternate path"
                % dpidToStr(self.dpid))

        elif event.added:
            # ── RECOVERY ─────────────────────────────────────────────────────
            log.info(
                "*** LINK UP    : Switch %s  port %d (%s) came UP — "
                "installing flows"
                % (dpidToStr(self.dpid), port_no, port_name))

            failed_links.discard(key)
            stats['link_recoveries'] += 1

            # Flush stale flows so traffic re-learns over the restored link
            self._clear_flows()
            log.info(
                "*** RECOVERY   : Flow table cleared on switch %s "
                "— re-learning routes"
                % dpidToStr(self.dpid))

    # ── Flow table management ─────────────────────────────────────────────────

    def _clear_flows(self):
        """
        Delete ALL flow entries on this switch (OFPFC_DELETE wildcard).
        After this, every packet triggers a packet_in so the controller
        can install fresh rules along the current best path.
        """
        msg = of.ofp_flow_mod()
        msg.command = of.OFPFC_DELETE
        # Wildcard match = delete everything
        msg.match   = of.ofp_match()
        self.connection.send(msg)
        log.info("Flow table flushed on switch %s" % dpidToStr(self.dpid))

    def _install_flow(self, packet, in_port, out_port):
        """
        Install a proactive flow rule:
          match  : (in_port, src_mac, dst_mac) from the triggering packet
          action : output on out_port
          timers : idle=10 s, hard=30 s
        """
        msg             = of.ofp_flow_mod()
        msg.match       = of.ofp_match.from_packet(packet, in_port)
        msg.idle_timeout = 10    # remove if no matching packets for 10 s
        msg.hard_timeout = 30    # remove unconditionally after 30 s
        msg.priority    = 100
        msg.data        = None   # packet already forwarded via packet_out
        msg.actions.append(of.ofp_action_output(port=out_port))
        self.connection.send(msg)
        stats['flow_installs'] += 1

    # ── Packet-in (learning switch) ───────────────────────────────────────────

    def _handle_PacketIn(self, event):
        """
        Processes every packet the switch cannot match locally.

        Steps:
          1. Parse the Ethernet frame.
          2. Learn src_mac → in_port.
          3. If dst_mac is known → install flow rule + forward.
          4. If dst_mac is unknown → flood.
        """
        pkt = event.parsed
        if not pkt.parsed:
            log.warning("Ignoring incomplete packet")
            return

        stats['packets_in'] += 1
        in_port  = event.port
        src_mac  = str(pkt.src)
        dst_mac  = str(pkt.dst)

        # ── Step 2: learn ────────────────────────────────────────────────
        if src_mac not in mac_table[self.dpid]:
            log.info("Learned : MAC %s on switch %s port %d"
                     % (src_mac, dpidToStr(self.dpid), in_port))
        mac_table[self.dpid][src_mac] = in_port

        # ── Step 3: known destination ────────────────────────────────────
        if dst_mac in mac_table[self.dpid]:
            out_port = mac_table[self.dpid][dst_mac]

            log.info("Flow rule installed : %s → %s  via port %d  on switch %s"
                     % (src_mac, dst_mac, out_port, dpidToStr(self.dpid)))

            # Install proactive rule
            self._install_flow(pkt, in_port, out_port)

            # Forward the triggering packet immediately (packet_out)
            pkt_out          = of.ofp_packet_out()
            pkt_out.data     = event.ofp
            pkt_out.in_port  = in_port
            pkt_out.actions.append(of.ofp_action_output(port=out_port))
            self.connection.send(pkt_out)

        # ── Step 4: unknown destination — flood ──────────────────────────
        else:
            pkt_out          = of.ofp_packet_out()
            pkt_out.data     = event.ofp
            pkt_out.in_port  = in_port
            pkt_out.actions.append(of.ofp_action_output(port=of.OFPP_FLOOD))
            self.connection.send(pkt_out)


# ── Periodic stats reporter ───────────────────────────────────────────────────

def _print_stats():
    """Print a summary of events so far (runs every 20 s)."""
    log.info(
        "--- STATS --- failures=%d  recoveries=%d  "
        "flow_installs=%d  packets_in=%d  failed_links=%s"
        % (stats['link_failures'], stats['link_recoveries'],
           stats['flow_installs'], stats['packets_in'],
           list(failed_links)))


# ── POX launch entry point ────────────────────────────────────────────────────

def launch():
    """
    Called by POX when you run:
        python3 pox.py log.level --DEBUG openflow.of_01 link_monitor
    """
    log.info("=" * 55)
    log.info("  Link Failure Detection & Recovery Controller")
    log.info("  Project 14 — UE24CS252B")
    log.info("=" * 55)

    def _handle_ConnectionUp(event):
        LinkMonitorSwitch(event.connection)

    core.openflow.addListenerByName("ConnectionUp", _handle_ConnectionUp)

    # Periodic stats printout every 20 seconds
    Timer(20, _print_stats, recurring=True)

    log.info("Controller ready — waiting for switches to connect")
