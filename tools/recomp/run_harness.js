/* run_harness.js - feed the flattened PE image to the wasm harness.
 *
 * usage: node run_harness.js [harness.wasm] [image.bin] [entry-hex]
 */
const fs = require("fs");

const wasmPath = process.argv[2] || "build/run/harness.wasm";
const imgPath = process.argv[3] || "build/run/image.bin";
const entry = parseInt(process.argv[4] || "56a1ec8", 16);

(async () => {
    const wasm = fs.readFileSync(wasmPath);
    const { instance } = await WebAssembly.instantiate(wasm, {});
    const e = instance.exports;
    const mem = new Uint8Array(e.memory.buffer);
    const img = fs.readFileSync(imgPath);
    const ptr = e.mem_ptr();
    if (img.length > e.mem_size()) {
        console.error(`image ${img.length} > wasm mem ${e.mem_size()}`);
        process.exit(2);
    }
    mem.set(img, ptr);
    console.log(`image ${img.length} bytes at 0x${ptr.toString(16)}, entry 0x${entry.toString(16)}`);

    // ---- synthetic TEB + module TLS block ------------------------------
    const TEB_OFFSET = 0x100000;
    const teb = e.mem_size() - TEB_OFFSET;
    const tlsArray = teb + 0x800;
    const tlsBlock = teb + 0x8000;
    const dv = new DataView(e.memory.buffer);
    dv.setBigUint64(teb + 0x30, BigInt(teb), true);         // TEB self
    dv.setBigUint64(teb + 0x08, BigInt(e.mem_size() - 0x1010), true); // StackBase
    dv.setBigUint64(teb + 0x10, BigInt(teb - 0x40000), true);         // StackLimit
    dv.setBigUint64(teb + 0x40, 1n, true);                   // ClientId.UniqueProcess
    dv.setBigUint64(teb + 0x48, 1n, true);                   // ClientId.UniqueThread
    dv.setBigUint64(teb + 0x58, BigInt(tlsArray), true);     // ThreadLocalStoragePointer
    dv.setBigUint64(tlsArray, BigInt(tlsBlock), true);       // module 0 block
    try {
        const tls = fs.readFileSync("build/run/tls.bin");
        mem.set(tls, tlsBlock);
        const meta = JSON.parse(fs.readFileSync("build/run/image.json", "utf8"));
        if (meta.tls && meta.tls.index_rva != null)
            dv.setUint32(meta.tls.index_rva, 0, true);       // _tls_index = 0
        console.log(`TEB 0x${teb.toString(16)}, TLS block 0x${tlsBlock.toString(16)}, template ${tls.length} bytes`);
    } catch (err) {
        console.log(`TLS setup skipped: ${err.message}`);
    }

    const rc = e.run(entry);
    const tp = e.trace_ptr();
    const trace = Buffer.from(mem.subarray(tp, tp + 256))
        .toString("latin1").replace(/\0.*$/, "");
    console.log(`rc=${rc} halt=${e.cpu_halt()} fault=${e.cpu_fault()} ` +
                `rip=0x${e.cpu_rip().toString(16)} rax=0x${e.cpu_rax().toString(16)}`);
    if (trace) console.log(`last import: ${trace}`);

    // Emulated call chain: translated `call`s push the return RVA on the
    // emulated stack, so the live frames are readable as qwords at rsp.
    const rsp = e.cpu_rsp();
    const dv2 = new DataView(e.memory.buffer);
    console.log("rsp=0x" + rsp.toString(16));
    const frames = [];
    const raw = [];
    for (let i = 0; i < 1024 && frames.length < 40; i++) {
        const at = ptr + rsp + i * 8;
        if (at + 8 > e.mem_size()) break;
        const v = Number(dv2.getBigUint64(at, true));
        if (v >= 0x1000 && v < 0x5f3fa00) {
            frames.push("+" + (i * 8).toString(16) + ":0x" + v.toString(16));
        }
        if (v !== 0 && raw.length < 36) raw.push("+" + (i * 8).toString(16) + ":0x" + v.toString(16));
    }
    console.log(frames.length
        ? "stack: " + frames.join(" ")
        : "stack: (no RVA within 8 KiB)");
    console.log("raw: " + raw.join(" "));

    // Shadow call chain: return RVAs of the calls still active. Unlike the
    // emulated stack, __fastfail's memset cannot wipe this.
    const n = e.shadow_count();
    const chain = [];
    for (let i = 0; i < n; i++) chain.push("0x" + e.shadow_at(i).toString(16));
    console.log(`shadow[${n}]: ` + chain.join(" <- "));
    process.exit(rc);
})().catch((err) => { console.error(err); process.exit(2); });
