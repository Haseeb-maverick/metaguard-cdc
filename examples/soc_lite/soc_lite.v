// soc_lite: a small three-clock subsystem built only from correct CDC structures.
// Used as a clean base design for CDC-Bench mutations (expected: no findings).
//   cfg_clk  : register bank (enable, threshold) and status read-back
//   core_clk : event counter
//   io_clk   : event output, interrupt input
module sl_sync (input wire clk, rst_n, d, output reg q);
  reg m;
  always @(posedge clk or negedge rst_n)
    if (!rst_n) begin m <= 1'b0; q <= 1'b0; end else begin m <= d; q <= m; end
endmodule

module sl_rst (input wire clk, por_n, output reg rst_n);
  reg m;
  always @(posedge clk or negedge por_n)
    if (!por_n) begin m <= 1'b0; rst_n <= 1'b0; end else begin m <= 1'b1; rst_n <= m; end
endmodule

module sl_pulse (input wire clk_s, rst_s, p_s, input wire clk_d, rst_d, output wire p_d);
  reg t; always @(posedge clk_s or negedge rst_s) if (!rst_s) t <= 1'b0; else if (p_s) t <= ~t;
  wire ts; reg ts_q;
  sl_sync u_s (.clk(clk_d), .rst_n(rst_d), .d(t), .q(ts));
  always @(posedge clk_d or negedge rst_d) if (!rst_d) ts_q <= 1'b0; else ts_q <= ts;
  assign p_d = ts ^ ts_q;
endmodule

module soc_lite (
  input  wire       cfg_clk, core_clk, io_clk, por_n,
  input  wire       cfg_we, input wire [7:0] cfg_wdata, input wire cfg_sel,
  output reg  [7:0] cfg_rdata,
  input  wire       core_event,
  input  wire       io_irq_n,           // asynchronous, active-low
  output reg  [7:0] io_count,
  output wire       core_irq
);
  wire rst_cfg, rst_core, rst_io;
  sl_rst u_rc (.clk(cfg_clk),  .por_n(por_n), .rst_n(rst_cfg));
  sl_rst u_rk (.clk(core_clk), .por_n(por_n), .rst_n(rst_core));
  sl_rst u_ri (.clk(io_clk),   .por_n(por_n), .rst_n(rst_io));

  // ---------------- cfg domain registers
  reg enable; reg [7:0] thresh; reg thr_req;
  wire thr_ack_s, busy_s;
  always @(posedge cfg_clk or negedge rst_cfg)
    if (!rst_cfg) begin enable <= 1'b0; thresh <= 8'd10; thr_req <= 1'b0; end
    else begin
      if (cfg_we && !cfg_sel) enable <= cfg_wdata[0];
      if (cfg_we && cfg_sel && !thr_req && !thr_ack_s) begin thresh <= cfg_wdata; thr_req <= 1'b1; end
      else if (thr_req && thr_ack_s) thr_req <= 1'b0;
    end
  always @(posedge cfg_clk or negedge rst_cfg)
    if (!rst_cfg) cfg_rdata <= 8'd0; else cfg_rdata <= {6'd0, busy_s, enable};

  // ---------------- core domain
  wire en_core, req_core;
  sl_sync u_en  (.clk(core_clk), .rst_n(rst_core), .d(enable),  .q(en_core));
  sl_sync u_req (.clk(core_clk), .rst_n(rst_core), .d(thr_req), .q(req_core));
  reg req_core_q, thr_ack; reg [7:0] thr_core;
  always @(posedge core_clk or negedge rst_core)
    if (!rst_core) begin req_core_q <= 1'b0; thr_ack <= 1'b0; thr_core <= 8'd10; end
    else begin
      req_core_q <= req_core;
      thr_ack <= req_core;
      if (req_core && !req_core_q) thr_core <= thresh;   // thresh held stable by req/ack
    end
  sl_sync u_ack (.clk(cfg_clk), .rst_n(rst_cfg), .d(thr_ack), .q(thr_ack_s));

  wire irq_core_n;
  sl_sync u_irq (.clk(core_clk), .rst_n(rst_core), .d(io_irq_n), .q(irq_core_n));
  reg [7:0] cnt; reg busy;
  always @(posedge core_clk or negedge rst_core)
    if (!rst_core) begin cnt <= 8'd0; busy <= 1'b0; end
    else begin
      if (en_core && core_event) cnt <= cnt + 1'b1;
      busy <= en_core && (cnt < thr_core);
    end
  assign core_irq = ~irq_core_n & en_core;
  sl_sync u_busy (.clk(cfg_clk), .rst_n(rst_cfg), .d(busy), .q(busy_s));

  // ---------------- io domain: count core events with a pulse synchronizer
  wire ev_io;
  sl_pulse u_ev (.clk_s(core_clk), .rst_s(rst_core), .p_s(en_core && core_event),
                 .clk_d(io_clk), .rst_d(rst_io), .p_d(ev_io));
  always @(posedge io_clk or negedge rst_io)
    if (!rst_io) io_count <= 8'd0; else if (ev_io) io_count <= io_count + 1'b1;
endmodule
