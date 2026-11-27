// BUGGY dual-clock FIFO: identical to async_fifo.v except that the pointers cross the
// clock domains in BINARY (several bits can change at once) and full/empty use binary
// compares. Zero-delay RTL simulation passes; in hardware a pointer can be sampled
// half-updated. MetaGuard reports MULTIBIT_SYNC and the formal check turns it into
// GRAY_VIOLATION with a counterexample trace.
// Based on C. Cummings, "Simulation and Synthesis Techniques for Asynchronous FIFO
// Design" (SNUG 2002), with 2-flop synchronizers and one reset synchronizer per domain.
module sync_2ff #(parameter W = 1) (
  input  wire         clk, rst_n,
  input  wire [W-1:0] d,
  output reg  [W-1:0] q
);
  reg [W-1:0] meta;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin meta <= {W{1'b0}}; q <= {W{1'b0}}; end
    else        begin meta <= d;          q <= meta;        end
endmodule

module reset_sync (input wire clk, input wire arst_n, output wire rst_n);
  reg r1, r2;
  always @(posedge clk or negedge arst_n)
    if (!arst_n) begin r1 <= 1'b0; r2 <= 1'b0; end
    else         begin r1 <= 1'b1; r2 <= r1;   end
  assign rst_n = r2;
endmodule

module async_fifo_binary #(parameter DW = 8, parameter AW = 4) (
  input  wire          wclk, wrst_n, winc,
  input  wire [DW-1:0] wdata,
  output reg           wfull,
  input  wire          rclk, rrst_n, rinc,
  output wire [DW-1:0] rdata,
  output reg           rempty
);
  wire wrst_s, rrst_s;
  reset_sync u_wrs (.clk(wclk), .arst_n(wrst_n), .rst_n(wrst_s));
  reset_sync u_rrs (.clk(rclk), .arst_n(rrst_n), .rst_n(rrst_s));

  reg [DW-1:0] mem [0:(1<<AW)-1];
  reg [AW:0] wbin, wptr, rbin, rptr;
  wire [AW:0] wq2_rptr, rq2_wptr;

  sync_2ff #(AW+1) u_r2w (.clk(wclk), .rst_n(wrst_s), .d(rptr), .q(wq2_rptr));
  sync_2ff #(AW+1) u_w2r (.clk(rclk), .rst_n(rrst_s), .d(wptr), .q(rq2_wptr));

  // write side
  wire [AW:0] wbinnext  = wbin + {{AW{1'b0}}, (winc & ~wfull)};
  wire [AW:0] wgraynext = wbinnext;  // BUG: binary pointer crosses domains
  // full when the pointers differ only in the wrap bit (binary compare)
  wire wfull_val = (wgraynext == {~wq2_rptr[AW], wq2_rptr[AW-1:0]});
  always @(posedge wclk or negedge wrst_s)
    if (!wrst_s) begin wbin <= 0; wptr <= 0; wfull <= 1'b0; end
    else begin wbin <= wbinnext; wptr <= wgraynext; wfull <= wfull_val; end
  always @(posedge wclk)
    if (winc && !wfull) mem[wbin[AW-1:0]] <= wdata;

  // read side
  wire [AW:0] rbinnext  = rbin + {{AW{1'b0}}, (rinc & ~rempty)};
  wire [AW:0] rgraynext = rbinnext;  // BUG: binary pointer crosses domains
  wire rempty_val = (rgraynext == rq2_wptr);
  always @(posedge rclk or negedge rrst_s)
    if (!rrst_s) begin rbin <= 0; rptr <= 0; rempty <= 1'b1; end
    else begin rbin <= rbinnext; rptr <= rgraynext; rempty <= rempty_val; end
  assign rdata = mem[rbin[AW-1:0]];
endmodule
