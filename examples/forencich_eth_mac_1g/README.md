# forencich_eth_mac_1g

1G Ethernet MAC with GMII and TX/RX frame FIFOs by Alex Forencich, unmodified. It is the largest
design in the suite.

- Source: https://github.com/alexforencich/verilog-ethernet, `rtl/` and `lib/axis/rtl/`, commit `77320a9471d19c7dd383914bc049e02d9f4f1ffb`
- Licence: MIT (`COPYING`)

It needs `--frontend slang`: Yosys's own Verilog frontend does not finish evaluating the CRC
generator functions in `lfsr.v`.

Findings, checked by hand:

| Finding | Verdict |
|---|---|
| CLOCK_MUX `tx_clk` | Real: `mii_select ? mii_tx_clk : gtx_clk`. The Xilinx target uses a glitch-free BUFGMUX, the generic target a plain mux. |
| MULTIBIT_SYNC `speed_sync_reg_1` | Real, minor: `speed` is a 2-bit binary status and 01 -> 10 changes both bits, so a wrong speed can be reported for a cycle. |
| MULTIBIT_SYNC `rx_sync_reg_2` | **False alarm**: two independent toggles that are never combined. |
| MULTIBIT_SYNC `rd_ptr_gray_sync1_reg` (both FIFOs) | Gray pointers, safe. |
| RECONVERGENCE in the FIFO write logic (both FIFOs) | **False alarm**: the handshake acknowledge and the read pointer are used together, but each only delays an update if it arrives late. |

The false alarms are listed under `known_false` in `expected.yaml` and count as false positives in
the benchmark score.
