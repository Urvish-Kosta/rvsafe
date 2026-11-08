// Lockstep: no false mismatch. From reset, for ANY instruction and data
// stream, the fault-free delayed main core and the shadow core agree, so the
// comparator never fires. Bounded proof (BMC) to the depth in dcls.sby.
module dcls_props (
    input        clk,
    input [38:0] imem_rdata,
    input [38:0] dmem_rdata,
    input [1:0]  cfg_bp_mode
);
    reg [1:0] rcnt = 0;
    wire rst_n = (rcnt == 2'd2);
    always @(posedge clk) if (rcnt != 2'd2) rcnt <= rcnt + 1;
    reg [1:0] mode_q;
    always @(posedge clk) mode_q <= mode_q;   // config is static
    wire [5:0] alarm;
    rvsafe_top #(.RF_ECC(1'b0), .PIPE_PAR(1'b0), .MEM_ECC(1'b0), .DCLS(1'b1)) dut (
        .clk(clk), .rst_n(rst_n), .cfg_bp_mode(mode_q),
        .imem_addr(), .imem_rdata(imem_rdata),
        .dmem_addr(), .dmem_re(), .dmem_we(), .dmem_wdata(), .dmem_rdata(dmem_rdata),
        .obs_rf_we(), .obs_rf_rd(), .obs_rf_wdata(), .alarm(alarm)
    );
    always @* assert (!alarm[5]);
endmodule
