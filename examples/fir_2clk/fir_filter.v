// =============================================================================
//  fir_filter.v  -  Direct-form, NON-pipelined FIR filter (synthesizable Verilog)
//
//  y[n] = sum_{k=0}^{N-1} h[k] * x[n-k]
//
//  Architecture (direct form):
//      x_in --+--[z^-1]--+--[z^-1]-- ... --[z^-1]     <- delay line  (N-1 regs)
//             |          |                  |
//            x h0       x h1     ...       x h(N-1)    <- N multipliers
//             |          |                  |
//             +----------+---- adder network ---------> y_full  (full precision)
//                                                    -> y_out   (scaled + saturated)
//
//  * NO pipeline registers between the multipliers and the adders: the path
//    delay-line -> multiplier -> adder network -> y is purely combinational.
//  * Output y[n] is a combinational function of the CURRENT input x_in and the
//    stored history, so it is valid in the same cycle in which x[n] is applied.
//  * Samples enter the delay line on the rising clock edge when en = 1.
//  * Coefficients are run-time programmable (coef_we/coef_addr/coef_data) and
//    reset to a built-in low-pass (triangular window, DC gain ~ 1.0).
//
//  Number format
//      x_in , h[k]  : signed two's complement, DW / CW bits
//                     (h is Q1.(CW-1), i.e. value = h / 2^(CW-1))
//      y_full       : DW+CW+clog2(N) bits  -> can never overflow
//      y_out        : y_full >>> (CW-1), saturated to DW bits (same scale as x_in)
//
//  Parameters
//      N            number of taps (>= 4)
//      DW, CW       data / coefficient width (default 16 / 16)
//      ADDER_TREE   1 = balanced adder tree (shorter critical path)
//                   0 = linear adder chain  (fewer levels of fan-in, longer path)
//      AW, ACCW     derived - do not override
// =============================================================================
`timescale 1ns/1ps

module fir_filter #(
    parameter N          = 8,
    parameter DW         = 16,
    parameter CW         = 16,
    parameter ADDER_TREE = 1,
    parameter AW         = $clog2(N),            // derived - do not override
    parameter ACCW       = DW + CW + $clog2(N)   // derived - do not override
)(
    input  wire                     clk,
    input  wire                     rst_n,       // synchronous, active low
    input  wire                     en,          // sample enable (advance delay line)
    input  wire                     coef_we,     // coefficient write enable
    input  wire [AW-1:0]            coef_addr,
    input  wire signed [CW-1:0]     coef_data,
    input  wire signed [DW-1:0]     x_in,
    output wire signed [ACCW-1:0]   y_full,
    output wire signed [DW-1:0]     y_out
);

    // ------------------------------------------------------------------------
    // Default coefficients: triangular window, normalised so sum(h) ~ 1.0
    //   w[k] = min(k+1, N-k)         h[k] = w[k] * 2^(CW-1) / sum(w)
    // ------------------------------------------------------------------------
    function signed [CW-1:0] def_coef;
        input integer k;
        integer j, wsum, w;
        begin
            wsum = 0;
            for (j = 0; j < N; j = j + 1)
                wsum = wsum + (((j + 1) < (N - j)) ? (j + 1) : (N - j));
            w = ((k + 1) < (N - k)) ? (k + 1) : (N - k);
            def_coef = (w * (1 << (CW - 1))) / wsum;
        end
    endfunction

    genvar g;

    // ------------------------------------------------------------------------
    // Coefficient registers  (programmable, reset to defaults)
    // ------------------------------------------------------------------------
    wire signed [CW-1:0] coef [0:N-1];

    generate
        for (g = 0; g < N; g = g + 1) begin : g_coef
            reg signed [CW-1:0] c;
            always @(posedge clk) begin
                if (!rst_n)
                    c <= def_coef(g);
                else if (coef_we && (coef_addr == g))
                    c <= coef_data;
            end
            assign coef[g] = c;
        end
    endgenerate

    // ------------------------------------------------------------------------
    // Delay line:  tap[0] = x[n] (combinational input),  tap[k] = x[n-k]
    // ------------------------------------------------------------------------
    wire signed [DW-1:0] tap [0:N-1];
    assign tap[0] = x_in;

    generate
        for (g = 1; g < N; g = g + 1) begin : g_dly
            reg signed [DW-1:0] d;
            always @(posedge clk) begin
                if (!rst_n)
                    d <= {DW{1'b0}};
                else if (en)
                    d <= tap[g-1];
            end
            assign tap[g] = d;
        end
    endgenerate

    // ------------------------------------------------------------------------
    // Multipliers  (signed DW x CW -> DW+CW)
    // ------------------------------------------------------------------------
    wire signed [DW+CW-1:0] prod [0:N-1];

    generate
        for (g = 0; g < N; g = g + 1) begin : g_mul
            assign prod[g] = tap[g] * coef[g];
        end
    endgenerate

    // ------------------------------------------------------------------------
    // Adder network (combinational, no registers)
    // ------------------------------------------------------------------------
    localparam NP = 1 << $clog2(N);              // N rounded up to power of two
    wire signed [ACCW-1:0] sum;

    generate
        if (ADDER_TREE != 0) begin : g_tree
            // Heap-indexed balanced tree: leaves t[NP .. 2NP-1], root t[1]
            wire signed [ACCW-1:0] t [0:2*NP-1] /*verilator split_var*/;
            genvar a, b;
            for (a = 0; a < NP; a = a + 1) begin : g_leaf
                if (a < N) begin : g_real
                    assign t[NP + a] = prod[a];                // sign-extended
                end else begin : g_pad
                    assign t[NP + a] = {ACCW{1'b0}};
                end
            end
            for (b = 1; b < NP; b = b + 1) begin : g_node
                assign t[b] = t[2*b] + t[2*b + 1];
            end
            assign t[0] = {ACCW{1'b0}};                        // unused slot
            assign sum  = t[1];
        end else begin : g_chain
            wire signed [ACCW-1:0] acc [0:N-1] /*verilator split_var*/;
            genvar c;
            assign acc[0] = prod[0];
            for (c = 1; c < N; c = c + 1) begin : g_add
                assign acc[c] = acc[c-1] + prod[c];
            end
            assign sum = acc[N-1];
        end
    endgenerate

    assign y_full = sum;

    // ------------------------------------------------------------------------
    // Output scaling:  y_out = sat_DW( y_full >>> (CW-1) )
    // ------------------------------------------------------------------------
    localparam signed [ACCW-1:0] MAXV =  (1 << (DW - 1)) - 1;
    localparam signed [ACCW-1:0] MINV = -(1 << (DW - 1));

    wire signed [ACCW-1:0] scaled = sum >>> (CW - 1);

    assign y_out = (scaled > MAXV) ? MAXV[DW-1:0] :
                   (scaled < MINV) ? MINV[DW-1:0] :
                                     scaled[DW-1:0];

endmodule
