`timescale 1ns/1ps
// Sends pulses far enough apart; every pulse must arrive exactly once.
module tb;
  reg clk_a = 0, clk_b = 0, rst_a_n = 0, rst_b_n = 0, pulse_a = 0;
  wire pulse_b;
  pulse_sync dut (.clk_a(clk_a), .rst_a_n(rst_a_n), .pulse_a(pulse_a), .clk_b(clk_b),
                  .rst_b_n(rst_b_n), .pulse_b(pulse_b));
  always #2.5 clk_a = ~clk_a;
  always #7.1 clk_b = ~clk_b;
  integer sent = 0, got = 0, i;
  always @(posedge clk_b) if (pulse_b) got = got + 1;
  initial begin
    #30 rst_a_n = 1; rst_b_n = 1;
    for (i = 0; i < 100; i = i + 1) begin
      @(posedge clk_a) pulse_a <= 1; @(posedge clk_a) pulse_a <= 0; sent = sent + 1;
      repeat (20) @(posedge clk_a);
    end
    #500;
    if (got == sent) $display("TEST PASSED (%0d pulses)", got);
    else $display("TEST FAILED: sent %0d received %0d", sent, got);
    $finish;
  end
endmodule
