// run_selftest.js - instantiate the wasm32 build of selftest.c and report results.
const fs = require('fs');

const file = process.argv[2];
if (!file) {
  console.error('usage: node run_selftest.js <selftest.wasm>');
  process.exit(2);
}

const bytes = fs.readFileSync(file);

(async () => {
const { instance } = await WebAssembly.instantiate(bytes, {});
const e = instance.exports;

const failures = e.run_tests();
const checks = e.get_checks();
const mem = new Uint8Array(e.memory.buffer);

function readStr(ptr, len) {
  if (!ptr || !len) return '(unknown)';
  return Buffer.from(mem.slice(ptr, ptr + len)).toString('utf8');
}

if (failures === 0) {
  console.log(`PASS ${checks}/${checks} checks`);
  process.exit(0);
}

console.log(`FAIL ${failures}/${checks} checks`);
for (let i = 0; i < failures; i++) {
  console.log(`  - ${readStr(e.fail_ptr(i), e.fail_len(i))}`);
}
process.exit(1);
})();
