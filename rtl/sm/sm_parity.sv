// -----------------------------------------------------------------------------
// sm_parity.sv  --  even-parity protection for one pipeline register group
//
// The protected register itself stays in the core; this block only needs its
// next-state value (d) and its current value (q). On every clock edge it stores
// ^d in its own flop; every cycle it checks ^q against that stored bit. Any
// odd number of flipped bits in the group (or in the parity flop) raises err
// for as long as the corrupted value is held. Detects, does not correct.
// -----------------------------------------------------------------------------
module sm_parity #(
    parameter int unsigned W   = 32,
    parameter bit          RST = 1'b0     // parity of the group's reset value
) (
    input  logic         clk,
    input  logic         rst_n,
    input  logic [W-1:0] d,
    input  logic [W-1:0] q,
    output logic         err
);
    logic par_q;
    always_ff @(posedge clk or negedge rst_n) begin
        if (!rst_n) par_q <= RST;
        else        par_q <= ^d;
    end
    assign err = par_q ^ (^q);
endmodule
