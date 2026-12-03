# Expected findings, written before the analysis

Written from the RTL on 2026-12-03, before MetaGuard was run on `dpretet_async_fifo`,
`nandland_spi_slave` and `forencich_eth_mac_1g`.

`zipcpu_afifo` and `forencich_uart` are listed too, but they are **not** blind predictions:
MetaGuard had already been run on them in an earlier session.

- zipcpu_afifo: no bugs; 2 MULTIBIT_SYNC (Gray pointers), provable.
- dpretet_async_fifo: no bugs; 2 MULTIBIT_SYNC (Gray pointers), provable.
- nandland_spi_slave: SYNC_FANOUT at r2_RX_Done (first sync flop drives edge-detect logic, o_RX_DV);
  r_TX_Byte -> r_SPI_MISO_Bit unsynchronized (NO_SYNC, protocol-dependent);
  r_RX_Byte -> o_RX_Byte loses its qualifier (consequence of the first).
- forencich_uart (rxd wired to a raw pin): NO_SYNC at rxd_reg (single flop).
- forencich_eth_mac_1g: CLOCK_MUX (tx_clk = mii_select ? mii_tx_clk : gtx_clk);
  speed_sync_reg_1 2-bit binary status synchronized bit by bit, 01->10 changes both bits (MULTIBIT_SYNC, real);
  rx_sync_reg_2 2 independent toggles (MULTIBIT_SYNC, safe: never recombined);
  Gray pointers in both FIFOs (MULTIBIT_SYNC, safe); possibly RECONVERGENCE in frame-FIFO status.
