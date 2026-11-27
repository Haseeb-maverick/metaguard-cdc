// =============================================================================
//  fir_2clk.v - two-clock system around the EL-409 non-pipelined FIR filter.
//
//  fir_filter.v is the author's file, copied unchanged. async_fifo.v is MetaGuard's
//  own examples/async_fifo design (Cummings Gray-pointer FIFO). Only this top is new.
//
//   clk_adc domain : ADC samples adc_data/adc_valid -> FIFO write side, overflow flag
//   clk_dsp domain : FIFO read side -> fir_filter (en = one cycle per sample)
//                    -> registered y_out / y_valid; coefficient programming port
//   arst_n         : asynchronous, active-low; synchronized per domain
//                    (inside async_fifo for the pointers, and u_rs_dsp for the FIR,
//                    whose own reset is synchronous)
// =============================================================================
`timescale 1ns/1ps

module fir_2clk #(
    parameter N  = 8,
    parameter DW = 16,
    parameter CW = 16,
    parameter AW = $clog2(N)
)(
    input  wire                 clk_adc,
    input  wire                 clk_dsp,
    input  wire                 arst_n,
    // ---- ADC side (clk_adc) ----
    input  wire signed [DW-1:0] adc_data,
    input  wire                 adc_valid,     // only while adc_ready
    output wire                 adc_ready,     // FIFO write side is out of reset
    output reg                  overflow,      // sticky: a sample was dropped (full / not ready)
    // ---- DSP side (clk_dsp) ----
    input  wire                 coef_we,
    input  wire [AW-1:0]        coef_addr,
    input  wire signed [CW-1:0] coef_data,
    output reg  signed [DW-1:0] y_out,
    output reg                  y_valid
);
    // ------------------------------------------------------------ ADC -> FIFO
    wire wfull, rempty;
    wire [DW-1:0] rdata;
    wire rinc = !rempty;                       // DSP is faster: read whenever not empty

    async_fifo #(.DW(DW), .AW(4)) u_fifo (
        .wclk(clk_adc), .wrst_n(arst_n), .winc(adc_valid && adc_ready), .wdata(adc_data), .wfull(wfull),
        .rclk(clk_dsp), .rrst_n(arst_n), .rinc(rinc), .rdata(rdata), .rempty(rempty));

    // ADC-domain control; reset synchronized to clk_adc.
    // FIX (found by tb_fir_2clk): the FIFO write side leaves reset through its own
    // reset synchronizer (u_fifo.u_wrs), which can release one cycle later than
    // u_rs_adc. A sample offered before that was silently lost. adc_ready rises two
    // cycles after rst_adc_n, i.e. after both synchronizers have released, and a
    // sample offered while not ready (or while full) sets the overflow flag.
    wire rst_adc_n;
    reset_sync u_rs_adc (.clk(clk_adc), .arst_n(arst_n), .rst_n(rst_adc_n));
    reg [1:0] rdy_q;
    always @(posedge clk_adc or negedge rst_adc_n)
        if (!rst_adc_n) rdy_q <= 2'b00;
        else            rdy_q <= {rdy_q[0], 1'b1};
    assign adc_ready = rdy_q[1];
    always @(posedge clk_adc or negedge rst_adc_n)
        if (!rst_adc_n)                             overflow <= 1'b0;
        else if (adc_valid && (wfull || !adc_ready)) overflow <= 1'b1;

    // ------------------------------------------------------------ DSP side
    wire rst_dsp_n;
    reset_sync u_rs_dsp (.clk(clk_dsp), .arst_n(arst_n), .rst_n(rst_dsp_n));

    reg signed [DW-1:0] x_r;
    reg                 x_valid;
    always @(posedge clk_dsp) begin
        if (!rst_dsp_n) begin
            x_r <= {DW{1'b0}}; x_valid <= 1'b0;
        end else begin
            x_valid <= rinc;
            if (rinc) x_r <= rdata;
        end
    end

    wire signed [DW+CW+$clog2(N)-1:0] y_full;
    wire signed [DW-1:0]              y_comb;
    fir_filter #(.N(N), .DW(DW), .CW(CW), .ADDER_TREE(1)) u_fir (
        .clk(clk_dsp), .rst_n(rst_dsp_n), .en(x_valid),
        .coef_we(coef_we), .coef_addr(coef_addr), .coef_data(coef_data),
        .x_in(x_r), .y_full(y_full), .y_out(y_comb));

    // y_out is combinational from x_in in fir_filter: register it with the sample
    always @(posedge clk_dsp) begin
        if (!rst_dsp_n) begin
            y_out <= {DW{1'b0}}; y_valid <= 1'b0;
        end else begin
            y_valid <= x_valid;
            if (x_valid) y_out <= y_comb;
        end
    end
endmodule
