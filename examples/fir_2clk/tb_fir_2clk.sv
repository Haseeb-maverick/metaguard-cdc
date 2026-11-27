`timescale 1ns/1ps
// Self-checking testbench for fir_2clk. Random ADC samples arrive on clk_adc (with random
// idle cycles); every filtered output on clk_dsp is compared with a bit-exact model of
// fir_filter (default triangular coefficients, y = sat16(sum(h*x) >>> 15)).
// Samples are only offered while adc_ready is high.
// Prints "TEST PASSED" or "TEST FAILED".
module tb;
  localparam int N = 8, DW = 16, NS = 300;
  reg clk_adc = 0, clk_dsp = 0, arst_n = 0;
  reg signed [DW-1:0] adc_data = 0; reg adc_valid = 0;
  wire overflow, adc_ready, y_valid; wire signed [DW-1:0] y_out;

  fir_2clk dut (.clk_adc(clk_adc), .clk_dsp(clk_dsp), .arst_n(arst_n),
                .adc_data(adc_data), .adc_valid(adc_valid), .adc_ready(adc_ready), .overflow(overflow),
                .coef_we(1'b0), .coef_addr(3'd0), .coef_data(16'sd0),
                .y_out(y_out), .y_valid(y_valid));

  always #40.15 clk_adc = ~clk_adc;   // ~12.45 MHz ADC clock
  always #10.0  clk_dsp = ~clk_dsp;   // 50 MHz DSP clock

  integer seed = 3;
  reg signed [DW-1:0] xs [0:NS-1];
  integer h [0:N-1];
  integer sent = 0, got = 0, errors = 0, i, k, wsum, w;

  function automatic integer coef(input integer kk);
    integer j, s, ww;
    begin
      s = 0;
      for (j = 0; j < N; j = j + 1) s = s + (((j + 1) < (N - j)) ? (j + 1) : (N - j));
      ww = ((kk + 1) < (N - kk)) ? (kk + 1) : (N - kk);
      coef = (ww * 32768) / s;
    end
  endfunction

  function automatic signed [DW-1:0] model(input integer n);   // y for sample index n
    longint acc, sc;
    integer t;
    begin
      acc = 0;
      for (t = 0; t < N; t = t + 1)
        if (n - t >= 0) acc = acc + longint'(xs[n - t]) * longint'(h[t]);
      sc = acc >>> 15;
      if (sc > 32767) sc = 32767;
      if (sc < -32768) sc = -32768;
      model = sc[DW-1:0];
    end
  endfunction

  initial begin
    if ($value$plusargs("tb_seed=%d", seed)) ;
    for (k = 0; k < N; k = k + 1) h[k] = coef(k);
    for (i = 0; i < NS; i = i + 1) xs[i] = $random(seed);
    xs[5] = 16'sh7fff; xs[6] = 16'sh7fff; xs[7] = 16'sh7fff;   // full-scale step (default coefficients sum to 32764 < 2^15: no saturation)
    xs[8] = 16'sh7fff; xs[9] = 16'sh7fff;
    #200 arst_n = 1;
  end

  always @(posedge clk_adc) begin
    if (adc_ready && sent < NS && ($random(seed) % 4 != 0)) begin
      adc_data  <= xs[sent];
      adc_valid <= 1'b1;
      sent = sent + 1;
    end else begin
      adc_valid <= 1'b0;
    end
  end

  always @(posedge clk_dsp) if (y_valid) begin
    if (y_out !== model(got)) begin
      errors = errors + 1;
      if (errors < 10) $display("mismatch at %0d: got %0d expected %0d", got, y_out, model(got));
    end
    got = got + 1;
  end

  initial begin
    #(NS * 80.3 * 2 + 5000);
    if (errors == 0 && got == NS && sent == NS && !overflow)
      $display("TEST PASSED (%0d samples)", got);
    else
      $display("TEST FAILED: errors=%0d sent=%0d got=%0d overflow=%0b", errors, sent, got, overflow);
    $finish;
  end
endmodule
