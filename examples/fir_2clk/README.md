# fir_2clk — EL-409 FIR filter in a two-clock system

`fir_filter.v` is the project author's file, copied **unchanged** from
`fir_project/rtl/fir_filter.v` (md5 334774a1). `async_fifo.v` is MetaGuard's own
`examples/async_fifo` (Cummings Gray-pointer FIFO). `fir_2clk.v` is the new top level:

| Domain | Clock | Contents |
|---|---|---|
| CLK_ADC | `clk_adc` (~12.45 MHz) | `adc_data`/`adc_valid` -> FIFO write side, `adc_ready`, sticky `overflow` |
| CLK_DSP | `clk_dsp` (50 MHz) | FIFO read side -> `fir_filter` (`en` one cycle per sample) -> registered `y_out`/`y_valid`, coefficient port |

Expected MetaGuard result: **no open findings**; both Gray pointers formally PROVEN.

The first version of `fir_2clk.v` lost the first ADC sample after reset: the FIFO write side
leaves reset through its own reset synchronizer two `clk_adc` cycles after `arst_n`, and a
sample offered before then was dropped silently. `tb_fir_2clk.sv` caught it
(`TEST FAILED: errors=299 sent=300 got=299`); MetaGuard has no rule for this
reset-sequencing problem. The fix adds `adc_ready` and flags early samples as `overflow`.

```bash
F="async_fifo.v fir_filter.v fir_2clk.v"
metaguard analyze $F -t fir_2clk -c metaguard.yaml -o out --formal --sva
metaguard sim $F -t fir_2clk -c metaguard.yaml --tb tb_fir_2clk.sv --seeds 20 --sim iverilog   # or questa
```
