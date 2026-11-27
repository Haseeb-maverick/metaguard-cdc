`timescale 1ns/1ps
module tb;
  reg clk_a = 0, clk_b = 0, rst_n = 0, toggle = 0;
  wire illegal;
  reconv dut (.clk_a(clk_a), .clk_b(clk_b), .rst_n(rst_n), .toggle(toggle), .illegal(illegal));
  always #5    clk_a = ~clk_a;     // 100 MHz
  always #3.7  clk_b = ~clk_b;     // ~135 MHz, asynchronous ratio
  integer i;
  initial begin
    #23 rst_n = 1;
    for (i = 0; i < 200; i = i + 1) begin
      @(posedge clk_a) toggle <= 1;
      @(posedge clk_a) toggle <= 0;
      repeat (6) @(posedge clk_a);
    end
    #50;
    if (illegal) $display("TEST FAILED: illegal mode observed in clk_b");
    else         $display("TEST PASSED");
    $finish;
  end
endmodule
