//==============================================================================
// File        : baud_gen.sv
// Project     : UART Transmitter / Receiver / Full-Duplex System (EL-409 OEL)
// Description : Baud-rate tick generator.
//               Produces a single-clock-wide 'tick' pulse at OVERSAMPLE x BAUD.
//               One tick = 1/16 of a bit period (for OVERSAMPLE = 16).
//               The same tick drives BOTH the transmitter and the receiver,
//               so one counter serves the whole full-duplex UART.
//
//   DIVISOR = round( CLK_FREQ / (BAUD_RATE * OVERSAMPLE) )
//   e.g. 50 MHz, 115200 baud, x16  ->  DIVISOR = 27  ->  actual baud 115 741 (+0.47 %)
//==============================================================================
`timescale 1ns/1ps

module baud_gen #(
    parameter int CLK_FREQ   = 50_000_000,   // system clock in Hz
    parameter int BAUD_RATE  = 115_200,      // serial bit rate
    parameter int OVERSAMPLE = 16            // ticks per bit
)(
    input  logic clk,
    input  logic reset,                      // asynchronous, active-high
    output logic tick                        // 1-clock pulse, OVERSAMPLE x baud
);
    // Rounded divisor (adding half the denominator rounds to nearest integer)
    localparam int DIVISOR = (CLK_FREQ + (BAUD_RATE * OVERSAMPLE) / 2)
                             / (BAUD_RATE * OVERSAMPLE);
    localparam int CW      = (DIVISOR > 1) ? $clog2(DIVISOR) : 1;

    logic [CW-1:0] count;

    // Simulation-time sanity check (hidden from synthesis tools)
    // synthesis translate_off
    initial begin
        if (DIVISOR < 2)
            $error("baud_gen: CLK_FREQ too low for BAUD_RATE*OVERSAMPLE (DIVISOR=%0d)", DIVISOR);
    end
    // synthesis translate_on

    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            count <= '0;
            tick  <= 1'b0;
        end else if (count == CW'(DIVISOR - 1)) begin
            count <= '0;
            tick  <= 1'b1;                   // registered -> glitch-free pulse
        end else begin
            count <= count + 1'b1;
            tick  <= 1'b0;
        end
    end

endmodule
