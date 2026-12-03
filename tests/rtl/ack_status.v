// Same shape as the MAC's FIFO write side: a toggle handshake acknowledge and a second
// signal, each with its own correct synchronizer, used together. Here it is a real bug:
// the responder sets `bad` and `ack` together, and the requester reads `bad` when ack arrives.
module ack_status(input clk_a, clk_b, rst, output reg req, output reg [7:0] n_bad, output reg [7:0] n_ok);
  reg r1, r2, r3, ack, bad;
  reg k1, k2, b1, b2;
  // responder: every second request is bad
  always @(posedge clk_b)
    if (rst) begin r1 <= 0; r2 <= 0; r3 <= 0; ack <= 0; bad <= 0; end
    else begin
      r1 <= req; r2 <= r1; r3 <= r2;
      if (r2 != r3) begin ack <= r2; bad <= ~bad; end
    end
  // requester
  always @(posedge clk_a)
    if (rst) begin k1 <= 0; k2 <= 0; b1 <= 0; b2 <= 0; req <= 0; n_bad <= 0; n_ok <= 0; end
    else begin
      k1 <= ack; k2 <= k1;
      b1 <= bad; b2 <= b1;
      if (req == k2) begin
        req <= ~k2;
        if (b2) n_bad <= n_bad + 1; else n_ok <= n_ok + 1;
      end
    end
endmodule
