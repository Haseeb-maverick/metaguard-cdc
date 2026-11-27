`timescale 1ns/1ps
// Scoreboard testbench: random writes/reads on unrelated clocks, data must come
// out in order. Prints "TEST PASSED" or "TEST FAILED".
module tb;
  localparam DW = 8, AW = 4, N = 400;
  reg wclk = 0, rclk = 0, wrst_n = 0, rrst_n = 0, winc = 0, rinc = 0;
  reg [DW-1:0] wdata = 0;
  wire [DW-1:0] rdata; wire wfull, rempty;
  async_fifo_binary dut  // default DW=8, AW=4 (the MetaGuard netlist is elaborated with defaults)
    (.wclk(wclk), .wrst_n(wrst_n), .winc(winc), .wdata(wdata),
    .wfull(wfull), .rclk(rclk), .rrst_n(rrst_n), .rinc(rinc), .rdata(rdata), .rempty(rempty));
  always #4.1 wclk = ~wclk;
  always #6.3 rclk = ~rclk;
  reg [DW-1:0] model [0:N-1];
  integer wn = 0, rn = 0, errors = 0, seed = 5;
  reg go = 0;   // start traffic only after the internal reset synchronizers released
  initial begin
    if ($value$plusargs("tb_seed=%d", seed)) ;
    #40 wrst_n = 1; rrst_n = 1;
    #100 go = 1;
  end
  always @(posedge wclk) if (go) begin
    if (winc && !wfull) begin model[wn] = wdata; wn = wn + 1; end
    winc  <= (wn < N) && ($random(seed) % 3 != 0);
    wdata <= $random(seed);
  end
  always @(posedge rclk) if (go) begin
    if (rinc && !rempty) begin
      if (rdata !== model[rn]) begin errors = errors + 1;
        $display("mismatch at %0d: got %h expected %h", rn, rdata, model[rn]); end
      rn = rn + 1;
    end
    rinc <= ($random(seed) % 2 == 0);
  end
  initial begin
    #200000;
    if (errors == 0 && rn == N && wn == N) $display("TEST PASSED (%0d words)", rn);
    else $display("TEST FAILED: errors=%0d written=%0d read=%0d", errors, wn, rn);
    $finish;
  end
endmodule
