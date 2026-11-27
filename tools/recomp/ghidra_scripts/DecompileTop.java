// DecompileTop.java - create and decompile the top N hot functions.
// Runs as a Ghidra post-script after a -noanalysis import.
import java.io.BufferedReader;
import java.io.FileReader;
import java.io.PrintWriter;

import ghidra.app.decompiler.DecompInterface;
import ghidra.app.decompiler.DecompileResults;
import ghidra.app.script.GhidraScript;
import ghidra.program.model.address.Address;
import ghidra.program.model.address.AddressSet;
import ghidra.program.model.listing.Function;
import ghidra.program.model.listing.FunctionManager;
import ghidra.program.model.listing.Listing;
import ghidra.program.model.util.CodeUnitInsertionException;
import ghidra.app.cmd.disassemble.DisassembleCommand;

public class DecompileTop extends GhidraScript {
    @Override
    public void run() throws Exception {
        String listPath = System.getenv("HOT_LIST");
        if (listPath == null) listPath = "build/recomp/top20.txt";
        String outPath = System.getenv("HOT_OUT");
        if (outPath == null) outPath = "build/recomp/ghidra_top.c";

        long base = currentProgram.getImageBase().getOffset();
        println("image base = 0x" + Long.toHexString(base));

        DecompInterface ifc = new DecompInterface();
        ifc.toggleCCode(true);
        ifc.toggleSyntaxTree(true);
        ifc.openProgram(currentProgram);

        PrintWriter pw = new PrintWriter(outPath);
        BufferedReader br = new BufferedReader(new FileReader(listPath));
        String line;
        int ok = 0, fail = 0;
        while ((line = br.readLine()) != null) {
            line = line.trim();
            if (line.isEmpty()) continue;
            String[] parts = line.split("\\s+");
            long rva = Long.parseLong(parts[0], 16);
            long size = Long.parseLong(parts[1]);
            Address start = currentProgram.getAddressFactory().getDefaultAddressSpace().getAddress(base + rva);
            Address end = start.add(size - 1);

            AddressSet body = new AddressSet(start, end);
            DisassembleCommand dis = new DisassembleCommand(start, body, true);
            dis.applyTo(currentProgram, monitor);

            FunctionManager fm = currentProgram.getFunctionManager();
            Function f = fm.getFunctionAt(start);
            if (f == null) {
                try {
                    f = createFunction(start, String.format("hot_%x", rva));
                    if (f != null) f.setBody(body);
                } catch (Exception e) {
                    println("createFunction failed at 0x" + Long.toHexString(rva) + ": " + e);
                }
            }
            if (f == null) {
                pw.println("/* FAILED to create function at 0x" + Long.toHexString(rva) + " */");
                fail++;
                continue;
            }
            DecompileResults res = ifc.decompileFunction(f, 120, monitor);
            pw.println("/* ===== 0x" + Long.toHexString(rva) + " size=" + size + " =====");
            if (res != null && res.decompileCompleted() && res.getDecompiledFunction() != null) {
                pw.println(res.getDecompiledFunction().getC());
                ok++;
            } else {
                pw.println("/* DECOMPILE FAILED: " + (res == null ? "null" : res.getErrorMessage()) + " */");
                fail++;
            }
            pw.println();
        }
        br.close();
        pw.close();
        println("decompiled ok=" + ok + " fail=" + fail + " -> " + outPath);
        ifc.dispose();
    }
}
