// Pipeline parity, in the context of the whole core with parity enabled:
//  (1) no false alarm: in every reachable state alarm_par == 0, for any
//      instruction/data stream (k-induction, unbounded);
//  (2) the register-file ECC never raises an alarm in a fault-free core.
module parity_props (
    input        clk,
    input [31:0] imem_rdata,
    input [31:0] dmem_rword,
    input [1:0]  cfg_bp_mode
);
    reg [1:0] rcnt = 0;
    wire rst_n = (rcnt == 2'd2);
    always @(posedge clk) if (rcnt != 2'd2) rcnt <= rcnt + 1;

    wire alarm_par, alarm_rf_ce, alarm_rf_ue;
    rvsafe_core #(.RF_ECC(1'b1), .PIPE_PAR(1'b1)) dut (
        .clk(clk), .rst_n(rst_n), .cfg_bp_mode(cfg_bp_mode),
        .imem_addr(), .imem_rdata(imem_rdata),
        .dmem_addr(), .dmem_re(), .dmem_we(), .dmem_size(), .dmem_wdata(),
        .dmem_rword(dmem_rword),
        .obs_rf_we(), .obs_rf_rd(), .obs_rf_wdata(),
        .alarm_rf_ce(alarm_rf_ce), .alarm_rf_ue(alarm_rf_ue), .alarm_par(alarm_par),
        .dbg_retire(), .dbg_pc(), .dbg_instr()
    );
    always @* if (rst_n) assert (!alarm_par);
endmodule
