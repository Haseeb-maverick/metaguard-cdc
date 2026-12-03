`timescale 1ns/1ps
module tb;
  reg clk_a = 0, clk_b = 0, rst = 1; wire req; wire [7:0] n_bad, n_ok;
  always #5.0 clk_a = ~clk_a;
  always #6.7 clk_b = ~clk_b;
  ack_status dut(clk_a, clk_b, rst, req, n_bad, n_ok);
  initial begin
    repeat (10) @(posedge clk_a); rst <= 0;
    wait (n_ok + n_bad == 200); @(posedge clk_a);
    // good and bad answers alternate, so the counts must match
    if (n_ok == n_bad) $display("TEST PASSED");
    else $display("TEST FAILED ok=%0d bad=%0d", n_ok, n_bad);
    $finish;
  end
endmodule
