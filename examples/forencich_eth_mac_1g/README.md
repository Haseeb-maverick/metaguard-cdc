# forencich_eth_mac_1g

1G Ethernet MAC with GMII and TX/RX frame FIFOs by Alex Forencich, unmodified. It is the largest
design in the suite.

- Source: https://github.com/alexforencich/verilog-ethernet, `rtl/` and `lib/axis/rtl/`, commit `77320a9471d19c7dd383914bc049e02d9f4f1ffb`
- Licence: MIT (`COPYING`, identical to upstream, and the notice in each file header)
- `tb_frame_fifo.v` is not from upstream: it was written for MetaGuard (MIT, like the rest of this repository)

It needs `--frontend slang`: Yosys's own Verilog frontend does not finish evaluating the CRC
generator functions in `lfsr.v`.

Findings, checked by hand:

| Finding | Verdict |
|---|---|
| CLOCK_MUX `tx_clk` | Real: `mii_select ? mii_tx_clk : gtx_clk`. The Xilinx target uses a glitch-free BUFGMUX, the generic target a plain mux. |
| MULTIBIT_SYNC `speed_sync_reg_1` | Real, minor: `speed` is a 2-bit binary status and 01 -> 10 changes both bits, so a wrong speed can be reported for a cycle. |
| MULTIBIT_SYNC `rd_ptr_gray_sync1_reg` (both FIFOs) | Gray pointers, safe. |

## Ethernet MAC findings

MetaGuard first raised 7 false alarms here. Each was traced in the RTL:

| # | Finding | Verdict | Reason |
|---|---|---|---|
| 1 | MULTIBIT_SYNC `rx_sync_reg_1` -> `rx_sync_reg_2` | **MetaGuard bug, fixed** | Two event toggles that share only a register name |
| 2 | RECONVERGENCE `tx_fifo` `wr_ptr_sync_commit_reg` | Limitation, waived | Commit pointer is loaded only after the previous one was acknowledged |
| 3 | RECONVERGENCE `tx_fifo` `wr_ptr_update_reg` | Limitation, waived | A late acknowledge only delays the next request |
| 4 | RECONVERGENCE `tx_fifo` `wr_ptr_update_valid_reg` | Limitation, waived | Only remembers that an update is still to be sent |
| 5-7 | The same three in `rx_fifo` | Limitation, waived | Same RTL; when full it drops whole frames instead of stalling |

**Finding 1** (`eth_mac_1g_gmii_fifo.v`). Each source bit toggles on its own event (line 187), passes its own synchronizer
(lines 197-199), and leaves on its own output (lines 180-181). No logic uses both bits. `speed_sync_reg_1` looks similar,
but its bits share their source logic and leave as one 2-bit port, so it is still reported.

**Findings 2-7** (`axis_async_fifo.v`). Two signals with separate 2-flop synchronizers meet in the write logic:

- the Gray read pointer (lines 570-571), through `full` (264) and `s_axis_tready` (306) or the drop decision (417);
- the handshake acknowledge (lines 572-573), through `wr_ptr_update_reg == wr_ptr_update_ack_sync2_reg` (390, 450, 473).

MetaGuard is right that they meet. It is harmless because nothing needs them to arrive together: a late pointer makes
the FIFO look fuller than it is, and a late acknowledge delays the next update.

With random synchronizer delays, all 50 seeds pass for the TX FIFO, and all 50 for the RX FIFO (add `-P DROP_WHEN_FULL=1`):

```bash
metaguard sim examples/forencich_eth_mac_1g/axis_async_fifo.v -t axis_async_fifo \
    -c examples/forencich_axis_async_fifo/metaguard.yaml -P DEPTH=16 -P FRAME_FIFO=1 -P DROP_BAD_FRAME=1 \
    --tb examples/forencich_eth_mac_1g/tb_frame_fifo.v --seeds 50 -o out_sim
```

This supports the argument but does not prove it: the testbench catches a broken handshake, but two other deliberate
changes to how the pointers cross also passed.

**Why there is no general rule for it.** `tests/rtl/ack_status.v` also uses an acknowledge together with a second
synchronized signal, and there it is a real bug: 19 of 20 seeds fail. A rule that excused the MAC would hide it.

The six waivers are in `metaguard.yaml`. The benchmark ignores waivers, so they still count as 6 false alarms (`known_false`).
