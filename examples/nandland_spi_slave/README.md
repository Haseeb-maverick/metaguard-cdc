# nandland_spi_slave

SPI slave by Russell Merrick (nandland), unmodified.

- Source: https://github.com/nandland/spi-slave, `Verilog/source/SPI_Slave.v`, commit `e12af3489df78d30dd745b00d163a3848bdcea69`
- Licence: MIT (`LICENSE`)

Findings, checked by hand:

| Finding | RTL | Verdict |
|---|---|---|
| SYNC_FANOUT `r2_RX_Done` | `if (r3_RX_Done == 1'b0 && r2_RX_Done == 1'b1)` | Real: the first flop after the crossing is used in logic, so there is only one stage before use. A third flop fixes it. |
| NO_SYNC `r_SPI_MISO_Bit` | `r_SPI_MISO_Bit <= r_TX_Byte[r_TX_Bit_Count]` | Real crossing. Safe only if software never loads `i_TX_Byte` during a transfer; the author's comment asks for a timing constraint. |
| NO_SYNC `o_RX_Byte` | captured under the enable above | Consequence of the first finding. |
