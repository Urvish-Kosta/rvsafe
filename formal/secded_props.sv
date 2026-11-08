// Exhaustive SEC-DED proof: for every 32-bit data word and every choice of
// one or two flipped codeword bits, the decoder behaves as specified.
module secded_props (
    input [31:0] data,
    input [5:0]  i, j        // bit positions to flip (only < 39 are used)
);
    wire [38:0] code;
    sm_secded_enc enc (.data(data), .code(code));

    wire [38:0] e1 = (i < 39) ? (39'd1 << i) : 39'd0;
    wire [38:0] e2 = (j < 39) ? (39'd1 << j) : 39'd0;

    wire [31:0] d0, d1, d2;
    wire ce0, ue0, ce1, ue1, ce2, ue2;
    sm_secded_dec dec0 (.code(code),           .data(d0), .ce(ce0), .ue(ue0));
    sm_secded_dec dec1 (.code(code ^ e1),      .data(d1), .ce(ce1), .ue(ue1));
    sm_secded_dec dec2 (.code(code ^ e1 ^ e2), .data(d2), .ce(ce2), .ue(ue2));

    always @* begin
        // no error: transparent, silent
        assert (d0 == data && !ce0 && !ue0);
        // any single-bit error: corrected and reported as correctable
        if (i < 39) assert (d1 == data && ce1 && !ue1);
        // any double-bit error: reported as uncorrectable, never "corrected"
        if (i < 39 && j < 39 && i != j) assert (ue2 && !ce2);
    end
endmodule
