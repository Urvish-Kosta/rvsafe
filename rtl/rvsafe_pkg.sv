// -----------------------------------------------------------------------------
// rvsafe_pkg.sv  --  pipeline-register groups of the hardened core
//
// Each group is one packed struct so that a parity bit (sm_parity) can cover
// exactly the architecturally relevant contents of that pipeline register.
// Debug-only trace fields (instr/pc copies used solely by the retire trace)
// are deliberately kept OUT of these structs: they never influence
// architectural state, synthesis removes them when the trace ports are not
// connected, and protecting them would only inflate the safe-fault count.
// -----------------------------------------------------------------------------
package rvsafe_pkg;
    import riscv_pkg::*;

    typedef struct packed {
        logic [31:0] pc;
        logic [31:0] instr;
        logic        valid;
        logic [31:0] pred_npc;
        logic [7:0]  pidx;
    } ifid_t;

    typedef struct packed {
        logic        reg_write, alu_src_imm, alu_a_pc, mem_write;
        logic        is_branch, is_jal, is_jalr;
        alu_op_e     alu_op;
        wb_sel_e     wb_sel;
        logic [31:0] pc, rs1d, rs2d, imm;
        logic [4:0]  rs1, rs2, rd;
        logic [2:0]  funct3;
        logic        valid, is_mdu, is_csr;
        logic [11:0] csr_addr;
        logic [31:0] pred_npc;
        logic [7:0]  pidx;
    } idex_t;

    typedef struct packed {
        logic        reg_write, mem_write;
        wb_sel_e     wb_sel;
        logic [31:0] alu_y, rs2d, pc4;
        logic [4:0]  rd;
        logic [2:0]  funct3;
        logic        valid;
    } exmem_t;

    typedef struct packed {
        logic        reg_write;
        logic [31:0] data;
        logic [4:0]  rd;
        logic        valid;
    } memwb_t;

    // Reset / bubble values, identical to upstream core_pipe.sv.
    localparam ifid_t IFID_RST = '{pc: RESET_PC, instr: 32'h0000_0013, valid: 1'b0,
                                   pred_npc: 32'd0, pidx: 8'd0};
    localparam idex_t IDEX_RST = '{reg_write: 1'b0, alu_src_imm: 1'b0, alu_a_pc: 1'b0,
                                   mem_write: 1'b0, is_branch: 1'b0, is_jal: 1'b0,
                                   is_jalr: 1'b0, alu_op: ALU_ADD, wb_sel: WB_ALU,
                                   pc: RESET_PC, rs1d: 32'd0, rs2d: 32'd0, imm: 32'd0,
                                   rs1: 5'd0, rs2: 5'd0, rd: 5'd0, funct3: 3'd0,
                                   valid: 1'b0, is_mdu: 1'b0, is_csr: 1'b0,
                                   csr_addr: 12'd0, pred_npc: RESET_PC, pidx: 8'd0};
    localparam exmem_t EXMEM_RST = '{reg_write: 1'b0, mem_write: 1'b0, wb_sel: WB_ALU,
                                     alu_y: 32'd0, rs2d: 32'd0, pc4: 32'd0, rd: 5'd0,
                                     funct3: 3'd0, valid: 1'b0};
    localparam memwb_t MEMWB_RST = '{reg_write: 1'b0, data: 32'd0, rd: 5'd0, valid: 1'b0};
endpackage : rvsafe_pkg
