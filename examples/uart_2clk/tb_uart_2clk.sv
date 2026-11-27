`timescale 1ns/1ps
// Full-duplex self-checking testbench for uart_2clk.
//   * TX: the host sends N random bytes through tx_start/data_in (clk domain); a monitor
//     decodes tx_serial_out with real-time delays at the nominal baud rate.
//   * RX: an independent bit-banger, asynchronous to both clocks (baud +0.4 %, random
//     gaps), drives rx_serial_in; the host collects rx_valid/rx_data (clk domain).
// Plusargs: +tb_seed=<n>. Prints "TEST PASSED" or "TEST FAILED".
module tb;
  localparam int N = 12;
  localparam real BIT_NS    = 1.0e9 / 115200.0;          // nominal bit time
  localparam real BIT_RX_NS = BIT_NS / 1.004;            // external sender 0.4 % fast

  logic clk = 0, bclk = 0, arst = 1;
  logic [7:0] data_in = 0; logic tx_start = 0;
  wire tx_busy, tx_done, rx_valid, rx_error, tx_serial_out;
  wire [7:0] rx_data;
  logic rx_line = 1'b1;

  uart_2clk dut (.clk(clk), .bclk(bclk), .arst(arst), .data_in(data_in), .tx_start(tx_start),
                 .tx_busy(tx_busy), .tx_done(tx_done), .rx_data(rx_data), .rx_valid(rx_valid),
                 .rx_error(rx_error), .tx_serial_out(tx_serial_out), .rx_serial_in(rx_line));

  always #10.0   clk  = ~clk;      // 50 MHz
  always #33.908 bclk = ~bclk;     // 14.7456 MHz

  integer seed = 7;
  reg [7:0] tx_exp [0:N-1];
  reg [7:0] rx_exp [0:N-1];
  integer tx_sent = 0, tx_got = 0, rx_got = 0, errors = 0, i, k, n_done = 0;
  reg tx_fin = 0, rx_fin = 0;

  initial begin
    if ($value$plusargs("tb_seed=%d", seed)) ;
    for (i = 0; i < N; i = i + 1) begin
      tx_exp[i] = $random(seed);
      rx_exp[i] = $random(seed);
    end
    #155 arst = 0;
  end

  // ---------------- host TX (clk domain)
  initial begin
    @(negedge arst); repeat (20) @(posedge clk);
    for (k = 0; k < N; k = k + 1) begin
      while (tx_busy) @(posedge clk);
      data_in <= tx_exp[k]; tx_start <= 1'b1;
      @(posedge clk); tx_start <= 1'b0; data_in <= 8'hxx;   // data_in may change at once
      tx_sent = tx_sent + 1;
      @(posedge clk);
      while (tx_busy) @(posedge clk);
    end
  end
  always @(posedge clk) if (tx_done) n_done = n_done + 1;

  // ---------------- tx_serial_out monitor (real time, nominal baud)
  initial begin : txmon
    reg [7:0] b; integer j;
    @(negedge arst);
    while (tx_got < N) begin
      @(negedge tx_serial_out);
      #(BIT_NS * 0.5);
      if (tx_serial_out !== 1'b0) begin
        $display("TX monitor: bad start bit"); errors = errors + 1;
      end
      for (j = 0; j < 8; j = j + 1) begin #(BIT_NS); b[j] = tx_serial_out; end
      #(BIT_NS);
      if (tx_serial_out !== 1'b1) begin $display("TX monitor: bad stop bit"); errors = errors + 1; end
      if (b !== tx_exp[tx_got]) begin
        $display("TX mismatch %0d: got %h expected %h", tx_got, b, tx_exp[tx_got]);
        errors = errors + 1;
      end
      tx_got = tx_got + 1;
    end
    tx_fin = 1;
  end

  // ---------------- external sender on rx_serial_in (asynchronous)
  initial begin : rxsend
    integer m, j, gap;
    @(negedge arst); #(3000 + ($random(seed) & 1023));
    for (m = 0; m < N; m = m + 1) begin
      rx_line = 1'b0; #(BIT_RX_NS);
      for (j = 0; j < 8; j = j + 1) begin rx_line = rx_exp[m][j]; #(BIT_RX_NS); end
      rx_line = 1'b1; #(BIT_RX_NS);
      gap = $random(seed) & 4095; #(gap);
    end
  end

  // ---------------- host RX (clk domain)
  always @(posedge clk) begin
    if (rx_error) begin $display("unexpected rx_error"); errors = errors + 1; end
    if (rx_valid) begin
      if (rx_data !== rx_exp[rx_got]) begin
        $display("RX mismatch %0d: got %h expected %h", rx_got, rx_data, rx_exp[rx_got]);
        errors = errors + 1;
      end
      rx_got = rx_got + 1;
      if (rx_got == N) rx_fin = 1;
    end
  end

  initial begin
    #(BIT_NS * 10 * N * 2.5 + 50000);
    if (errors == 0 && tx_fin && rx_fin && n_done == N && tx_sent == N)
      $display("TEST PASSED (tx %0d bytes, rx %0d bytes)", tx_got, rx_got);
    else
      $display("TEST FAILED: errors=%0d tx_sent=%0d tx_got=%0d tx_done=%0d rx_got=%0d",
               errors, tx_sent, tx_got, n_done, rx_got);
    $finish;
  end
endmodule
